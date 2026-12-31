// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using System.Text.Json;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public class HostSessionChannelTests
{
    private sealed class Backend : IHostBackend, ISystemResetBackend
    {
        private readonly Dictionary<byte, byte[]> _reports;
        private Action<ReadOnlyMemory<byte>>? _input;
        private Action<Exception>? _failure;
        internal readonly List<byte> Commands = [];
        internal bool FailStart;
        internal int DisposeCount;
        internal int StartCount;
        internal TaskCompletionSource<OutputDelivery>? FirstOutputCompletion;
        internal TaskCompletionSource? FeatureReadRelease;
        internal TaskCompletionSource FeatureReadStarted = new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal byte[]? LastTransferWrite;
        internal bool IncorrectI2cClock;
        private byte[]? _requestedI2cClock;
        public bool SupportsOutputInputInitiationOrdering => true;
        public bool SupportsFragmentedOutput { get; set; } = true;

        internal Backend()
        {
            string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
            using var document = JsonDocument.Parse(File.ReadAllText(path));
            byte[] Report(string name) =>
                Convert.FromHexString(document.RootElement.GetProperty(name).GetProperty("report").GetString()!);
            byte[] second = Report("i2c_info");
            second[0] = 0x22;
            _reports = new Dictionary<byte, byte[]>
            {
                [1] = Report("identity"), [2] = new byte[64], [0x20] = Report("i2c_info"),
                [0x22] = second, [0x40] = Report("spi_info")
            };
            _reports[2][0] = 2;
            _reports[0x40][1] = 3;
            _reports[0x40][30] = 0;
        }

        public byte[] ReadFeatureReport(byte reportId)
        {
            if (FeatureReadRelease is { } release)
            {
                FeatureReadStarted.TrySetResult();
                release.Task.GetAwaiter().GetResult();
            }
            return _reports[reportId].ToArray();
        }
        internal void ChangeSession() => _reports[1][6] ^= 0x80;
        internal void SetResetStatus(SystemResetStatus status) => _reports[2][1] = (byte)status;
        internal void SetI2cState(byte state) => _reports[0x20][1] = state;
        internal void InvalidateSecondI2cInfo() => _reports[0x22][63] = 1;
        internal void SetSpiState(byte state) => _reports[0x40][1] = state;
        internal void SetSpiExternal() { _reports[0x40][1] = 0; _reports[0x40][30] = 1; }
        internal void AddSecondSpi()
        {
            _reports[1][28] = 2;
            _reports[0x42] = _reports[0x40].ToArray();
            _reports[0x42][0] = 0x42;
        }
        internal void Receive(byte reportId) => _input!(new byte[] { reportId });
        internal void FailChannel(Exception error) => _failure!(error);
        internal void RestoreI2cClock() => _requestedI2cClock!.CopyTo(_reports[0x20], 8);
        public void ValidateDeclaredReports(OpenHidBus.Protocol.DeviceIdentity identity) { }

        public void StartChannelInput(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure)
        {
            StartCount++;
            if (FailStart) throw new IOException("input start failed");
            _input = input;
            _failure = failure;
        }

        public Task<OutputDelivery> SubmitChannelOutput(ReadOnlyMemory<byte> report)
        {
            ReadOnlySpan<byte> frame = report.Span;
            byte[] request = frame.Slice(4, frame[3]).ToArray();
            Commands.Add(request[2]);
            byte[] response;
            if (request[2] is 0x21 or 0x41)
            {
                byte infoId = request[2] == 0x21 ? (byte)0x20 : (byte)0x40;
                _reports[infoId][1] = 0;
                request.AsSpan(10, 4).CopyTo(_reports[infoId].AsSpan(8));
                if (request[2] == 0x21)
                {
                    _requestedI2cClock = request[10..14];
                    if (IncorrectI2cClock) _reports[infoId][8]++;
                }
                response = request;
            }
            else if (request[2] == 0x43)
            {
                byte[] info = _reports[0x40];
                info[29] = request[10];
                info[30] = request[11];
                request.AsSpan(12, 2).CopyTo(info.AsSpan(32));
                info[31] = request[14];
                response = request;
            }
            else
            {
                int read = BinaryPrimitives.ReadUInt16LittleEndian(request.AsSpan(6));
                LastTransferWrite = request[10..];
                response = new byte[10 + read];
                request.AsSpan(0, 10).CopyTo(response);
                for (int index = 0; index < read; index++) response[10 + index] = (byte)(index + 1);
            }
            _input!(Assert.Single(Frames.Fragment(frame[0], response, 100)));
            if (Commands.Count == 1 && FirstOutputCompletion is not null)
                return FirstOutputCompletion.Task;
            return Task.FromResult(new OutputDelivery(true));
        }

        internal int ResetWrites;
        internal bool FailResetWrite;
        internal bool Disconnects = true;
        internal TaskCompletionSource? ResetWriteRelease;
        internal TaskCompletionSource ResetWriteStarted = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public void WriteSystemReset(byte[] report)
        {
            Assert.Equal(new byte[] { 2, 1 }, report[..2]);
            Assert.All(report[2..], value => Assert.Equal(0, value));
            ResetWrites++;
            ResetWriteStarted.TrySetResult();
            ResetWriteRelease?.Task.GetAwaiter().GetResult();
            if (FailResetWrite) throw new IOException("status stage lost");
            SetResetStatus(SystemResetStatus.Rebooting);
        }

        public bool WaitForDisconnect(TimeSpan timeout) => Disconnects;

        internal void RestartWithNewSession()
        {
            _reports[1][6] ^= 0x80;
            foreach (byte info in new byte[] { 0x20, 0x22, 0x40 }) _reports[info][4] ^= 0x80;
        }

        internal void SetAllChannelStates(byte state)
        {
            _reports[0x20][1] = state;
            _reports[0x22][1] = state;
            _reports[0x40][1] = state;
        }

        public void Dispose() => DisposeCount++;
    }

    private sealed class FakeClock : ISessionClock
    {
        internal long Epoch;
        public TimeSpan Now => TimeSpan.FromTicks(System.Diagnostics.Stopwatch.GetTimestamp()
            * TimeSpan.TicksPerSecond / System.Diagnostics.Stopwatch.Frequency);
        public long SuspendEpoch => Volatile.Read(ref Epoch);
    }

    [Fact]
    public void SessionClockCountsObservedSuspendAndUsesElapsedTimeIncludingSuspend()
    {
        TimeSpan boot = TimeSpan.FromSeconds(100);
        TimeSpan awake = TimeSpan.FromSeconds(90);
        var clock = new SystemSessionClock(() => boot, () => awake);
        Assert.True(clock.ObservesSuspend);
        boot += TimeSpan.FromSeconds(1);
        awake += TimeSpan.FromSeconds(1);
        Assert.Equal(0, clock.SuspendEpoch);
        boot += TimeSpan.FromSeconds(5);
        Assert.Equal(1, clock.SuspendEpoch);
        Assert.Equal(boot, clock.Now);
        Assert.Equal(1, clock.SuspendEpoch);
        boot += TimeSpan.FromSeconds(2);
        Assert.Equal(2, clock.SuspendEpoch);
    }

    [Fact]
    public void BoundedClockSamplesDetectShortSleepWithoutConfusingSamplingDelay()
    {
        TimeSpan boot = TimeSpan.FromSeconds(100);
        TimeSpan awake = TimeSpan.FromSeconds(90);
        bool delay = false;
        var clock = new SystemSessionClock(() => boot, () =>
        {
            if (delay)
            {
                boot += TimeSpan.FromMilliseconds(20);
                awake += TimeSpan.FromMilliseconds(20);
                delay = false;
            }
            return awake;
        });

        delay = true;
        Assert.Equal(0, clock.SuspendEpoch);
        boot += TimeSpan.FromMilliseconds(1);
        Assert.Equal(1, clock.SuspendEpoch);
        Assert.Equal(1, clock.SuspendEpoch);
    }

    [Fact]
    public void BoundedClockSamplesDetectSleepDuringSamplingOnNextObservation()
    {
        TimeSpan boot = TimeSpan.FromSeconds(100);
        TimeSpan awake = TimeSpan.FromSeconds(90);
        bool sleep = false;
        var clock = new SystemSessionClock(() => boot, () =>
        {
            if (sleep)
            {
                boot += TimeSpan.FromMilliseconds(1);
                sleep = false;
            }
            return awake;
        });

        sleep = true;
        Assert.Equal(0, clock.SuspendEpoch);
        Assert.Equal(1, clock.SuspendEpoch);
    }

    [Fact]
    public void BoundedClockSamplesRejectBackwardsBootClock()
    {
        int reads = 0;
        var clock = new SystemSessionClock(
            () => TimeSpan.FromSeconds(++reads == 4 ? 99 : 100),
            () => TimeSpan.FromSeconds(90));
        Assert.Throws<IOException>(() => clock.SuspendEpoch);
    }

    [Fact]
    public void ClockToleranceAccumulatesSmallSleepsUntilObservable()
    {
        TimeSpan boot = TimeSpan.FromSeconds(100);
        TimeSpan awake = TimeSpan.FromSeconds(90);
        var clock = new SystemSessionClock(() => boot, () => awake, TimeSpan.FromMilliseconds(1));
        boot += TimeSpan.FromMilliseconds(0.75);
        Assert.Equal(0, clock.SuspendEpoch);
        boot += TimeSpan.FromMilliseconds(0.75);
        Assert.Equal(1, clock.SuspendEpoch);
    }

    [Fact]
    public void NativeSessionClockCanBeReadOnSupportedPlatforms()
    {
        if (!(OperatingSystem.IsWindows() || OperatingSystem.IsMacOS()
            || (OperatingSystem.IsLinux() && IntPtr.Size == 8))) return;
        var clock = SystemSessionClock.Instance;
        Assert.True(clock.ObservesSuspend);
        TimeSpan start = clock.Now;
        long epoch = clock.SuspendEpoch;
        Assert.True(clock.Now >= start);
        Assert.True(clock.SuspendEpoch >= epoch);
    }

    [Fact]
    public void SessionClockSurfacesAClockReadFailure()
    {
        bool fail = false;
        var clock = new SystemSessionClock(
            () => fail ? throw new IOException("clock failed") : TimeSpan.Zero,
            () => TimeSpan.Zero);
        fail = true;
        Assert.Throws<IOException>(() => clock.Now);
        Assert.Throws<IOException>(() => clock.SuspendEpoch);
    }

    [Fact]
    public void MachClockConversionUsesWideArithmetic()
    {
        Assert.Equal(TimeSpan.FromTicks(6148914691236517),
            SystemSessionClock.ConvertMachTime(ulong.MaxValue, 100, 3000));
    }

    private static readonly SystemResetAuthorization Authorized = new(true, true);

    private sealed class LifecycleCoordinator : ISpiExternalSelectCoordinator
    {
        internal readonly TaskCompletionSource Entered = new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal readonly TaskCompletionSource Release = new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal readonly List<SpiExternalSelectNotification> Notifications = [];
        internal bool Block;
        internal bool Safe = true;
        internal bool SafeThroughReset = true;
        internal bool ResetSettled = true;
        internal Exception? Failure;
        internal Exception? AfterResetFailure;
        internal TaskCompletionSource? AfterResetRelease;
        internal readonly TaskCompletionSource AfterResetEntered = new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal ManualResetEventSlim? Blocking;
        internal Action? OnNotification;

        public ValueTask<SpiExternalSelectPreparation> PrepareExchangeAsync(
            SpiExternalSelectExchange exchange, CancellationToken cancellationToken) =>
            ValueTask.FromResult(new SpiExternalSelectPreparation(true, true, true, true));

        public ValueTask<SpiExternalSelectSafetyEvidence> FinishExchangeAsync(
            SpiExternalSelectExchange exchange, SpiExternalSelectOutcome outcome, CancellationToken cancellationToken) =>
            ValueTask.FromResult(new SpiExternalSelectSafetyEvidence(true, true));

        public async ValueTask<SpiExternalSelectSafetyEvidence> NotifyAsync(
            SpiExternalSelectNotification notification, CancellationToken cancellationToken)
        {
            lock (Notifications) Notifications.Add(notification);
            OnNotification?.Invoke();
            Entered.TrySetResult();
            Blocking?.Wait();
            if (Block) await Release.Task;
            if (notification == SpiExternalSelectNotification.AfterSystemReset)
            {
                AfterResetEntered.TrySetResult();
                if (AfterResetRelease is not null) await AfterResetRelease.Task;
                if (AfterResetFailure is not null) throw AfterResetFailure;
            }
            if (Failure is not null) throw Failure;
            return new(Safe, Safe)
            {
                SafeThroughoutSystemReset = SafeThroughReset,
                SystemResetSettledAndEarlierWritesExcluded = ResetSettled
            };
        }
    }

    private static SpiExternalSelectOwner Owner(LifecycleCoordinator coordinator)
    {
        var owner = new SpiExternalSelectOwner(coordinator);
        owner.ConfirmSafety(new(true, true));
        return owner;
    }

    private sealed class MetadataInspector(IFeatureReportReader expected) : IUsbMetadataInspector
    {
        internal UsbMetadataObservation Observation = ValidMetadata();
        internal int Calls;

        public UsbMetadataObservation Inspect(IFeatureReportReader reader)
        {
            Assert.Same(expected, reader);
            Calls++;
            return Observation;
        }
    }

    private static UsbMetadataObservation ValidMetadata(UsbDeviceSpeed speed = UsbDeviceSpeed.Full) =>
        new(UsbMetadataStatus.Observed, new UsbInterfaceMetadata(speed, 3, 0, 0,
            [new(0x01, 3, 64, 1), new(0x81, 3, 64, 1)]), null);

    private sealed class BlockingMetadataInspector(ManualResetEventSlim release) : IUsbMetadataInspector
    {
        internal TaskCompletionSource Finished = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public UsbMetadataObservation Inspect(IFeatureReportReader reader)
        {
            release.Wait();
            Finished.TrySetResult();
            return ValidMetadata();
        }
    }

    private sealed class FragmentBackend(Action onOutput) : IChannelStreamBackend
    {
        internal int Writes;
        public bool SupportsOutputInputInitiationOrdering => true;
        public bool SupportsFragmentedOutput => true;
        public void Start(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure) { }
        public Task<OutputDelivery> SubmitOutput(ReadOnlyMemory<byte> report)
        {
            Writes++;
            onOutput();
            return Task.FromResult(new OutputDelivery(true));
        }
        public void Dispose() { }
    }

    [Fact]
    public void MetadataUnavailableRequiresExplicitAcceptanceAndCannotBeBypassedAfterFailure()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        var inspector = new MetadataInspector(backend)
        {
            Observation = new(UsbMetadataStatus.Unavailable, null, "not exposed")
        };
        Assert.Throws<InvalidOperationException>(() => session.EnableUsbMetadataInspection(inspector, false));
        Assert.Throws<InvalidOperationException>(() => session.EnableUnverifiedBusIo());
        Assert.Equal(0, backend.StartCount);
        Assert.Null(session.LastUsbMetadata);

        var acceptedBackend = new Backend();
        using var accepted = HostSession.Open(acceptedBackend);
        var acceptedInspector = new MetadataInspector(acceptedBackend)
        {
            Observation = new(UsbMetadataStatus.Unavailable, null, "not exposed")
        };
        Assert.Equal(UsbMetadataStatus.Unavailable,
            accepted.EnableUsbMetadataInspection(acceptedInspector, true).Status);
        accepted.EnableUnverifiedBusIo();
        Assert.Equal(UsbMetadataStatus.Unavailable, accepted.LastUsbMetadata!.Status);
    }

    [Fact]
    public async Task MetadataIsRecheckedBeforeOutputAndAmbiguousBindingCannotBeAccepted()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        var inspector = new MetadataInspector(backend);
        session.EnableUsbMetadataInspection(inspector, true);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        await channel.TransferAsync(0x50, new byte[] { 0x01 }, 0);
        int sent = backend.Commands.Count;
        Assert.True(sent > 0);
        Assert.True(inspector.Calls >= 3);

        inspector.Observation = new(UsbMetadataStatus.Ambiguous, null, "interface changed");
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            channel.TransferAsync(0x50, new byte[] { 0x02 }, 0));
        Assert.Equal(sent, backend.Commands.Count);
        Assert.Null(session.LastUsbMetadata);
    }

    [Fact]
    public async Task MetadataFailureBetweenFragmentsFencesRemainingOutput()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        var inspector = new MetadataInspector(backend);
        session.EnableUsbMetadataInspection(inspector, false);
        var stream = new FragmentBackend(() =>
            inspector.Observation = new(UsbMetadataStatus.Ambiguous, null, "interface changed"));
        using var tracked = new TrackedChannelSession(stream, [(0x21, 100)],
            new Dictionary<byte, ushort> { [0x21] = 0 });
        _ = tracked.I2c(session, 0, false, TimeSpan.Zero);
        bool infoAttempted = false;
        await Assert.ThrowsAsync<CompletionUnknownException>(() =>
            tracked.ExchangeAsync(0x21, sequence =>
            {
                byte[] message = new byte[61];
                BinaryPrimitives.WriteUInt16LittleEndian(message, sequence);
                message[2] = 0x20;
                return new EncodedChannelRequest<byte[]>(message, response => response);
            }, TimeSpan.FromMilliseconds(50), _ => { }, () => infoAttempted = true));
        Assert.Equal(1, stream.Writes);
        Assert.True(infoAttempted);
        Assert.Null(session.LastUsbMetadata);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            tracked.ExchangeAsync(0x21, _ => throw new InvalidOperationException("must not prepare"),
                TimeSpan.FromSeconds(1), (byte[] _) => { }, () => { }));
    }

    [Fact]
    public void MetadataInspectionSnapshotsPropertiesAndCannotBeEnabledAfterBusIo()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        var endpoints = new List<UsbEndpointMetadata>
        {
            new(0x01, 3, 64, 4), new(0x81, 3, 64, 4)
        };
        var inspector = new MetadataInspector(backend)
        {
            Observation = new(UsbMetadataStatus.Observed,
                new UsbInterfaceMetadata(UsbDeviceSpeed.High, 3, 0, 0, endpoints), null)
        };
        var observed = session.EnableUsbMetadataInspection(inspector, false);
        endpoints.Clear();
        Assert.Equal(2, observed.Interface!.Endpoints.Count);
        inspector.Observation = ValidMetadata();
        session.EnableUnverifiedBusIo();
        Assert.Throws<InvalidOperationException>(() => session.EnableUsbMetadataInspection(inspector, false));
    }

    [Fact]
    public async Task BlockedMetadataInspectorTimesOutAndDoesNotEnableBusIo()
    {
        using var release = new ManualResetEventSlim();
        var backend = new Backend();
        using var session = HostSession.Open(backend, TimeProvider.System, TimeSpan.FromMilliseconds(50));
        var inspector = new BlockingMetadataInspector(release);
        try
        {
            Assert.Throws<ManagementCallTimeoutException>(() =>
                session.EnableUsbMetadataInspection(inspector, false));
            Assert.Throws<InvalidOperationException>(() => session.EnableUnverifiedBusIo());
            Assert.Equal(0, backend.StartCount);
            Assert.Null(session.LastUsbMetadata);
        }
        finally
        {
            release.Set();
            await inspector.Finished.Task.WaitAsync(TimeSpan.FromSeconds(2));
        }
    }

    [Theory]
    [InlineData(0)]
    [InlineData(1)]
    [InlineData(2)]
    [InlineData(3)]
    [InlineData(4)]
    [InlineData(5)]
    [InlineData(6)]
    public void InvalidUsbPropertiesAreRejectedBeforeChannelOutput(int invalid)
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        UsbInterfaceMetadata valid = ValidMetadata().Interface!;
        UsbInterfaceMetadata properties = invalid switch
        {
            0 => valid with { InterfaceClass = 0xff },
            1 => valid with { Endpoints = [new(0x81, 3, 64, 1)] },
            2 => valid with { Endpoints = [new(0x01, 2, 64, 1), new(0x81, 3, 64, 1)] },
            3 => valid with { Endpoints = [new(0x01, 3, 32, 1), new(0x81, 3, 64, 1)] },
            4 => valid with { Speed = UsbDeviceSpeed.High, Endpoints = [new(0x01, 3, 64, 5), new(0x81, 3, 64, 1)] },
            5 => valid with { Speed = UsbDeviceSpeed.Unknown },
            _ => valid with { Endpoints = [new(0x81, 3, 64, 1), new(0x82, 3, 64, 1)] }
        };
        var inspector = new MetadataInspector(backend)
        {
            Observation = new(UsbMetadataStatus.Observed, properties, null)
        };
        Assert.Throws<OhbpFormatException>(() => session.EnableUsbMetadataInspection(inspector, true));
        Assert.Throws<OhbpFormatException>(() => session.EnableUnverifiedBusIo());
        Assert.Empty(backend.Commands);
    }

    [Theory]
    [InlineData(false, true)]
    [InlineData(true, false)]
    public void SystemResetRequiresBothAuthorizations(bool noPriorReset, bool boardSafe)
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        Assert.Throws<InvalidOperationException>(() =>
            session.RequestSystemReset(new SystemResetAuthorization(noPriorReset, boardSafe)));
        Assert.Equal(0, backend.ResetWrites);
        Assert.Equal(SystemResetStatus.Ready, session.ReadInformation().ResetStatus);
    }

    [Fact]
    public void SystemResetIsRefusedWhileAlreadyRebooting()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        backend.SetResetStatus(SystemResetStatus.Rebooting);
        Assert.Throws<InvalidOperationException>(() => session.RequestSystemReset(Authorized));
        Assert.Equal(0, backend.ResetWrites);
        Assert.Equal(0, backend.DisposeCount);
    }

    [Fact]
    public async Task UnopenedSpiOwnerIsAssessedAndNotifiedAroundReset()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        var coordinator = new LifecycleCoordinator();
        var owner = Owner(coordinator);
        session.RegisterExternalSelectOwner(0, owner);
        session.RegisterExternalSelectOwner(0, owner);

        SystemResetOutcome outcome = session.RequestSystemReset(Authorized);
        Assert.True(outcome.Accepted);
        Assert.Equal(1, backend.ResetWrites);
        await outcome.LifecycleCompletion.WaitAsync(TimeSpan.FromSeconds(3));
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal([SpiExternalSelectNotification.BeforeSystemReset, SpiExternalSelectNotification.AfterSystemReset,
            SpiExternalSelectNotification.SessionClosed], coordinator.Notifications);
    }

    [Fact]
    public async Task UnsafeOwnerAssessmentBlocksResetAndRetainsQuarantine()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        var coordinator = new LifecycleCoordinator { Safe = false };
        var owner = Owner(coordinator);
        session.RegisterExternalSelectOwner(0, owner);
        Assert.Throws<InvalidOperationException>(() => session.RequestSystemReset(Authorized));
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.False(owner.IsSafe);
        Assert.Equal(0, backend.ResetWrites);
        Assert.Equal(SystemResetStatus.Ready, session.ReadSystemStatus());
    }

    [Fact]
    public async Task ResetAssessmentRetainsEarlierOwnerWhileAssessingUnopenedChannels()
    {
        var backend = new Backend();
        backend.AddSecondSpi();
        using var session = HostSession.Open(backend);
        var firstCoordinator = new LifecycleCoordinator();
        var secondCoordinator = new LifecycleCoordinator { Block = true };
        var first = Owner(firstCoordinator);
        var second = Owner(secondCoordinator);
        session.RegisterExternalSelectOwner(0, first);
        session.RegisterExternalSelectOwner(1, second);
        Task<SystemResetOutcome> reset = Task.Run(() => session.RequestSystemReset(Authorized));
        try
        {
            await secondCoordinator.Entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
            Assert.False(first.IsSafe);
            Assert.False(second.IsSafe);
        }
        finally { secondCoordinator.Release.TrySetResult(); }
        SystemResetOutcome outcome = await reset.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.True(outcome.Accepted);
        await outcome.LifecycleCompletion.WaitAsync(TimeSpan.FromSeconds(3));
        await Task.WhenAll(first.CallbackCompletions.Concat(second.CallbackCompletions)).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.True(first.IsSafe);
        Assert.True(second.IsSafe);
        Assert.Equal(1, backend.ResetWrites);
    }

    [Fact]
    public void ResetRequiresIndependentEvidenceThatSafetyPersistsThroughReset()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        var owner = Owner(new LifecycleCoordinator { SafeThroughReset = false });
        session.RegisterExternalSelectOwner(0, owner);
        Assert.Throws<InvalidOperationException>(() => session.RequestSystemReset(Authorized));
        Assert.Equal(0, backend.ResetWrites);
        Assert.True(owner.IsSafe);
    }

    [Fact]
    public async Task LateResetWriteRetainsOwnerUntilWriteAndPostResetNotificationFinish()
    {
        var backend = new Backend { ResetWriteRelease = new(TaskCreationOptions.RunContinuationsAsynchronously) };
        var coordinator = new LifecycleCoordinator
        {
            AfterResetRelease = new(TaskCreationOptions.RunContinuationsAsynchronously)
        };
        var owner = Owner(coordinator);
        using var session = HostSession.Open(backend, TimeProvider.System, TimeSpan.FromMilliseconds(250));
        using var other = HostSession.Open(new Backend());
        session.RegisterExternalSelectOwner(0, owner);
        other.RegisterExternalSelectOwner(0, owner);
        try
        {
            SystemResetOutcome outcome = await Task.Run(() => session.RequestSystemReset(Authorized, TimeSpan.Zero))
                .WaitAsync(TimeSpan.FromSeconds(3));
            Assert.IsType<ManagementCallTimeoutException>(outcome.AcceptanceError);
            Assert.False(outcome.LifecycleCompletion.IsCompleted);
            Assert.False(owner.IsSafe);
            Assert.Throws<InvalidOperationException>(() => other.RequestSystemReset(Authorized));
            Assert.False(coordinator.AfterResetEntered.Task.IsCompleted);
            backend.ResetWriteRelease.SetResult();
            await coordinator.AfterResetEntered.Task.WaitAsync(TimeSpan.FromSeconds(3));
            Assert.False(outcome.LifecycleCompletion.IsCompleted);
            Assert.False(owner.IsSafe);
            Assert.Throws<InvalidOperationException>(() => other.RequestSystemReset(Authorized));
            coordinator.AfterResetRelease.SetResult();
            await outcome.LifecycleCompletion.WaitAsync(TimeSpan.FromSeconds(3));
            await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
            Assert.False(outcome.Accepted);
            Assert.Equal(1, backend.ResetWrites);
        }
        finally
        {
            backend.ResetWriteRelease.TrySetResult();
            coordinator.AfterResetRelease.TrySetResult();
        }
    }

    [Fact]
    public async Task PostResetCallbackFailureIsReportedWithoutChangingAcceptedResult()
    {
        var backend = new Backend();
        var coordinator = new LifecycleCoordinator { AfterResetFailure = new IOException("post-reset failure") };
        var owner = Owner(coordinator);
        using var session = HostSession.Open(backend);
        session.RegisterExternalSelectOwner(0, owner);
        SystemResetOutcome outcome = session.RequestSystemReset(Authorized);
        Assert.True(outcome.Accepted);
        await Assert.ThrowsAsync<AggregateException>(() => outcome.LifecycleCompletion.WaitAsync(TimeSpan.FromSeconds(3)));
        Assert.False(owner.IsSafe);
        Assert.Contains(owner.CallbackCompletions, task => !task.IsCompleted);
        Assert.Throws<InvalidOperationException>(() => owner.ConfirmSafety(new(true, true)));
        Assert.Equal(1, backend.ResetWrites);
    }

    [Fact]
    public async Task MissingPostResetSettlementKeepsOwnerQuarantined()
    {
        var backend = new Backend();
        var coordinator = new LifecycleCoordinator { ResetSettled = false };
        var owner = Owner(coordinator);
        using var session = HostSession.Open(backend);
        session.RegisterExternalSelectOwner(0, owner);
        SystemResetOutcome outcome = session.RequestSystemReset(Authorized);
        Assert.True(outcome.Accepted);
        await Assert.ThrowsAsync<AggregateException>(() => outcome.LifecycleCompletion.WaitAsync(TimeSpan.FromSeconds(3)));
        Assert.False(owner.IsSafe);
        Assert.Throws<InvalidOperationException>(() => owner.ConfirmSafety(new(true, true)));
        Assert.Equal(1, backend.ResetWrites);
    }

    [Fact]
    public async Task FailedPostResetAssessmentRetainsAllOwners()
    {
        var backend = new Backend();
        backend.AddSecondSpi();
        using var session = HostSession.Open(backend);
        var first = Owner(new LifecycleCoordinator());
        var second = Owner(new LifecycleCoordinator { ResetSettled = false });
        session.RegisterExternalSelectOwner(0, first);
        session.RegisterExternalSelectOwner(1, second);
        SystemResetOutcome outcome = session.RequestSystemReset(Authorized);
        await Assert.ThrowsAsync<AggregateException>(() => outcome.LifecycleCompletion.WaitAsync(TimeSpan.FromSeconds(3)));
        Assert.False(first.IsSafe);
        Assert.False(second.IsSafe);
        Assert.Throws<InvalidOperationException>(() => first.ConfirmSafety(new(true, true)));
        Assert.Throws<InvalidOperationException>(() => second.ConfirmSafety(new(true, true)));
        var settled = new SpiExternalSelectSafetyEvidence(true, true)
        {
            SystemResetSettledAndEarlierWritesExcluded = true
        };
        Assert.Throws<InvalidOperationException>(() => outcome.ConfirmExternalSelectRecovery(
            new Dictionary<SpiExternalSelectOwner, SpiExternalSelectSafetyEvidence> { [first] = settled }));
        Assert.Throws<InvalidOperationException>(() => outcome.ConfirmExternalSelectRecovery(
            new Dictionary<SpiExternalSelectOwner, SpiExternalSelectSafetyEvidence>
            {
                [first] = settled, [second] = new(true, true)
            }));
        outcome.ConfirmExternalSelectRecovery(
            new Dictionary<SpiExternalSelectOwner, SpiExternalSelectSafetyEvidence>
            {
                [first] = settled, [second] = settled
            });
        await Assert.ThrowsAsync<AggregateException>(() =>
            Task.WhenAll(first.CallbackCompletions.Concat(second.CallbackCompletions))
                .WaitAsync(TimeSpan.FromSeconds(3)));
        Assert.True(first.IsSafe);
        Assert.True(second.IsSafe);
    }

    [Fact]
    public async Task OtherSessionLossDuringPostResetAssessmentKeepsOwnerQuarantined()
    {
        var lostBackend = new Backend();
        using var lost = HostSession.Open(lostBackend);
        lost.EnableUnverifiedBusIo();
        using var session = HostSession.Open(new Backend());
        var coordinator = new LifecycleCoordinator
        {
            AfterResetRelease = new(TaskCreationOptions.RunContinuationsAsynchronously)
        };
        var owner = Owner(coordinator);
        lost.RegisterExternalSelectOwner(0, owner);
        session.RegisterExternalSelectOwner(0, owner);
        try
        {
            SystemResetOutcome outcome = session.RequestSystemReset(Authorized);
            await coordinator.AfterResetEntered.Task.WaitAsync(TimeSpan.FromSeconds(3));
            await Task.Run(() => lostBackend.FailChannel(new IOException("other session lost")))
                .WaitAsync(TimeSpan.FromSeconds(3));
            coordinator.AfterResetRelease.SetResult();
            await Assert.ThrowsAsync<AggregateException>(() => outcome.LifecycleCompletion.WaitAsync(TimeSpan.FromSeconds(3)));
            Assert.False(owner.IsSafe);
            Assert.Throws<InvalidOperationException>(() => owner.ConfirmSafety(new(true, true)));
        }
        finally { coordinator.AfterResetRelease.TrySetResult(); }
    }

    [Fact]
    public async Task LateResetWriteFailureIsRetainedAndDoesNotSkipPostResetNotification()
    {
        var backend = new Backend
        {
            ResetWriteRelease = new(TaskCreationOptions.RunContinuationsAsynchronously),
            FailResetWrite = true
        };
        var coordinator = new LifecycleCoordinator();
        var owner = Owner(coordinator);
        using var session = HostSession.Open(backend, TimeProvider.System, TimeSpan.FromMilliseconds(250));
        session.RegisterExternalSelectOwner(0, owner);
        try
        {
            SystemResetOutcome outcome = await Task.Run(() => session.RequestSystemReset(Authorized, TimeSpan.Zero))
                .WaitAsync(TimeSpan.FromSeconds(3));
            Assert.IsType<ManagementCallTimeoutException>(outcome.AcceptanceError);
            backend.ResetWriteRelease.SetResult();
            AggregateException error = await Assert.ThrowsAsync<AggregateException>(
                () => outcome.LifecycleCompletion.WaitAsync(TimeSpan.FromSeconds(3)));
            Assert.Contains(error.InnerExceptions, item => item is IOException);
            await coordinator.AfterResetEntered.Task.WaitAsync(TimeSpan.FromSeconds(3));
            await Assert.ThrowsAsync<IOException>(() => outcome.CleanupCompletion.WaitAsync(TimeSpan.FromSeconds(3)));
            Assert.False(outcome.Accepted);
            Assert.Equal(1, backend.ResetWrites);
        }
        finally { backend.ResetWriteRelease.TrySetResult(); }
    }

    [Fact]
    public async Task OtherSessionLossBeforeHandoffRefusesReset()
    {
        var lostBackend = new Backend();
        using var lost = HostSession.Open(lostBackend);
        lost.EnableUnverifiedBusIo();
        var backend = new Backend();
        using var session = HostSession.Open(backend, TimeProvider.System, TimeSpan.FromSeconds(2));
        var coordinator = new LifecycleCoordinator { Block = true };
        var owner = Owner(coordinator);
        lost.RegisterExternalSelectOwner(0, owner);
        session.RegisterExternalSelectOwner(0, owner);
        Task<SystemResetOutcome> reset = Task.Run(() => session.RequestSystemReset(Authorized));
        try
        {
            await coordinator.Entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
            await Task.Run(() => lostBackend.FailChannel(new IOException("other session lost")))
                .WaitAsync(TimeSpan.FromSeconds(3));
        }
        finally { coordinator.Release.TrySetResult(); }
        await Assert.ThrowsAsync<InvalidOperationException>(() => reset.WaitAsync(TimeSpan.FromSeconds(3)));
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal(0, backend.ResetWrites);
    }

    [Fact]
    public async Task OtherSessionLossAfterHandoffCannotReleaseSafetyBeforeLateWrite()
    {
        var lostBackend = new Backend();
        using var lost = HostSession.Open(lostBackend);
        lost.EnableUnverifiedBusIo();
        var backend = new Backend { ResetWriteRelease = new(TaskCreationOptions.RunContinuationsAsynchronously) };
        using var session = HostSession.Open(backend, TimeProvider.System, TimeSpan.FromMilliseconds(250));
        var coordinator = new LifecycleCoordinator();
        var owner = Owner(coordinator);
        lost.RegisterExternalSelectOwner(0, owner);
        session.RegisterExternalSelectOwner(0, owner);
        try
        {
            Task<SystemResetOutcome> reset = Task.Run(() => session.RequestSystemReset(Authorized, TimeSpan.Zero));
            await backend.ResetWriteStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
            await Task.Run(() => lostBackend.FailChannel(new IOException("other session lost")))
                .WaitAsync(TimeSpan.FromSeconds(3));
            SystemResetOutcome outcome = await reset.WaitAsync(TimeSpan.FromSeconds(3));
            Assert.IsType<ManagementCallTimeoutException>(outcome.AcceptanceError);
            Assert.False(owner.IsSafe);
            Assert.False(outcome.LifecycleCompletion.IsCompleted);
            Assert.False(coordinator.AfterResetEntered.Task.IsCompleted);
            backend.ResetWriteRelease.SetResult();
            await outcome.LifecycleCompletion.WaitAsync(TimeSpan.FromSeconds(3));
            await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
            Assert.Equal(1, backend.ResetWrites);
        }
        finally { backend.ResetWriteRelease.TrySetResult(); }
    }

    [Fact]
    public void OwnerRegistrationValidatesChannelAndDoesNotReplaceAnOwner()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        var owner = Owner(new LifecycleCoordinator());
        Assert.Throws<ArgumentOutOfRangeException>(() => session.RegisterExternalSelectOwner(1, owner));
        session.RegisterExternalSelectOwner(0, owner);
        Assert.Throws<InvalidOperationException>(() =>
            session.RegisterExternalSelectOwner(0, Owner(new LifecycleCoordinator())));
        session.EnableUnverifiedBusIo();
        using var channel = session.Spi(0, 2, false);
        Assert.Throws<InvalidOperationException>(() => session.Spi(0, 2, true));
    }

    [Fact]
    public void OwnerCannotBeRegisteredAfterAnIncompatibleSpiHandleWasOpened()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.Spi(0, 2, true);
        Assert.Throws<InvalidOperationException>(() =>
            session.RegisterExternalSelectOwner(0, Owner(new LifecycleCoordinator())));
    }

    [Fact]
    public async Task RegisteredExternalOwnerIsSharedAndReplacementReceivesSessionLoss()
    {
        var backend = new Backend();
        backend.SetSpiExternal();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        var first = Owner(new LifecycleCoordinator());
        var replacementCoordinator = new LifecycleCoordinator();
        var replacement = Owner(replacementCoordinator);
        session.RegisterExternalSelectOwner(0, first);
        using var firstHandle = session.Spi(0, 2, false);
        using var secondHandle = session.Spi(0, 2, false);
        firstHandle.SetExternalSelectOwner(replacement);
        Assert.False(first.IsSafe);

        var request = new SpiOperationRequest(null, null, 1, 0, false, true, true, 0);
        var result = await secondHandle.ExchangeAsync(request, new byte[] { 1 }, 0)
            .WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal(SpiResponseAttribution.Unverified,
            Assert.IsType<SpiExternalSelectOutcome.PeerResult>(result.ExternalSelectOutcome).Attribution);
        await Task.WhenAll(replacement.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        backend.FailChannel(new IOException("disconnected"));
        await replacementCoordinator.Entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
        await Task.WhenAll(replacement.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Contains(SpiExternalSelectNotification.SessionClosed, replacementCoordinator.Notifications);
        Assert.Empty(((LifecycleCoordinator)first.Coordinator).Notifications);
    }

    [Fact]
    public async Task ResetAssessmentTimeoutRetainsCallbackAndReleasesSessionBarrier()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend, TimeProvider.System, TimeSpan.FromMilliseconds(250));
        session.EnableUnverifiedBusIo();
        var coordinator = new LifecycleCoordinator { Block = true };
        var owner = Owner(coordinator);
        session.RegisterExternalSelectOwner(0, owner);

        Task<SystemResetOutcome> reset = Task.Run(() => session.RequestSystemReset(Authorized));
        await coordinator.Entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Throws<InvalidOperationException>(() => session.RequestSystemReset(Authorized));
        Assert.Throws<InvalidOperationException>(() => session.RegisterExternalSelectOwner(0, owner));
        Assert.Equal(SystemResetStatus.Ready,
            await Task.Run(session.ReadSystemStatus).WaitAsync(TimeSpan.FromSeconds(3)));
        await Assert.ThrowsAsync<TimeoutException>(() => reset.WaitAsync(TimeSpan.FromSeconds(3)));
        Assert.Equal(0, backend.ResetWrites);
        Assert.Equal(SystemResetStatus.Ready, session.ReadSystemStatus());
        Assert.False(owner.IsSafe);
        Assert.Contains(owner.CallbackCompletions, task => !task.IsCompleted);
        Assert.Throws<InvalidOperationException>(() => session.RequestSystemReset(Authorized));

        coordinator.Release.SetResult();
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.True(owner.IsSafe);
    }

    [Fact]
    public async Task CompetingResetIsRejectedWhileResetWriteIsBlocked()
    {
        var backend = new Backend
        {
            ResetWriteRelease = new(TaskCreationOptions.RunContinuationsAsynchronously)
        };
        using var session = HostSession.Open(backend, TimeProvider.System, TimeSpan.FromSeconds(5));
        Task<SystemResetOutcome> first = Task.Run(() => session.RequestSystemReset(Authorized));
        try
        {
            await backend.ResetWriteStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
            await Assert.ThrowsAsync<InvalidOperationException>(() =>
                Task.Run(() => session.RequestSystemReset(Authorized)).WaitAsync(TimeSpan.FromSeconds(3)));
        }
        finally { backend.ResetWriteRelease.SetResult(); }
        Assert.True((await first.WaitAsync(TimeSpan.FromSeconds(3))).Accepted);
        Assert.Equal(1, backend.ResetWrites);
    }

    [Fact]
    public void CallerDirectedResetCanProceedAfterAnEarlierStreamFailureWithoutOwners()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        backend.FailChannel(new IOException("disconnected"));
        SystemResetOutcome result = session.RequestSystemReset(Authorized);
        Assert.True(result.Accepted);
        Assert.Equal(1, backend.ResetWrites);
    }

    [Fact]
    public async Task TimedOutOwnerFailureRemainsObservableAndUnsafe()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend, TimeProvider.System, TimeSpan.FromMilliseconds(250));
        var coordinator = new LifecycleCoordinator { Block = true, Failure = new IOException("assessment failed") };
        var owner = Owner(coordinator);
        session.RegisterExternalSelectOwner(0, owner);
        Task<SystemResetOutcome> reset = Task.Run(() => session.RequestSystemReset(Authorized));
        await coordinator.Entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
        await Assert.ThrowsAsync<TimeoutException>(() => reset.WaitAsync(TimeSpan.FromSeconds(3)));
        coordinator.Release.SetResult();
        await Assert.ThrowsAsync<IOException>(() => Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3)));
        Assert.False(owner.IsSafe);
        Assert.Equal(0, backend.ResetWrites);
    }

    [Fact]
    public async Task SynchronouslyBlockedOwnerCannotDelayResetAssessmentIndefinitely()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend, TimeProvider.System, TimeSpan.FromMilliseconds(250));
        using var release = new ManualResetEventSlim();
        var coordinator = new LifecycleCoordinator { Blocking = release };
        var owner = Owner(coordinator);
        session.RegisterExternalSelectOwner(0, owner);
        try
        {
            Task<SystemResetOutcome> reset = Task.Run(() => session.RequestSystemReset(Authorized));
            await coordinator.Entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
            await Assert.ThrowsAsync<TimeoutException>(() => reset.WaitAsync(TimeSpan.FromSeconds(3)));
            Assert.False(owner.IsSafe);
            Assert.Contains(owner.CallbackCompletions, task => !task.IsCompleted);
            Assert.Equal(0, backend.ResetWrites);
        }
        finally { release.Set(); }
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
    }

    [Fact]
    public async Task ManagementOnlySessionChangeNotifiesUnopenedOwner()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        var coordinator = new LifecycleCoordinator();
        var owner = Owner(coordinator);
        session.RegisterExternalSelectOwner(0, owner);
        backend.ChangeSession();
        Assert.Throws<SessionChangedException>(() => session.ReadInformation());
        await coordinator.Entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal([SpiExternalSelectNotification.SessionClosed], coordinator.Notifications);
    }

    [Fact]
    public async Task StreamFailureAndCloseNotifyRegisteredOwnerWithoutBlockingInput()
    {
        var backend = new Backend();
        var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        var coordinator = new LifecycleCoordinator { Block = true };
        var owner = Owner(coordinator);
        coordinator.OnNotification = () =>
        {
            Assert.Throws<InvalidOperationException>(() => session.ReadInformation());
            Assert.Throws<InvalidOperationException>(() => session.Dispose());
            Assert.Throws<InvalidOperationException>(() => channel.ReadInfo());
            Assert.Throws<InvalidOperationException>(() => channel.Dispose());
        };
        session.RegisterExternalSelectOwner(0, owner);
        await Task.Run(() => backend.FailChannel(new IOException("disconnected"))).WaitAsync(TimeSpan.FromSeconds(3));
        await coordinator.Entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.False(owner.IsSafe);
        Assert.Throws<InvalidOperationException>(() => session.RegisterExternalSelectOwner(0, owner));
        await Task.Run(session.Dispose).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal(1, backend.DisposeCount);
        Assert.Equal([SpiExternalSelectNotification.SessionClosed], coordinator.Notifications);
        coordinator.Release.SetResult();
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
    }

    [Fact]
    public async Task OwnerQuarantineSurvivesUseByAnotherSession()
    {
        var firstBackend = new Backend();
        using var first = HostSession.Open(firstBackend);
        first.EnableUnverifiedBusIo();
        using var second = HostSession.Open(new Backend());
        var coordinator = new LifecycleCoordinator { Block = true };
        var owner = Owner(coordinator);
        first.RegisterExternalSelectOwner(0, owner);
        second.RegisterExternalSelectOwner(0, owner);
        firstBackend.FailChannel(new IOException("disconnected"));
        await coordinator.Entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
        Assert.False(owner.IsSafe);
        Assert.Throws<InvalidOperationException>(() => second.RequestSystemReset(Authorized));
        coordinator.Release.SetResult();
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
    }

    [Fact]
    public async Task FailureQuarantinesOwnerBeforeNotificationWaitsForSessionLock()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend, TimeProvider.System, TimeSpan.FromSeconds(5));
        session.EnableUnverifiedBusIo();
        var coordinator = new LifecycleCoordinator();
        var owner = Owner(coordinator);
        session.RegisterExternalSelectOwner(0, owner);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        backend.FeatureReadRelease = release;
        try
        {
            Task<AdapterInformation> read = Task.Run(session.ReadInformation);
            await backend.FeatureReadStarted.Task.WaitAsync(TimeSpan.FromSeconds(3));
            await Task.Run(() => backend.FailChannel(new IOException("disconnected"))).WaitAsync(TimeSpan.FromSeconds(3));
            Assert.False(owner.IsSafe);
            await Task.Delay(100);
            Assert.False(coordinator.Entered.Task.IsCompleted);
            release.TrySetResult();
            await read.WaitAsync(TimeSpan.FromSeconds(3));
            await coordinator.Entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
            await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        }
        finally { release.TrySetResult(); }
    }

    [Fact]
    public async Task CloseDuringResetAssessmentInvalidatesOwnerWithoutWaitingForCallback()
    {
        var backend = new Backend();
        var session = HostSession.Open(backend, TimeProvider.System, TimeSpan.FromSeconds(2));
        session.EnableUnverifiedBusIo();
        var coordinator = new LifecycleCoordinator { Block = true };
        var owner = Owner(coordinator);
        session.RegisterExternalSelectOwner(0, owner);
        Task<SystemResetOutcome> reset = Task.Run(() => session.RequestSystemReset(Authorized));
        await coordinator.Entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
        await Task.Run(session.Dispose).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.False(owner.IsSafe);
        coordinator.Release.SetResult();
        await Assert.ThrowsAnyAsync<Exception>(() => reset.WaitAsync(TimeSpan.FromSeconds(3)));
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal(0, backend.ResetWrites);
        Assert.Contains(SpiExternalSelectNotification.SessionClosed, coordinator.Notifications);
    }

    [Fact]
    public async Task StreamFailureDuringResetAssessmentCannotPermitReset()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend, TimeProvider.System, TimeSpan.FromSeconds(2));
        session.EnableUnverifiedBusIo();
        var coordinator = new LifecycleCoordinator { Block = true };
        var owner = Owner(coordinator);
        session.RegisterExternalSelectOwner(0, owner);
        Task<SystemResetOutcome> reset = Task.Run(() => session.RequestSystemReset(Authorized));
        await coordinator.Entered.Task.WaitAsync(TimeSpan.FromSeconds(3));
        await Task.Run(() => backend.FailChannel(new IOException("disconnected"))).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.False(owner.IsSafe);
        coordinator.Release.SetResult();
        await Assert.ThrowsAnyAsync<Exception>(() => reset.WaitAsync(TimeSpan.FromSeconds(3)));
        await Task.WhenAll(owner.CallbackCompletions).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal(0, backend.ResetWrites);
        Assert.Contains(SpiExternalSelectNotification.SessionClosed, coordinator.Notifications);
    }

    [Fact]
    public async Task AcceptedSystemResetFencesChannelsAndClosesTheSession()
    {
        var backend = new Backend();
        var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        var outcome = session.RequestSystemReset(Authorized);
        Assert.True(outcome.Accepted);
        Assert.True(outcome.DisconnectObserved);
        Assert.Equal(1, backend.ResetWrites);
        Assert.Equal(1, backend.DisposeCount);
        await Assert.ThrowsAnyAsync<Exception>(() => channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000));
        Assert.Empty(backend.Commands);
        Assert.Throws<ObjectDisposedException>(() => session.RequestSystemReset(Authorized));
        Assert.Equal(1, backend.ResetWrites);
    }

    [Fact]
    public void UnknownAcceptanceClosesTheSessionAndCannotConfirmRestart()
    {
        var backend = new Backend { FailResetWrite = true };
        var session = HostSession.Open(backend);
        var outcome = session.RequestSystemReset(Authorized);
        Assert.False(outcome.Accepted);
        Assert.IsType<IOException>(outcome.AcceptanceError);
        Assert.False(outcome.DisconnectObserved);
        Assert.Equal(1, backend.DisposeCount);
        var returning = new Backend();
        returning.RestartWithNewSession();
        returning.SetAllChannelStates(3);
        using var next = HostSession.Open(returning);
        Assert.Throws<InvalidOperationException>(() => next.EnableBusIoAfterSystemReset(outcome));
        Assert.Throws<InvalidOperationException>(() => next.I2c(0));
    }

    [Fact]
    public async Task VerifiedRestartEnablesTrustedChannelHistoryOnce()
    {
        var outcome = HostSession.Open(new Backend()).RequestSystemReset(Authorized);
        var returning = new Backend();
        returning.RestartWithNewSession();
        returning.SetAllChannelStates(3);
        using var session = HostSession.Open(returning);
        session.EnableBusIoAfterSystemReset(outcome);
        using var i2c = session.I2c(0);
        var error = await Record.ExceptionAsync(() => i2c.ResetAsync());
        Assert.False(error is InvalidOperationException { Message: "Channel reset requires verified history" });
        Assert.NotEmpty(returning.Commands);

        var again = new Backend();
        again.RestartWithNewSession();
        again.SetAllChannelStates(3);
        using var reused = HostSession.Open(again);
        Assert.Throws<InvalidOperationException>(() => reused.EnableBusIoAfterSystemReset(outcome));
    }

    [Fact]
    public void GuardCanRemainHeldAcrossAnAssuredResetHandover()
    {
        string path = Path.Combine(Path.GetTempPath(), "openhidbus-" + Guid.NewGuid().ToString("N"));
        try
        {
            var assurance = new CooperativeOwnershipAssurance(true, true, true, true);
            using var guard = CooperativeOwnership.Initialize(path, assurance);
            var outcome = HostSession.Open(new Backend(), guard).RequestSystemReset(Authorized);
            Assert.True(outcome.Accepted);
            Assert.True(outcome.DisconnectObserved);

            var returning = new Backend();
            returning.RestartWithNewSession();
            returning.SetAllChannelStates(3);
            guard.AuthorizeHandover(assurance);
            Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(path));
            using (var session = HostSession.Open(returning, guard))
            {
                Assert.Throws<InvalidOperationException>(() => session.I2c(0));
                session.EnableBusIoAfterSystemReset(outcome);
                using var channel = session.I2c(0);
                Assert.Empty(returning.Commands);
            }
            guard.Release(assurance);
        }
        finally { File.Delete(path); }
    }

    [Theory]
    [InlineData("same-session")]
    [InlineData("channel-state")]
    [InlineData("no-disconnect")]
    [InlineData("opened-before")]
    public void RestartEvidenceIsRejectedWhenContradictedOrMissing(string fault)
    {
        var resetting = new Backend { Disconnects = fault != "no-disconnect" };
        var resettingSession = HostSession.Open(resetting);
        var returning = new Backend();
        if (fault != "same-session") returning.RestartWithNewSession();
        returning.SetAllChannelStates(fault == "channel-state" ? (byte)0 : (byte)3);
        HostSession? early = fault == "opened-before" ? HostSession.Open(returning) : null;
        var outcome = resettingSession.RequestSystemReset(Authorized);
        using var session = early ?? HostSession.Open(returning);
        Assert.Throws<InvalidOperationException>(() => session.EnableBusIoAfterSystemReset(outcome));
        Assert.Throws<InvalidOperationException>(() => session.I2c(0));
        Assert.Empty(returning.Commands);
    }

    [Fact]
    public async Task ObservedResumeRevalidatesBeforeOutputHandoff()
    {
        var backend = new Backend();
        var clock = new FakeClock();
        using var session = HostSession.Open(backend);
        session.Clock = clock;
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        await channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000);
        Interlocked.Increment(ref clock.Epoch);
        await channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000);
        Assert.Equal(new byte[] { 0x21, 0x20, 0x20 }, backend.Commands);

        Interlocked.Increment(ref clock.Epoch);
        backend.ChangeSession();
        await Assert.ThrowsAnyAsync<Exception>(() => channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000));
        Assert.Equal(3, backend.Commands.Count);
    }

    [Fact]
    public async Task UnverifiedSessionExposesSharedI2cHandlesWithoutImplicitReset()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        Assert.Throws<InvalidOperationException>(() => session.I2c(0));
        session.EnableUnverifiedBusIo();
        using var first = session.I2c(0);
        using var second = session.I2c(0);
        var result = await first.TransferAsync(0x50, new byte[] { 4 }, 2, 100_000);
        Assert.Equal(new byte[] { 1, 2 }, result.Transfer!.ReadData);
        first.Dispose();
        await Assert.ThrowsAsync<ObjectDisposedException>(() =>
            first.TransferAsync(0x50, new byte[] { 4 }, 0, 100_000));
        var probe = await second.ProbeWriteAsync(0x50, 100_000);
        Assert.Equal(0, probe.Transfer!.Status);
        Assert.Null(probe.ClockPreparation);
        Assert.Equal(new byte[] { 0x21, 0x20, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task OmittedClocksOnAlreadyReadyChannelsDoNotRequireLocalHistory()
    {
        var backend = new Backend();
        backend.SetI2cState(0);
        backend.SetSpiState(0);
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var i2c = session.I2c(0);
        using var spi = session.Spi(0, 2, true);

        var probe = await i2c.ProbeWriteAsync(0x50);
        var exchange = await spi.ExchangeAsync(
            new SpiOperationRequest(null, null, 1, 0, false, true, true, 0), new byte[] { 1 }, 1);
        Assert.Null(probe.ClockPreparation);
        Assert.Null(exchange.Clock);
        Assert.Equal(0, probe.Transfer!.Status);
        Assert.Equal(0, exchange.Exchange!.Status);
        Assert.Equal(new byte[] { 0x20, 0x40 }, backend.Commands);
    }

    [Fact]
    public async Task UnexpectedStateThreeObservedThroughInfoFencesOtherChannels()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var first = session.I2c(0);
        using var other = session.I2c(1);
        await first.ProbeWriteAsync(0x50, 100_000);
        backend.SetI2cState(3);
        Assert.Throws<SessionChangedException>(() => session.ReadInformation());
        await Assert.ThrowsAsync<InvalidOperationException>(() => other.ProbeWriteAsync(0x50));
        Assert.Equal(new byte[] { 0x21, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task ObservedRebootFencesExistingHandlesEvenIfStatusReturnsToReady()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        backend.SetResetStatus(SystemResetStatus.Rebooting);
        Assert.Equal(SystemResetStatus.Rebooting, session.ReadSystemStatus());
        backend.SetResetStatus(SystemResetStatus.Ready);
        Assert.Equal(SystemResetStatus.Ready, session.ReadSystemStatus());
        await Assert.ThrowsAsync<CompletionUnknownException>(() => channel.ProbeWriteAsync(0x50));
        Assert.Empty(backend.Commands);
    }

    [Fact]
    public async Task UnsolicitedInputOnAdvertisedChannelDoesNotQuarantineOtherChannels()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        backend.Receive(0x23);
        using var first = session.I2c(0);
        using var affected = session.I2c(1);
        Assert.Equal(0, (await first.ProbeWriteAsync(0x50, 100_000)).Transfer!.Status);
        await Assert.ThrowsAsync<InvalidOperationException>(() => affected.ProbeWriteAsync(0x50));
        Assert.Equal(new byte[] { 0x21, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task InputForAdvertisedChannelWithInvalidInfoDoesNotStopOtherChannels()
    {
        var backend = new Backend();
        backend.InvalidateSecondI2cInfo();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        backend.Receive(0x23);
        Assert.Throws<InvalidOperationException>(() => session.I2c(1));
        using var first = session.I2c(0);
        Assert.Equal(0, (await first.ProbeWriteAsync(0x50, 100_000)).Transfer!.Status);
    }

    [Fact]
    public async Task SpiRequiresBoardPolarityAndExplicitNoExternalSelects()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        Assert.Throws<InvalidOperationException>(() => session.Spi(0, 2, false));
        using var channel = session.Spi(0, 2, true);
        var request = new SpiOperationRequest(new SpiConfiguration(2, 0, 10, 5),
            1_000_000, 1, 0, false, true, true, 0);
        var result = await channel.ExchangeAsync(request, new byte[] { 1 }, 2);
        Assert.Equal(new byte[] { 1, 2 }, result.Exchange!.ReadData);
        Assert.Equal(new byte[] { 0x41, 0x40 }, backend.Commands);
    }

    [Fact]
    public async Task ExternalSelectCallbackCannotReenterItsSessionOrI2cHandle()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);

        using (SpiExternalSelectCallbackScope.Enter(session))
        {
            Assert.Throws<InvalidOperationException>(() => session.ReadInformation());
            Assert.Throws<InvalidOperationException>(() => session.I2c(0));
            Assert.Throws<InvalidOperationException>(() => session.RequestSystemReset(Authorized));
            Assert.Throws<InvalidOperationException>(() => session.Dispose());
            Assert.Throws<InvalidOperationException>(() => channel.ReadInfo());
            Assert.Throws<InvalidOperationException>(() => channel.Dispose());
            await Assert.ThrowsAsync<InvalidOperationException>(() =>
                channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000));
        }

        Assert.Equal(0, backend.ResetWrites);
        Assert.Equal(0, (await channel.ProbeWriteAsync(0x50, 100_000)).Transfer!.Status);
    }

    [Fact]
    public void FailedStreamStartupClosesOwnedBackend()
    {
        var backend = new Backend { FailStart = true };
        var session = HostSession.Open(backend);
        Assert.Throws<IOException>(() => session.EnableUnverifiedBusIo());
        Assert.Throws<ObjectDisposedException>(() => session.ReadI2cInfo(0));
        session.Dispose();
        Assert.Equal(1, backend.DisposeCount);
        Assert.Empty(backend.Commands);
    }

    [Fact]
    public async Task ClosingTheSessionInvalidatesItsChannelHandles()
    {
        var backend = new Backend();
        var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        session.Dispose();
        await Assert.ThrowsAsync<ObjectDisposedException>(() =>
            channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000));
        Assert.Equal(1, backend.DisposeCount);
        Assert.Empty(backend.Commands);
    }

    [Fact]
    public async Task UnverifiedHistoryCannotAuthorizeAChannelReset()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var i2c = session.I2c(0);
        using var spi = session.Spi(0, 2, true);
        await Assert.ThrowsAsync<InvalidOperationException>(() => i2c.ResetAsync());
        await Assert.ThrowsAsync<InvalidOperationException>(() => spi.ResetAsync());
        Assert.Empty(backend.Commands);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task CancellationWhileWaitingOnSharedChannelDoesNotSubmitQueuedWork(bool sameHandle)
    {
        var completion = new TaskCompletionSource<OutputDelivery>(
            TaskCreationOptions.RunContinuationsAsynchronously);
        var backend = new Backend { FirstOutputCompletion = completion };
        backend.SetI2cState(0);
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var firstHandle = session.I2c(0);
        using var secondHandle = session.I2c(0);
        using var cancellation = new CancellationTokenSource();

        Task<I2cOperationResult> first = firstHandle.ProbeWriteAsync(0x50);
        Task<I2cOperationResult> second = (sameHandle ? firstHandle : secondHandle).ProbeWriteAsync(0x51,
            cancellationToken: cancellation.Token);
        cancellation.Cancel();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => second);
        Assert.Single(backend.Commands);
        completion.SetResult(new OutputDelivery(true));
        Assert.NotNull((await first).Transfer);
        Assert.Single(backend.Commands);
    }

    [Fact]
    public async Task CancellationDuringPreparationDoesNotDiscardItsResultOrInterruptTheTransfer()
    {
        var completion = new TaskCompletionSource<OutputDelivery>(
            TaskCreationOptions.RunContinuationsAsynchronously);
        var backend = new Backend { FirstOutputCompletion = completion };
        backend.SetI2cState(3);
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        using var cancellation = new CancellationTokenSource();

        Task<I2cOperationResult> operation = channel.TransferAsync(0x50, new byte[] { 1 }, 0,
            100_000, cancellationToken: cancellation.Token);
        cancellation.Cancel();
        Assert.False(operation.IsCompleted);
        completion.SetResult(new OutputDelivery(true));
        var result = await operation;
        Assert.NotNull(result.ClockPreparation);
        Assert.NotNull(result.Transfer);
        Assert.Equal(new byte[] { 0x21, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task CancellationAfterAdmissionDoesNotDiscardTheCommittedResult()
    {
        var completion = new TaskCompletionSource<OutputDelivery>(
            TaskCreationOptions.RunContinuationsAsynchronously);
        var backend = new Backend { FirstOutputCompletion = completion };
        backend.SetSpiState(0);
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.Spi(0, 2, true);
        using var cancellation = new CancellationTokenSource();
        var request = new SpiOperationRequest(null, null, 1, 0, false, true, true, 0);

        Task<SpiOperationResult> operation = channel.ExchangeAsync(request, new byte[] { 1 }, 1,
            cancellation.Token);
        cancellation.Cancel();
        Assert.False(operation.IsCompleted);
        completion.SetResult(new OutputDelivery(true));
        Assert.NotNull((await operation).Exchange);
        Assert.Single(backend.Commands);
    }

    [Fact]
    public async Task QueuedCallsCaptureTheWriteBufferBeforeWaiting()
    {
        var backend = new Backend
        {
            FirstOutputCompletion = new TaskCompletionSource<OutputDelivery>(
                TaskCreationOptions.RunContinuationsAsynchronously)
        };
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        Task<I2cOperationResult> first = channel.ProbeWriteAsync(0x50, 100_000);
        byte[] write = [7];
        Task<I2cOperationResult> second = channel.TransferAsync(0x50, write, 0, 100_000);
        write[0] = 9;
        backend.FirstOutputCompletion.SetResult(new OutputDelivery(true));
        await first;
        await second;
        Assert.Equal(new byte[] { 7 }, backend.LastTransferWrite);
    }

    [Fact]
    public async Task SessionChangeInvalidatesChannelHandles()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        backend.ChangeSession();
        Assert.Throws<SessionChangedException>(() => session.ReadInformation());
        await Assert.ThrowsAsync<InvalidOperationException>(() => channel.ProbeWriteAsync(0x50, 100_000));
        Assert.Empty(backend.Commands);
    }

    [Fact]
    public async Task FailedInfoCheckIsExposedAndCanBeRetriedWithoutResending()
    {
        var backend = new Backend { IncorrectI2cClock = true };
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        I2cOperationResult result = await channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000);
        Assert.Equal(0, result.ClockPreparation!.Status);
        Assert.NotNull(result.InfoError);
        Assert.Null(result.Transfer);
        await Assert.ThrowsAsync<InvalidOperationException>(() => channel.ProbeWriteAsync(0x50, 100_000));
        backend.RestoreI2cClock();
        await channel.RetryInfoCheckAsync();
        Assert.Equal(new byte[] { 0x21 }, backend.Commands);
    }

    [Fact]
    public void OversizedWritesAreRejectedBeforeChannelTraffic()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var i2c = session.I2c(0);
        using var spi = session.Spi(0, 2, true);
        var request = new SpiOperationRequest(new SpiConfiguration(2, 0, 10, 5),
            1_000_000, 1, 0, false, true, true, 0);
        Assert.Throws<ArgumentOutOfRangeException>(() => { _ = i2c.TransferAsync(0x50, new byte[1013], 0, 100_000); });
        Assert.Throws<ArgumentOutOfRangeException>(() => { _ = i2c.ReadCountedAsync(0x50, new byte[1013], 100_000); });
        Assert.Throws<ArgumentOutOfRangeException>(() => { _ = spi.ExchangeAsync(request, new byte[1012], 0); });
        Assert.Empty(backend.Commands);
    }

    [Fact]
    public async Task ClosingTheSessionInterruptsAnActiveRequest()
    {
        var completion = new TaskCompletionSource<OutputDelivery>(
            TaskCreationOptions.RunContinuationsAsynchronously);
        var backend = new Backend { FirstOutputCompletion = completion };
        var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        Task<I2cOperationResult> operation = channel.ProbeWriteAsync(0x50, 100_000);
        session.Dispose();
        await Assert.ThrowsAsync<CompletionUnknownException>(
            () => operation.WaitAsync(TimeSpan.FromSeconds(2)));
        completion.SetResult(new OutputDelivery(true));
        Assert.Equal(1, backend.DisposeCount);
    }
}
