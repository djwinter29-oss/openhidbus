// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using System.Text.Json;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public class SpiChannelCoreTests
{
    private sealed class SelectCoordinator : ISpiExternalSelectCoordinator
    {
        internal TaskCompletionSource FinishStarted = new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal TaskCompletionSource FinishRelease = new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal TaskCompletionSource NotifyStarted = new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal TaskCompletionSource? NotifyRelease;
        internal SpiExternalSelectOutcome? Outcome;
        internal Exception? PrepareFailure;
        internal Exception? FinishFailure;
        internal SpiExternalSelectPreparation Preparation = new(true, true, true, true);
        internal SpiExternalSelectSafetyEvidence FinishEvidence = new(true, true);
        internal Func<Task>? OnPrepare;
        internal Action<SpiExternalSelectOutcome>? OnFinish;
        internal Func<SpiExternalSelectNotification, Task<SpiExternalSelectSafetyEvidence>>? OnNotify;
        internal readonly List<SpiExternalSelectNotification> Notifications = [];

        public async ValueTask<SpiExternalSelectPreparation> PrepareExchangeAsync(
            SpiExternalSelectExchange exchange, CancellationToken cancellationToken)
        {
            if (OnPrepare is not null) await OnPrepare();
            if (PrepareFailure is not null) throw PrepareFailure;
            return Preparation;
        }

        public async ValueTask<SpiExternalSelectSafetyEvidence> FinishExchangeAsync(
            SpiExternalSelectExchange exchange, SpiExternalSelectOutcome outcome, CancellationToken cancellationToken)
        {
            Outcome = outcome;
            OnFinish?.Invoke(outcome);
            FinishStarted.TrySetResult();
            await FinishRelease.Task;
            if (FinishFailure is not null) throw FinishFailure;
            return FinishEvidence;
        }

        public async ValueTask<SpiExternalSelectSafetyEvidence> NotifyAsync(
            SpiExternalSelectNotification notification, CancellationToken cancellationToken)
        {
            lock (Notifications) Notifications.Add(notification);
            NotifyStarted.TrySetResult();
            if (OnNotify is not null) return await OnNotify(notification);
            if (NotifyRelease is not null) await NotifyRelease.Task;
            return new SpiExternalSelectSafetyEvidence(true, true);
        }
    }

    private sealed class FeatureReader : IFeatureReportReader
    {
        internal readonly Dictionary<byte, byte[]> Reports;

        internal FeatureReader()
        {
            string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
            using var document = JsonDocument.Parse(File.ReadAllText(path));
            byte[] Report(string name) =>
                Convert.FromHexString(document.RootElement.GetProperty(name).GetProperty("report").GetString()!);
            byte[] second = Report("i2c_info");
            second[0] = 0x22;
            Reports = new Dictionary<byte, byte[]>
            {
                [1] = Report("identity"), [2] = new byte[64], [0x20] = Report("i2c_info"),
                [0x22] = second, [0x40] = Report("spi_info")
            };
            Reports[2][0] = 2;
            Reports[0x40][1] = 3;
            Reports[0x40][30] = 0;
        }

        public byte[] ReadFeatureReport(byte reportId) => Reports[reportId].ToArray();
        public void ValidateDeclaredReports(OpenHidBus.Protocol.DeviceIdentity identity) { }
        public void Dispose() { }
    }

    private sealed class Backend(FeatureReader reader) : IChannelStreamBackend
    {
        private Action<ReadOnlyMemory<byte>>? _input;
        private Action<Exception>? _failure;
        internal readonly List<byte> Commands = [];
        internal bool WrongConfig;
        internal byte ConfigStatus;
        internal byte ClockStatus;
        internal byte ExchangeStatus;
        internal byte ResetStatus;
        internal bool WrongReset;
        private bool _clockSet;
        internal Task<OutputDelivery>? ExchangeCompletion;
        internal TaskCompletionSource ExchangeSubmitted = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public bool SupportsOutputInputInitiationOrdering => true;
        public bool SupportsFragmentedOutput { get; set; } = true;

        public void Start(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure)
        {
            _input = input;
            _failure = failure;
        }
        internal void Fail(Exception error) => _failure!(error);
        public void Dispose() { }

        public Task<OutputDelivery> SubmitOutput(ReadOnlyMemory<byte> report)
        {
            ReadOnlySpan<byte> frame = report.Span;
            byte[] request = frame.Slice(4, frame[3]).ToArray();
            Commands.Add(request[2]);
            if (request[2] == 0x40) ExchangeSubmitted.TrySetResult();
            byte[] response;
            if (request[2] == 0x43)
            {
                byte[] info = reader.Reports[0x40];
                info[29] = request[10];
                info[30] = request[11];
                request.AsSpan(12, 2).CopyTo(info.AsSpan(32));
                info[31] = WrongConfig ? (byte)(request[14] + 1) : request[14];
                response = ConfigStatus == 0 ? request : request[..10];
                response[3] = ConfigStatus;
                if (ConfigStatus != 0) info[1] = 1;
            }
            else if (request[2] == 0x41)
            {
                byte[] info = reader.Reports[0x40];
                uint ceiling = BinaryPrimitives.ReadUInt32LittleEndian(request.AsSpan(10));
                uint max = BinaryPrimitives.ReadUInt32LittleEndian(info.AsSpan(16));
                uint rate = Math.Min(ceiling, max);
                info[1] = 0;
                _clockSet = true;
                BinaryPrimitives.WriteUInt32LittleEndian(info.AsSpan(8), rate);
                response = ClockStatus == 0 ? request : request[..10];
                if (ClockStatus == 0) BinaryPrimitives.WriteUInt32LittleEndian(response.AsSpan(10), rate);
                response[3] = ClockStatus;
                if (ClockStatus != 0) info[1] = 1;
            }
            else if (request[2] == 0x42)
            {
                response = request;
                response[3] = ResetStatus;
                if (ResetStatus == 0)
                {
                    reader.Reports[0x40][1] = _clockSet ? (byte)0 : (byte)3;
                    if (WrongReset) reader.Reports[0x40][31]++;
                }
            }
            else
            {
                int read = BinaryPrimitives.ReadUInt16LittleEndian(request.AsSpan(6));
                if (ExchangeStatus != 0) read = 0;
                response = new byte[10 + read];
                request.AsSpan(0, 10).CopyTo(response);
                response[3] = ExchangeStatus;
                if (ExchangeStatus != 0)
                {
                    BinaryPrimitives.WriteUInt16LittleEndian(response.AsSpan(4), 0);
                    BinaryPrimitives.WriteUInt16LittleEndian(response.AsSpan(6), 0);
                    reader.Reports[0x40][1] = 1;
                }
                for (int index = 0; index < read; index++) response[10 + index] = (byte)(index + 1);
            }
            _input!(Assert.Single(Frames.Fragment(frame[0], response, 100)));
            return request[2] == 0x40 && ExchangeCompletion is not null
                ? ExchangeCompletion : Task.FromResult(new OutputDelivery(true));
        }
    }

    private static SpiOperationRequest Request(byte settings = 0, byte wordDelay = 5, uint ceiling = 1_000_000) =>
        new(new SpiConfiguration(2, settings, 10, wordDelay), ceiling, 1, 0,
            LsbFirst: false, CsHigh: true, HalfDuplex: true, Fill: 0);

    private static (Backend Backend, TrackedChannelSession Session, SpiChannelCore Channel)
        Open(FeatureReader reader, HostSession information, bool trusted = true)
    {
        var backend = new Backend(reader);
        var session = new TrackedChannelSession(backend, [(0x41, 100)],
            new Dictionary<byte, ushort> { [0x41] = 0 });
        return (backend, session, session.Spi(information, 0, trusted, TimeSpan.Zero, 2, true));
    }

    private static (Backend Backend, TrackedChannelSession Session, SpiChannelCore Channel)
        OpenExternal(FeatureReader reader, HostSession information, bool trusted = true)
    {
        reader.Reports[0x40][1] = 0;
        reader.Reports[0x40][30] = 1;
        var (backend, session, _) = Open(reader, information, trusted);
        return (backend, session, new SpiChannelCore(session, information, 0, trusted, TimeSpan.Zero, 2, false));
    }

    private static SpiExternalSelectOwner SafeOwner(SelectCoordinator coordinator)
    {
        var owner = new SpiExternalSelectOwner(coordinator);
        owner.ConfirmSafety(new(true, true));
        return owner;
    }

    private static SpiOperationRequest ExternalRequest() =>
        Request() with { Configuration = null, ClockCeilingHz = null };

    [Fact]
    public async Task ExternalSelectionRequiresIndependentEvidenceBeforeOutput()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = OpenExternal(reader, information);
        var owner = new SpiExternalSelectOwner(new SelectCoordinator());
        Assert.Throws<InvalidOperationException>(() => owner.ConfirmSafety(new(true, false)));
        Assert.Throws<InvalidOperationException>(() => channel.SetExternalSelectOwner(owner));
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            channel.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 0));
        Assert.Empty(backend.Commands);
    }

    [Fact]
    public void ReplacingOwnerInvalidatesThePreviousOwner()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (_, _, channel) = OpenExternal(reader, information);
        var previous = SafeOwner(new SelectCoordinator());
        var replacement = SafeOwner(new SelectCoordinator());
        channel.SetExternalSelectOwner(previous);
        channel.SetExternalSelectOwner(replacement);
        Assert.False(previous.IsSafe);
        Assert.True(replacement.IsSafe);
    }

    [Fact]
    public async Task CleanupCannotChangeTheCommittedReadResult()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (_, _, channel) = OpenExternal(reader, information);
        var coordinator = new SelectCoordinator
        {
            OnFinish = outcome => ((SpiExternalSelectOutcome.PeerResult)outcome).Result.ReadData[0] = 99
        };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);
        var result = await channel.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 1)
            .WaitAsync(TimeSpan.FromSeconds(3));
        await coordinator.FinishStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal(new byte[] { 1 }, result.Exchange!.ReadData);
        coordinator.FinishRelease.SetResult();
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
    }

    [Fact]
    public async Task CommittedResultDoesNotWaitForCleanupAndHandoffRemainsFenced()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, session, channel) = OpenExternal(reader, information);
        var coordinator = new SelectCoordinator();
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);
        var result = await channel.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 0)
            .WaitAsync(TimeSpan.FromSeconds(3));
        await coordinator.FinishStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.True(Assert.IsType<SpiExternalSelectOutcome.PeerResult>(result.ExternalSelectOutcome)
            .EstablishesClocksStopped);
        Assert.False(owner.IsSafe);
        Assert.Throws<InvalidOperationException>(() => session.BeginResetAssessment());
        Assert.Throws<InvalidOperationException>(() => owner.ConfirmSafety(new(true, true)));
        Assert.Equal(new byte[] { 0x40 }, backend.Commands);
        coordinator.FinishRelease.SetResult();
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.True(owner.IsSafe);
    }

    [Fact]
    public async Task ExternalPreparationRunsOnlyAfterVerifiedConfigurationAndClock()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = OpenExternal(reader, information);
        var coordinator = new SelectCoordinator();
        coordinator.OnPrepare = () =>
        {
            Assert.Equal(new byte[] { 0x43, 0x41 }, backend.Commands);
            return Task.CompletedTask;
        };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);
        var result = await channel.ExchangeAsync(Request(settings: 1, wordDelay: 6), new byte[] { 1 }, 0)
            .WaitAsync(TimeSpan.FromSeconds(3));
        Assert.NotNull(result.Exchange);
        coordinator.FinishRelease.SetResult();
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal(new byte[] { 0x43, 0x41, 0x40 }, backend.Commands);
    }

    [Fact]
    public async Task UnverifiedControlPreservesResultButRefusesSelectionAndQuarantinesOwner()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = OpenExternal(reader, information, trusted: false);
        var owner = SafeOwner(new SelectCoordinator());
        channel.SetExternalSelectOwner(owner);
        ChannelPreparationException error = await Assert.ThrowsAsync<ChannelPreparationException>(() =>
            channel.ExchangeAsync(Request(settings: 1, wordDelay: 6), new byte[] { 1 }, 0));
        Assert.Equal(0, error.Configuration!.Status);
        Assert.False(owner.IsSafe);
        Assert.Equal(new byte[] { 0x43 }, backend.Commands);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task InternalControlResultDoesNotRestoreExternalSafety(bool configure)
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = OpenExternal(reader, information);
        var owner = SafeOwner(new SelectCoordinator());
        channel.SetExternalSelectOwner(owner);
        if (configure) backend.ConfigStatus = 0x15;
        else backend.ClockStatus = 0x15;

        var result = configure
            ? await channel.SetConfigurationAsync(new SpiConfiguration(2, 1, 10, 5))
            : await channel.SetClockAsync(1_000_000);
        Assert.Equal(0x15, result.Result.Status);
        Assert.Null(result.InfoError);
        Assert.False(owner.IsSafe);
    }

    [Theory]
    [InlineData(false, 0)]
    [InlineData(true, 0x15)]
    public async Task UnverifiedAndInternalResultsDoNotProveClocksStopped(bool trusted, byte status)
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = OpenExternal(reader, information, trusted);
        backend.ExchangeStatus = status;
        var coordinator = new SelectCoordinator();
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);
        var result = await channel.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 0)
            .WaitAsync(TimeSpan.FromSeconds(3));
        Assert.False(Assert.IsType<SpiExternalSelectOutcome.PeerResult>(result.ExternalSelectOutcome)
            .EstablishesClocksStopped);
        await coordinator.FinishStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.False(owner.IsSafe);
        coordinator.FinishRelease.SetResult();
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
    }

    [Fact]
    public async Task FailedPreparationSendsNoExchangeAndRetainsCleanup()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = OpenExternal(reader, information);
        var coordinator = new SelectCoordinator { PrepareFailure = new IOException("preparation failed") };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);
        await Assert.ThrowsAsync<IOException>(() => channel.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 0));
        await coordinator.FinishStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.IsType<SpiExternalSelectOutcome.NotExecuted>(coordinator.Outcome);
        Assert.Empty(backend.Commands);
        coordinator.FinishRelease.SetResult();
        Task[] callbacks = owner.CallbackCompletions.ToArray();
        await Assert.ThrowsAnyAsync<Exception>(() => Task.WhenAll(callbacks));
        Assert.True(owner.IsSafe);
    }

    [Fact]
    public async Task MissingFirstEdgeAssurancePreventsExternalExchange()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = OpenExternal(reader, information);
        var coordinator = new SelectCoordinator { Preparation = new(true, true, true, false) };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);

        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            channel.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 0));
        await coordinator.FinishStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Empty(backend.Commands);
        Assert.IsType<SpiExternalSelectOutcome.NotExecuted>(coordinator.Outcome);
        coordinator.FinishRelease.SetResult();
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
    }

    [Fact]
    public async Task TimedOutPreparationRetainsHandoffUntilLateCleanup()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader, TimeProvider.System, TimeSpan.FromMilliseconds(250));
        var (backend, session, channel) = OpenExternal(reader, information);
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var coordinator = new SelectCoordinator { OnPrepare = () => { started.SetResult(); return release.Task; } };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);
        try
        {
            Task<SpiOperationResult> exchange = channel.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 0);
            await started.Task.WaitAsync(TimeSpan.FromSeconds(3));
            await Assert.ThrowsAsync<TimeoutException>(() => exchange.WaitAsync(TimeSpan.FromSeconds(3)));
            Assert.Empty(backend.Commands);
            Assert.False(owner.IsSafe);
            Assert.Throws<InvalidOperationException>(() => session.BeginResetAssessment());
            Assert.False(coordinator.FinishStarted.Task.IsCompleted);
        }
        finally
        {
            release.TrySetResult();
            coordinator.FinishRelease.TrySetResult();
        }
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.IsType<SpiExternalSelectOutcome.NotExecuted>(coordinator.Outcome);
        Assert.True(owner.IsSafe);
    }

    [Fact]
    public async Task CallbackCannotReenterTheSameSpiHandle()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (_, _, channel) = OpenExternal(reader, information);
        using var handle = new SpiChannel(channel, information, 0);
        var coordinator = new SelectCoordinator();
        coordinator.OnPrepare = () =>
        {
            Assert.Throws<InvalidOperationException>(() => handle.ReadInfo());
            Assert.Throws<InvalidOperationException>(() => handle.Dispose());
            return Task.CompletedTask;
        };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);
        await handle.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 0).WaitAsync(TimeSpan.FromSeconds(3));
        coordinator.FinishRelease.SetResult();
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
    }

    [Fact]
    public async Task FailedCleanupRemainsObservableAndQuarantinesOwner()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (_, _, channel) = OpenExternal(reader, information);
        var coordinator = new SelectCoordinator { FinishFailure = new IOException("cleanup failed") };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);
        var result = await channel.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 0)
            .WaitAsync(TimeSpan.FromSeconds(3));
        Assert.NotNull(result.Exchange);
        await coordinator.FinishStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
        coordinator.FinishRelease.SetResult();
        await Assert.ThrowsAnyAsync<Exception>(() => Task.WhenAll(owner.CallbackCompletions));
        Assert.False(owner.IsSafe);
    }

    [Fact]
    public async Task CleanupWithoutOldTrafficEvidenceRemainsUnsafe()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (_, _, channel) = OpenExternal(reader, information);
        var coordinator = new SelectCoordinator { FinishEvidence = new(true, false) };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);

        var result = await channel.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 0);
        Assert.NotNull(result.Exchange);
        coordinator.FinishRelease.SetResult();
        await Assert.ThrowsAsync<InvalidOperationException>(() => Task.WhenAll(owner.CallbackCompletions));
        Assert.False(owner.IsSafe);
    }

    [Fact]
    public async Task StreamFailureReportsUnknownAndDoesNotWaitForCleanup()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = OpenExternal(reader, information);
        var coordinator = new SelectCoordinator();
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);
        var output = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
        backend.ExchangeCompletion = output.Task;
        Task<SpiOperationResult> exchange = channel.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 0);
        await backend.ExchangeSubmitted.Task.WaitAsync(TimeSpan.FromSeconds(3));
        backend.Fail(new IOException("disconnected"));
        await Assert.ThrowsAsync<CompletionUnknownException>(() => exchange.WaitAsync(TimeSpan.FromSeconds(3)));
        await coordinator.FinishStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.IsType<SpiExternalSelectOutcome.CompletionUnknown>(coordinator.Outcome);
        Assert.Contains(SpiExternalSelectNotification.Abort, coordinator.Notifications);
        coordinator.FinishRelease.SetResult();
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        output.SetResult(new OutputDelivery(true));
    }

    [Fact]
    public async Task SessionLossDuringCleanupInvalidatesEarlierSafetyEvidence()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (_, _, channel) = OpenExternal(reader, information);
        var coordinator = new SelectCoordinator
        {
            NotifyRelease = new(TaskCreationOptions.RunContinuationsAsynchronously)
        };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);
        await channel.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 0).WaitAsync(TimeSpan.FromSeconds(3));
        await coordinator.FinishStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
        channel.QueueSessionUnavailable();
        Assert.Throws<InvalidOperationException>(() => owner.ConfirmSafety(new(true, true)));
        coordinator.FinishRelease.SetResult();
        await coordinator.NotifyStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.False(owner.IsSafe);
        coordinator.NotifyRelease.SetResult();
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Contains(SpiExternalSelectNotification.SessionClosed, coordinator.Notifications);
        Assert.Throws<InvalidOperationException>(() => channel.SetExternalSelectOwner(owner));
    }

    [Fact]
    public async Task DisposedResetAssessmentRetainsReservationWhileCallbackRuns()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var coordinator = new SelectCoordinator { NotifyRelease = new(TaskCreationOptions.RunContinuationsAsynchronously) };
        var owner = SafeOwner(coordinator);
        var assessment = owner.BeginLifecycleAssessment(information);
        Task<SpiExternalSelectSafetyEvidence> notification =
            assessment.NotifyAsync(SpiExternalSelectNotification.BeforeSystemReset);
        await coordinator.NotifyStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
        assessment.Dispose();
        Assert.False(owner.IsSafe);
        Assert.Throws<InvalidOperationException>(() => owner.Reserve());
        coordinator.NotifyRelease.SetResult();
        await notification.WaitAsync(TimeSpan.FromSeconds(3));
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.True(owner.IsSafe);
    }

    [Fact]
    public async Task ExternalChannelResetRetainsBarrierUntilPostResetAssessmentCompletes()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, session, channel) = OpenExternal(reader, information);
        var afterStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var afterRelease = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var coordinator = new SelectCoordinator
        {
            OnNotify = async notification =>
            {
                if (notification == SpiExternalSelectNotification.BeforeChannelReset)
                    Assert.Empty(backend.Commands);
                else if (notification == SpiExternalSelectNotification.AfterChannelReset)
                {
                    afterStarted.SetResult();
                    await afterRelease.Task;
                }
                return new(true, true);
            }
        };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);

        var result = await channel.ResetAsync().WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal(0, result.Result.Status);
        await afterStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.False(owner.IsSafe);
        Assert.Throws<InvalidOperationException>(() => session.BeginResetAssessment());
        Assert.Equal(new byte[] { 0x42 }, backend.Commands);
        afterRelease.SetResult();
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.True(owner.IsSafe);
        Assert.Equal(new[] { SpiExternalSelectNotification.BeforeChannelReset,
            SpiExternalSelectNotification.AfterChannelReset }, coordinator.Notifications);
    }

    [Fact]
    public async Task UnsafeExternalChannelResetAssessmentSendsNoReset()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, session, channel) = OpenExternal(reader, information);
        var coordinator = new SelectCoordinator
        {
            OnNotify = _ => Task.FromResult(new SpiExternalSelectSafetyEvidence(false, false))
        };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);

        await Assert.ThrowsAsync<InvalidOperationException>(() => channel.ResetAsync());
        Assert.Empty(backend.Commands);
        Assert.False(owner.IsSafe);
        using var barrier = session.BeginResetAssessment();
    }

    [Fact]
    public async Task TimedOutChannelResetAssessmentRetainsHandoffUntilCallbackEnds()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader, TimeProvider.System, TimeSpan.FromMilliseconds(250));
        var (backend, session, channel) = OpenExternal(reader, information);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var coordinator = new SelectCoordinator
        {
            OnNotify = async _ => { await release.Task; return new(true, true); }
        };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);
        try
        {
            Task<TrackedChannelResult<ControlResult>> reset = channel.ResetAsync();
            await coordinator.NotifyStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
            await Assert.ThrowsAsync<TimeoutException>(() => reset.WaitAsync(TimeSpan.FromSeconds(3)));
            Assert.Empty(backend.Commands);
            Assert.False(owner.IsSafe);
            Assert.Throws<InvalidOperationException>(() => session.BeginResetAssessment());
        }
        finally { release.TrySetResult(); }
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.True(owner.IsSafe);
        using var barrier = session.BeginResetAssessment();
    }

    [Fact]
    public async Task FailedPostResetAssessmentPreservesResetResultAndBlocksReuse()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = OpenExternal(reader, information);
        var coordinator = new SelectCoordinator
        {
            OnNotify = notification => notification == SpiExternalSelectNotification.AfterChannelReset
                ? Task.FromException<SpiExternalSelectSafetyEvidence>(new IOException("assessment failed"))
                : Task.FromResult(new SpiExternalSelectSafetyEvidence(true, true))
        };
        var owner = SafeOwner(coordinator);
        channel.SetExternalSelectOwner(owner);

        var result = await channel.ResetAsync().WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal(0, result.Result.Status);
        await Assert.ThrowsAnyAsync<Exception>(() => Task.WhenAll(owner.CallbackCompletions));
        Assert.False(owner.IsSafe);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            channel.ExchangeAsync(ExternalRequest(), new byte[] { 1 }, 0));
        Assert.Equal(new byte[] { 0x42 }, backend.Commands);
    }

    [Fact]
    public async Task ExchangePreparesClockAndAppliesChangedSettings()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, session, channel) = Open(reader, information);
        Assert.Same(channel, session.Spi(information, 0, true, TimeSpan.Zero, 2, true));
        var first = await channel.ExchangeAsync(Request(), new byte[] { 4 }, 2);
        Assert.Equal(new byte[] { 1, 2 }, first.Exchange!.ReadData);
        Assert.Null(first.InfoError);
        await channel.ExchangeAsync(Request(), new byte[] { 5 }, 0);
        await channel.ExchangeAsync(Request(settings: 2), new byte[] { 6 }, 2);
        Assert.Equal(new byte[] { 0x41, 0x40, 0x40, 0x43, 0x40 }, backend.Commands);
    }

    [Fact]
    public async Task OmittedSettingsFollowCurrentConfigurationAndClock()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        var request = Request() with { Configuration = null, ClockCeilingHz = null };
        await channel.ExchangeAsync(request, new byte[] { 1 }, 1);
        await channel.SetConfigurationAsync(new SpiConfiguration(2, 2, 12, 6));
        await channel.SetClockAsync(500_000);
        var result = await channel.ExchangeAsync(request, new byte[] { 2 }, 1);
        Assert.Null(result.Configuration);
        Assert.Null(result.Clock);
        Assert.NotNull(result.Exchange);
        Assert.Equal(2, reader.Reports[0x40][30]);
        Assert.Equal(6, reader.Reports[0x40][31]);
        Assert.Equal(12, BinaryPrimitives.ReadUInt16LittleEndian(reader.Reports[0x40].AsSpan(32)));
        Assert.Equal(500_000u, BinaryPrimitives.ReadUInt32LittleEndian(reader.Reports[0x40].AsSpan(8)));
        Assert.Equal(new byte[] { 0x41, 0x40, 0x43, 0x41, 0x40 }, backend.Commands);
    }

    [Theory]
    [InlineData(0, 0)]
    [InlineData(2, 1)]
    public async Task OmittedSettingsRejectUnsafeCurrentConfiguration(byte polarity, byte settings)
    {
        var reader = new FeatureReader();
        reader.Reports[0x40][29] = polarity;
        reader.Reports[0x40][30] = settings;
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        var request = Request() with { Configuration = null, ClockCeilingHz = null };
        if (polarity != 2)
            await Assert.ThrowsAsync<ArgumentException>(() => channel.ExchangeAsync(request, new byte[] { 1 }, 0));
        else
            await Assert.ThrowsAsync<NotSupportedException>(() => channel.ExchangeAsync(request, new byte[] { 1 }, 0));
        Assert.Empty(backend.Commands);
    }

    [Fact]
    public async Task UnverifiedHistoryReusesOnlyTheConfirmedSpiCeiling()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information, trusted: false);
        var first = await channel.ExchangeAsync(Request(), new byte[] { 1 }, 0);
        var unchanged = await channel.ExchangeAsync(Request(), new byte[] { 2 }, 0);
        var changed = await channel.ExchangeAsync(Request() with { ClockCeilingHz = 500_000 }, new byte[] { 3 }, 0);
        var restored = await channel.ExchangeAsync(Request(), new byte[] { 4 }, 0);
        Assert.NotNull(first.Clock);
        Assert.Null(unchanged.Clock);
        Assert.NotNull(changed.Clock);
        Assert.NotNull(restored.Clock);
        Assert.Equal(new byte[] { 0x41, 0x40, 0x40, 0x41, 0x40, 0x41, 0x40 }, backend.Commands);
    }

    [Fact]
    public async Task AdapterInfoClockDriftInvalidatesTheCeilingEvenIfTheRateLaterMatches()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information, trusted: false);
        var first = await channel.ExchangeAsync(Request(), new byte[] { 1 }, 0);
        uint clock = first.Clock!.ClockHz!.Value;
        BinaryPrimitives.WriteUInt32LittleEndian(reader.Reports[0x40].AsSpan(8), 500_000);
        Assert.Equal(500_000u, Assert.Single(information.ReadInformation().SpiChannels).ClockHz);
        BinaryPrimitives.WriteUInt32LittleEndian(reader.Reports[0x40].AsSpan(8), clock);
        var second = await channel.ExchangeAsync(Request(), new byte[] { 2 }, 0);
        Assert.NotNull(second.Clock);
        Assert.Equal(new byte[] { 0x41, 0x40, 0x41, 0x40 }, backend.Commands);
    }

    [Fact]
    public async Task StandaloneSettingsDoNotReserveAConfigurationForLaterExchange()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        var configured = await channel.SetConfigurationAsync(Request(settings: 2).Configuration!);
        Assert.Equal(0, configured.Result.Status);
        var clock = await channel.SetClockAsync(1_000_000);
        Assert.Equal(0, clock.Result.Status);
        await channel.ExchangeAsync(Request(), new byte[] { 1 }, 0);
        Assert.Equal(new byte[] { 0x43, 0x41, 0x43, 0x40 }, backend.Commands);
    }

    [Fact]
    public async Task UnsafeSelectionAndInvalidExchangeAreRejectedBeforeOutput()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, session, channel) = Open(reader, information);
        Assert.Throws<InvalidOperationException>(() => session.Spi(information, 0, true, TimeSpan.Zero, 2, false));
        await Assert.ThrowsAsync<NotSupportedException>(() =>
            channel.ExchangeAsync(Request(settings: 1), new byte[] { 1 }, 0));
        await Assert.ThrowsAsync<ArgumentException>(() =>
            channel.ExchangeAsync(Request() with { Configuration = new SpiConfiguration(0, 0, 10, 5) },
                new byte[] { 1 }, 0));
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() =>
            channel.ExchangeAsync(Request() with { ChipSelect = 8 }, new byte[] { 1 }, 0));
        Assert.Empty(backend.Commands);
    }

    [Fact]
    public async Task FailedConfigurationInfoCanBeRetriedWithoutResendingTheCommand()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        backend.WrongConfig = true;
        var result = await channel.ExchangeAsync(Request(settings: 2), new byte[] { 1 }, 0);
        Assert.Equal(0, result.Configuration!.Status);
        Assert.IsType<IOException>(result.InfoError);
        Assert.Null(result.Exchange);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            channel.ExchangeAsync(Request(settings: 2), new byte[] { 1 }, 0));
        reader.Reports[0x40][31] = 5;
        await channel.RetryInfoCheckAsync();
        await channel.ExchangeAsync(Request(settings: 2), new byte[] { 1 }, 0);
        Assert.Equal(new byte[] { 0x43, 0x41, 0x40 }, backend.Commands);
    }

    [Fact]
    public async Task ConcurrentSettingsChangesWaitForTheCurrentExchange()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        var completion = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
        backend.ExchangeCompletion = completion.Task;
        var first = channel.ExchangeAsync(Request(), new byte[] { 1 }, 0);
        var second = channel.ExchangeAsync(Request(settings: 2), new byte[] { 2 }, 0);
        Assert.Equal(new byte[] { 0x41, 0x40 }, backend.Commands);
        backend.ExchangeCompletion = null;
        completion.SetResult(new OutputDelivery(true));
        await Task.WhenAll(first, second);
        Assert.Equal(new byte[] { 0x41, 0x40, 0x43, 0x40 }, backend.Commands);
    }

    [Theory]
    [InlineData(0x14)]
    [InlineData(0x15)]
    public async Task ExecutionErrorCanConfirmInhibitedInfoWithoutClaimingPhysicalSafety(byte status)
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        backend.ExchangeStatus = status;
        var result = await channel.ExchangeAsync(Request(), new byte[] { 1 }, 0);
        Assert.Equal(status, result.Exchange!.Status);
        Assert.Null(result.InfoError);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            channel.ExchangeAsync(Request(), new byte[] { 2 }, 0));
        Assert.Equal(new byte[] { 0x41, 0x40 }, backend.Commands);
    }

    [Fact]
    public async Task ExplicitResetPreservesBusyStatusAndRequiresVerifiedRecovery()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        backend.ExchangeStatus = 0x15;
        _ = await channel.ExchangeAsync(Request(), new byte[] { 1 }, 0);
        backend.ResetStatus = 8;
        var busy = await channel.ResetAsync();
        Assert.Equal(8, busy.Result.Status);
        backend.ResetStatus = 0;
        var reset = await channel.ResetAsync();
        Assert.Equal(0, reset.Result.Status);
        Assert.Null(reset.InfoError);
        backend.ExchangeStatus = 0;
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            channel.ExchangeAsync(Request(), new byte[] { 2 }, 0));
        Assert.Equal(new byte[] { 0x41, 0x40, 0x42, 0x42 }, backend.Commands);
    }

    [Fact]
    public async Task ResetThatChangesSettingsPermanentlyBlocksTheChannel()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        await channel.ExchangeAsync(Request(), new byte[] { 1 }, 0);
        backend.WrongReset = true;
        var result = await channel.ResetAsync();
        Assert.Equal(0, result.Result.Status);
        Assert.IsType<IOException>(result.InfoError);
        await Assert.ThrowsAsync<InvalidOperationException>(() => channel.RetryInfoCheckAsync());
        await Assert.ThrowsAsync<InvalidOperationException>(() => channel.ResetAsync());
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            channel.ExchangeAsync(Request(wordDelay: 6), new byte[] { 1 }, 0));
        Assert.Equal(new byte[] { 0x41, 0x40, 0x42 }, backend.Commands);
    }
}
