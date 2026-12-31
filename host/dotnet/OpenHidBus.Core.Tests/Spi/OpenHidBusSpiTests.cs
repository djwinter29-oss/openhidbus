// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using System.Device.Gpio;
using System.Device.Spi;
using System.Text.Json;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public sealed class OpenHidBusSpiTests
{
    private sealed class Backend : IHostBackend, ISystemResetBackend
    {
        private readonly Dictionary<byte, byte[]> _reports;
        private Action<ReadOnlyMemory<byte>>? _input;
        private Action<Exception>? _failure;
        internal readonly List<byte> Commands = [];
        internal readonly List<byte[]> Requests = [];
        internal byte ClockStatus;
        internal bool WrongClockInfo;
        internal byte ExchangeStatus;
        internal Exception? ExchangeFailure;
        internal bool KeepOperationalAfterStatus;
        internal int ResetWrites;
        internal TaskCompletionSource<OutputDelivery>? PendingOutput;
        public bool SupportsOutputInputInitiationOrdering => true;
        public bool SupportsFragmentedOutput => true;
        internal void ChangeSpiInfo(Action<byte[]> change) => change(_reports[0x40]);

        internal Backend()
        {
            string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
            using var document = JsonDocument.Parse(File.ReadAllText(path));
            byte[] Report(string name) =>
                Convert.FromHexString(document.RootElement.GetProperty(name).GetProperty("report").GetString()!);
            byte[] secondI2c = Report("i2c_info");
            secondI2c[0] = 0x22;
            byte[] spi = Report("spi_info");
            spi[1] = 3;
            spi[29] = 2;
            spi[30] = 0;
            spi[31] = 0;
            spi[32] = 0;
            spi[33] = 0;
            _reports = new Dictionary<byte, byte[]>
            {
                [1] = Report("identity"), [2] = new byte[64], [0x20] = Report("i2c_info"),
                [0x22] = secondI2c, [0x40] = spi
            };
            _reports[2][0] = 2;
        }

        public byte[] ReadFeatureReport(byte reportId) => _reports[reportId].ToArray();
        public void ValidateDeclaredReports(OpenHidBus.Protocol.DeviceIdentity identity) { }
        public void StartChannelInput(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure)
        {
            _input = input;
            _failure = failure;
        }
        public void WriteSystemReset(byte[] report)
        {
            ResetWrites++;
            _reports[2][1] = 1;
        }
        public bool WaitForDisconnect(TimeSpan timeout) => true;
        internal void RestartWithVerifiedHistory()
        {
            _reports[1][6] ^= 0x80;
            foreach (byte reportId in new byte[] { 0x20, 0x22, 0x40 })
            {
                _reports[reportId][1] = 3;
                _reports[reportId][4] ^= 0x80;
            }
            _reports[2][1] = 0;
        }
        internal void PrepareFreshSession()
        {
            foreach (byte reportId in new byte[] { 0x20, 0x22, 0x40 }) _reports[reportId][1] = 3;
            _reports[2][1] = 0;
        }
        internal void Disconnect() => _failure!(new IOException("disconnected"));

        public Task<OutputDelivery> SubmitChannelOutput(ReadOnlyMemory<byte> report)
        {
            ReadOnlySpan<byte> frame = report.Span;
            byte[] request = frame.Slice(4, frame[3]).ToArray();
            Commands.Add(request[2]);
            Requests.Add(request);
            byte[] response;
            if (request[2] == 0x41)
            {
                if (ClockStatus == 0)
                {
                    uint ceiling = BinaryPrimitives.ReadUInt32LittleEndian(request.AsSpan(10));
                    uint maximum = BinaryPrimitives.ReadUInt32LittleEndian(_reports[0x40].AsSpan(16));
                    uint rate = Math.Min(ceiling, maximum);
                    _reports[0x40][1] = 0;
                    BinaryPrimitives.WriteUInt32LittleEndian(_reports[0x40].AsSpan(8),
                        WrongClockInfo ? rate - 1 : rate);
                    response = request;
                    BinaryPrimitives.WriteUInt32LittleEndian(response.AsSpan(10), rate);
                }
                else
                {
                    response = request[..10];
                    response[3] = ClockStatus;
                }
            }
            else if (request[2] == 0x43)
            {
                _reports[0x40][29] = request[10];
                _reports[0x40][30] = request[11];
                _reports[0x40][32] = request[12];
                _reports[0x40][33] = request[13];
                _reports[0x40][31] = request[14];
                response = request;
            }
            else
            {
                if (ExchangeFailure is Exception failure)
                {
                    _failure!(failure);
                    return Task.FromResult(new OutputDelivery(true));
                }
                int readLength = BinaryPrimitives.ReadUInt16LittleEndian(request.AsSpan(6));
                response = new byte[10 + (ExchangeStatus == 0 ? readLength : 0)];
                request.AsSpan(0, 10).CopyTo(response);
                response[3] = ExchangeStatus;
                if (ExchangeStatus == 0)
                {
                    for (int i = 0; i < readLength; i++) response[10 + i] = (byte)(0xd0 + i);
                }
                else
                {
                    BinaryPrimitives.WriteUInt16LittleEndian(response.AsSpan(4), 0);
                    BinaryPrimitives.WriteUInt16LittleEndian(response.AsSpan(6), 0);
                    if (!KeepOperationalAfterStatus) _reports[0x40][1] = 1;
                }
            }

            _input!(Assert.Single(Frames.Fragment(frame[0], response, 100)));
            return PendingOutput?.Task ?? Task.FromResult(new OutputDelivery(true));
        }

        public void Dispose() { }
    }

    private static SpiConnectionSettings Settings(int clockHz = 500_000) =>
        new(0, 1)
        {
            ChipSelectLineActiveState = PinValue.High,
            ClockFrequency = clockHz,
            DataBitLength = 8,
            DataFlow = DataFlow.MsbFirst,
            Mode = SpiMode.Mode0
        };

    private static (HostSession Session, OpenHidBusSpiDevice Device) Open(Backend backend,
        SpiConnectionSettings? settings = null, OpenHidBusSpiSafety? safety = null)
    {
        HostSession session = OpenVerifiedSession(backend);
        OpenHidBusSpiDevice device = OpenHidBusSpi.Open(session, settings ?? Settings(),
            safety ?? new OpenHidBusSpiSafety(2, noExternalSelects: true));
        return (session, device);
    }

    private static HostSession OpenVerifiedSession(Backend backend)
    {
        using var priorSession = HostSession.Open(new Backend());
        SystemResetOutcome reset = priorSession.RequestSystemReset(new SystemResetAuthorization(true, true));
        backend.RestartWithVerifiedHistory();
        var session = HostSession.Open(backend);
        session.EnableBusIoAfterSystemReset(reset);
        return session;
    }

    [Fact]
    public void ReadWriteAndFullDuplexEachUseOneAutomaticSelectExchange()
    {
        var backend = new Backend();
        SpiConnectionSettings original = Settings();
        var (session, device) = Open(backend, original);
        using (session)
        using (device)
        {
            original.Mode = SpiMode.Mode2;
            original.DataBitLength = 16;
            original.ClockFrequency = 60_000;

            device.Write([0x12, 0x34]);
            byte[] read = new byte[2];
            device.Read(read);
            byte[] received = new byte[2];
            device.TransferFullDuplex([0x56, 0x78], received);

            Assert.Equal(new byte[] { 0xd0, 0xd1 }, read);
            Assert.Equal(new byte[] { 0xd0, 0xd1 }, received);
            Assert.Equal(new byte[] { 0x41, 0x40, 0x40, 0x40 }, backend.Commands);
            Assert.DoesNotContain((byte)0x43, backend.Commands);
            Assert.Equal(500_000u, GetActualClock(device));

            byte[] write = backend.Requests[1];
            byte[] readRequest = backend.Requests[2];
            byte[] fullDuplex = backend.Requests[3];
            Assert.Equal(2, BinaryPrimitives.ReadUInt16LittleEndian(write.AsSpan(4)));
            Assert.Equal(0, BinaryPrimitives.ReadUInt16LittleEndian(write.AsSpan(6)));
            Assert.Equal(new byte[] { 0x12, 0x34 }, write[11..]);
            Assert.Equal(0, BinaryPrimitives.ReadUInt16LittleEndian(readRequest.AsSpan(4)));
            Assert.Equal(2, BinaryPrimitives.ReadUInt16LittleEndian(readRequest.AsSpan(6)));
            Assert.Equal(0, readRequest[10]); // Read fill is zero.
            Assert.Equal(2, BinaryPrimitives.ReadUInt16LittleEndian(fullDuplex.AsSpan(4)));
            Assert.Equal(2, BinaryPrimitives.ReadUInt16LittleEndian(fullDuplex.AsSpan(6)));
            Assert.Equal(0, BinaryPrimitives.ReadUInt16LittleEndian(fullDuplex.AsSpan(8)) & 0x1000);

            SpiConnectionSettings copy = device.ConnectionSettings;
            Assert.Equal(SpiMode.Mode0, copy.Mode);
            Assert.Equal(8, copy.DataBitLength);
            Assert.Equal(500_000, copy.ClockFrequency);
            copy.Mode = SpiMode.Mode3;
            Assert.Equal(SpiMode.Mode0, device.ConnectionSettings.Mode);
        }
    }

    [Fact]
    public void RejectsUnsafeCurrentSettingsBeforeConfigurationClockOrExchange()
    {
        foreach (Action<byte[]> makeUnsafe in new Action<byte[]>[]
        {
            info => info[30] = 1, // Automatic chip select disabled.
            info => info[30] = 2, // Three-wire mode enabled.
            info => info[32] = 1, // Post-transfer delay.
            info => info[31] = 1  // Word delay.
        })
        {
            var backend = new Backend();
            backend.ChangeSpiInfo(makeUnsafe);
            var (session, device) = Open(backend);
            using (session)
            using (device)
            {
                Assert.Throws<NotSupportedException>(() => device.Write([0x01]));
                Assert.Empty(backend.Commands);
            }

        }
    }

    [Fact]
    public async Task RevalidatesSettingsUnderTheSharedChannelGateForEveryOperation()
    {
        var backend = new Backend();
        var (session, device) = Open(backend);
        using (session)
        using (device)
        using (SpiChannel native = session.Spi(0, 2, noExternalSelects: true))
        {
            var configured = await native.SetConfigurationAsync(new SpiConfiguration(2, 0, 0, 1));
            Assert.Equal(0, configured.Result.Status);
            Assert.Throws<NotSupportedException>(() => device.Write([0x01]));
            Assert.Equal(new byte[] { 0x43 }, backend.Commands);
        }
    }

    [Fact]
    public void AllowsRepeatedSuccessfulOperationsWithSelectedUnverifiedHistory()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        var safety = new OpenHidBusSpiSafety(2, noExternalSelects: true);
        using var device = OpenHidBusSpi.Open(session, Settings(), safety);

        device.Write([0x01]);
        device.Write([0x02]);
        device.Write([0x03]);
        Assert.Null(device.ActualClockFrequencyHz);
        Assert.Equal(new byte[] { 0x41, 0x40, 0x40, 0x40 }, backend.Commands);
        Assert.Equal(0, backend.ResetWrites);
        Assert.False(safety.IsQuarantined);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void CompletionUnknownOrTimeoutAfterExchangeHandoffQuarantinesSharedSafety(bool timeout)
    {
        var safety = new OpenHidBusSpiSafety(2, noExternalSelects: true);
        var failedBackend = new Backend
        {
            ExchangeFailure = timeout
                ? new TimeoutException("fake exchange timeout after handoff")
                : new IOException("fake transport failure after handoff")
        };
        var otherBackend = new Backend();
        var (failedSession, failedDevice) = Open(failedBackend, safety: safety);
        var (otherSession, otherDevice) = Open(otherBackend, safety: safety);
        using (failedSession)
        using (failedDevice)
        using (otherSession)
        using (otherDevice)
        {
            ChannelPreparationException failure =
                Assert.Throws<ChannelPreparationException>(() => failedDevice.Write([0x01]));
            Exception cause = Assert.IsType<CompletionUnknownException>(failure.InnerException);
            Assert.Contains("completion is unknown", cause.Message,
                StringComparison.OrdinalIgnoreCase);
            if (timeout)
                Assert.Contains("TimeoutException", failure.ToString(), StringComparison.Ordinal);
            Assert.True(safety.IsQuarantined);
            Assert.Equal(new byte[] { 0x41, 0x40 }, failedBackend.Commands);

            Assert.Throws<InvalidOperationException>(() => otherDevice.Write([0x02]));
            Assert.Empty(otherBackend.Commands);
        }
    }

    [Fact]
    public void CallerDirectedVerifiedSystemResetIsTheRecoveryBoundaryForUncertainSpi()
    {
        var backend = new Backend { ExchangeStatus = 0x13, KeepOperationalAfterStatus = true };
        var safety = new OpenHidBusSpiSafety(2, noExternalSelects: true);
        var (session, device) = Open(backend, safety: safety);
        var staleBackend = new Backend();
        var (staleSession, staleDevice) = Open(staleBackend, safety: safety);
        using var retainedStaleSession = staleSession;
        using var retainedStaleDevice = staleDevice;
        var unregisteredBackend = new Backend();
        using var unregisteredSession = OpenVerifiedSession(unregisteredBackend);
        using SpiChannel unregisteredNative = unregisteredSession.Spi(0, 2, noExternalSelects: true);
        SystemResetOutcome outcome;
        using (session)
        using (device)
        {
            Assert.Throws<OpenHidBusSpiException>(() => device.Write([0x01]));
            Assert.Equal(0, backend.ResetWrites);
            outcome = session.RequestSystemReset(new SystemResetAuthorization(true, true));
            Assert.True(outcome.Accepted);
            Assert.True(outcome.DisconnectObserved);
        }

        var returningBackend = new Backend();
        returningBackend.PrepareFreshSession();
        using var returningSession = HostSession.Open(returningBackend);
        returningSession.EnableBusIoAfterSystemReset(outcome);
        Assert.True(safety.IsQuarantined);
        Assert.Throws<InvalidOperationException>(() => safety.ConfirmSafeRecovery(outcome, returningSession,
            new OpenHidBusSpiRecoveryAssurance(false, true, true)));
        Assert.True(safety.IsQuarantined);
        Assert.Throws<InvalidOperationException>(() => safety.ConfirmSafeRecovery(outcome, returningSession,
            new OpenHidBusSpiRecoveryAssurance(true, false, true)));
        Assert.True(safety.IsQuarantined);
        Assert.Throws<InvalidOperationException>(() => safety.ConfirmSafeRecovery(outcome, returningSession,
            new OpenHidBusSpiRecoveryAssurance(true, true, false)));
        Assert.True(safety.IsQuarantined);
        var otherResetBackend = new Backend();
        otherResetBackend.RestartWithVerifiedHistory();
        using var otherResetSession = HostSession.Open(otherResetBackend);
        var otherOutcome = otherResetSession.RequestSystemReset(new SystemResetAuthorization(true, true));
        Assert.Equal(outcome.PriorIdentity, otherOutcome.PriorIdentity);
        Assert.Throws<InvalidOperationException>(() => safety.ConfirmSafeRecovery(otherOutcome, returningSession,
            new OpenHidBusSpiRecoveryAssurance(true, true, true)));
        Assert.True(safety.IsQuarantined);
        safety.ConfirmSafeRecovery(outcome, returningSession,
            new OpenHidBusSpiRecoveryAssurance(true, true, true));
        Assert.False(safety.IsQuarantined);
        Assert.Throws<InvalidOperationException>(() => retainedStaleDevice.Write([0x03]));
        Assert.Throws<InvalidOperationException>(() =>
            OpenHidBusSpi.Open(retainedStaleSession, Settings(), safety));
        Assert.Throws<InvalidOperationException>(() =>
            OpenHidBusSpi.Open(unregisteredSession, Settings(), safety));
        var matchingBackend = new Backend();
        matchingBackend.PrepareFreshSession();
        using var matchingSession = HostSession.Open(matchingBackend);
        matchingSession.EnableUnverifiedBusIo();
        Assert.Equal(returningSession.Identity, matchingSession.Identity);
        Assert.Throws<InvalidOperationException>(() =>
            OpenHidBusSpi.Open(matchingSession, Settings(), safety));
        Assert.Empty(staleBackend.Commands);
        Assert.Empty(unregisteredBackend.Commands);
        Assert.Empty(matchingBackend.Commands);
        using var returningDevice = OpenHidBusSpi.Open(returningSession, Settings(), safety);
        returningDevice.Write([0x02]);
        Assert.Contains((byte)0x40, returningBackend.Commands);
    }

    [Fact]
    public async Task RecoveryCannotClearQuarantineIfReturningSessionClosesWhileWaiting()
    {
        var safety = new OpenHidBusSpiSafety(2, noExternalSelects: true);
        using var prior = HostSession.Open(new Backend());
        using var lease = safety.EnterOperation(prior);
        safety.MarkUncertain(prior.Identity);
        SystemResetOutcome outcome = prior.RequestSystemReset(new SystemResetAuthorization(true, true));
        var returningBackend = new Backend();
        returningBackend.RestartWithVerifiedHistory();
        using var returning = HostSession.Open(returningBackend);
        returning.EnableBusIoAfterSystemReset(outcome);
        using var started = new ManualResetEventSlim();
        var finished = new TaskCompletionSource<Exception?>(TaskCreationOptions.RunContinuationsAsynchronously);
        var thread = new Thread(() =>
        {
            started.Set();
            try
            {
                safety.ConfirmSafeRecovery(outcome, returning,
                    new OpenHidBusSpiRecoveryAssurance(true, true, true));
                finished.TrySetResult(null);
            }
            catch (Exception error) { finished.TrySetResult(error); }
        }) { IsBackground = true };
        try
        {
            thread.Start();
            Assert.True(started.Wait(TimeSpan.FromSeconds(2)));
            Assert.True(SpinWait.SpinUntil(() => (thread.ThreadState & ThreadState.WaitSleepJoin) != 0,
                TimeSpan.FromSeconds(2)));
            returning.Dispose();
        }
        finally { lease.Dispose(); }
        Assert.IsType<InvalidOperationException>(await finished.Task.WaitAsync(TimeSpan.FromSeconds(2)));
        Assert.True(safety.IsQuarantined);
    }

    [Fact]
    public void RecoveryRejectsFailedReturningStream()
    {
        var safety = new OpenHidBusSpiSafety(2, noExternalSelects: true);
        using var prior = HostSession.Open(new Backend());
        safety.MarkUncertain(prior.Identity);
        SystemResetOutcome outcome = prior.RequestSystemReset(new SystemResetAuthorization(true, true));
        var backend = new Backend();
        backend.RestartWithVerifiedHistory();
        using var returning = HostSession.Open(backend);
        returning.EnableBusIoAfterSystemReset(outcome);
        backend.Disconnect();

        Assert.Throws<InvalidOperationException>(() => safety.ConfirmSafeRecovery(outcome, returning,
            new OpenHidBusSpiRecoveryAssurance(true, true, true)));
        Assert.True(safety.IsQuarantined);
    }

    [Fact]
    public async Task RecoveryRejectsReturningSessionWithChannelWorkInProgress()
    {
        var safety = new OpenHidBusSpiSafety(2, noExternalSelects: true);
        using var prior = HostSession.Open(new Backend());
        safety.MarkUncertain(prior.Identity);
        SystemResetOutcome outcome = prior.RequestSystemReset(new SystemResetAuthorization(true, true));
        var backend = new Backend { PendingOutput = new(TaskCreationOptions.RunContinuationsAsynchronously) };
        backend.RestartWithVerifiedHistory();
        using var returning = HostSession.Open(backend);
        returning.EnableBusIoAfterSystemReset(outcome);
        using var channel = returning.Spi(0, 2, noExternalSelects: true);
        Task<ChannelControlResult> pending = channel.SetClockAsync(500_000);
        try
        {
            Assert.Single(backend.Commands);
            Assert.Throws<InvalidOperationException>(() => safety.ConfirmSafeRecovery(outcome, returning,
                new OpenHidBusSpiRecoveryAssurance(true, true, true)));
            Assert.True(safety.IsQuarantined);
        }
        finally { backend.PendingOutput.SetResult(new OutputDelivery(true)); }
        Assert.Equal(0, (await pending).Result.Status);
    }

    [Fact]
    public void SharedSafetyQuarantineBlocksAlreadyOpenAdaptersOnOtherChannelCores()
    {
        var safety = new OpenHidBusSpiSafety(2, noExternalSelects: true);
        var uncertainBackend = new Backend { ExchangeStatus = 0x13, KeepOperationalAfterStatus = true };
        var otherBackend = new Backend();
        var (uncertainSession, uncertainDevice) = Open(uncertainBackend, safety: safety);
        var (otherSession, otherDevice) = Open(otherBackend, safety: safety);
        using (uncertainSession)
        using (uncertainDevice)
        using (otherSession)
        using (otherDevice)
        {
            Assert.Throws<OpenHidBusSpiException>(() => uncertainDevice.Write([0x01]));
            Assert.True(safety.IsQuarantined);

            Assert.Throws<InvalidOperationException>(() => otherDevice.Write([0x02]));
            Assert.Empty(otherBackend.Commands);
        }
    }

    [Fact]
    public void RequiresExplicitBoardSafetyAndMatchingTrustedPolarity()
    {
        var backend = new Backend();
        var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        Assert.Throws<NotSupportedException>(() => new OpenHidBusSpiSafety(2, noExternalSelects: false));
        var safety = new OpenHidBusSpiSafety(2, noExternalSelects: true);
        var wrongPolarity = Settings();
        wrongPolarity.ChipSelectLineActiveState = PinValue.Low;
        Assert.Throws<ArgumentException>(() =>
            OpenHidBusSpi.Open(session, wrongPolarity, safety));
        Assert.Empty(backend.Commands);
        session.Dispose();
    }

    [Fact]
    public void RejectsUnsupportedModeAndInvalidTransferShapeBeforeClockPreparation()
    {
        var backend = new Backend();
        var mode3 = Settings();
        mode3.Mode = SpiMode.Mode3;
        var (session, device) = Open(backend, mode3);
        using (session)
        using (device)
        {
            Assert.Throws<NotSupportedException>(() => device.Write([0x01]));
            Assert.Empty(backend.Commands);
        }

        var secondBackend = new Backend();
        var (secondSession, secondDevice) = Open(secondBackend);
        using (secondSession)
        using (secondDevice)
        {
            Assert.Throws<ArgumentException>(() => secondDevice.Read(Span<byte>.Empty));
            Assert.Throws<ArgumentException>(() => secondDevice.Write(ReadOnlySpan<byte>.Empty));
            Assert.Throws<ArgumentException>(() =>
                secondDevice.TransferFullDuplex([0x01], new byte[2]));
            Assert.Empty(secondBackend.Commands);
        }
    }

    [Fact]
    public void PreservesClockPreparationResultAndInfoErrorWithoutExchanging()
    {
        var backend = new Backend { ClockStatus = 8 };
        var (session, device) = Open(backend);
        using (session)
        using (device)
        {
            var error = Assert.Throws<OpenHidBusSpiException>(() => device.Write([0x01]));
            Assert.Equal((byte)8, error.Result.Clock!.Status);
            Assert.Null(error.Result.Exchange);
            Assert.DoesNotContain((byte)0x40, backend.Commands);
        }

        var brokenInfo = new Backend { WrongClockInfo = true };
        var (secondSession, secondDevice) = Open(brokenInfo);
        using (secondSession)
        using (secondDevice)
        {
            var error = Assert.Throws<OpenHidBusSpiException>(() => secondDevice.Write([0x01]));
            Assert.Equal((byte)0, error.Result.Clock!.Status);
            Assert.IsType<IOException>(error.Result.InfoError);
            Assert.Null(error.Result.Exchange);
            Assert.Null(GetActualClock(secondDevice));
            Assert.Equal(new byte[] { 0x41 }, brokenInfo.Commands);
        }
    }

    [Theory]
    [InlineData(0x13)]
    [InlineData(0x15)]
    public async Task UncertainPeerOutcomeIsPreservedAndBlocksFurtherChannelOperations(byte status)
    {
        var backend = new Backend { ExchangeStatus = status, KeepOperationalAfterStatus = true };
        var (session, device) = Open(backend);
        using (session)
        using (device)
        {
            using SpiChannel native = session.Spi(0, 2, noExternalSelects: true);
            var error = Assert.Throws<OpenHidBusSpiException>(() => device.Write([0x01]));
            Assert.Equal(status, error.Result.Exchange!.Status);
            if (status == 0x15)
                Assert.IsType<IOException>(error.Result.InfoError);
            else
                Assert.Null(error.Result.InfoError);
            Assert.Equal(new byte[] { 0x41, 0x40 }, backend.Commands);
            Assert.Throws<InvalidOperationException>(() => device.Write([0x02]));
            await Assert.ThrowsAsync<InvalidOperationException>(() => native.SetClockAsync(500_000));
            await Assert.ThrowsAsync<InvalidOperationException>(() =>
                native.SetConfigurationAsync(new SpiConfiguration(2, 0, 0, 0)));
            Assert.Equal(new byte[] { 0x41, 0x40 }, backend.Commands);
        }
    }

    [Fact]
    public void RejectsUnsupportedWordLengthAtOpenWithoutOutput()
    {
        var backend = new Backend();
        var settings = Settings();
        settings.DataBitLength = 16;
        var (session, _) = OpenSession(backend);
        using (session)
        {
            Assert.Throws<NotSupportedException>(() =>
                OpenHidBusSpi.Open(session, settings, new OpenHidBusSpiSafety(2, true)));
            Assert.Empty(backend.Commands);
        }
    }

    private static (HostSession Session, SpiChannel Channel) OpenSession(Backend backend)
    {
        var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        return (session, session.Spi(0, 2, noExternalSelects: true));
    }

    private static uint? GetActualClock(OpenHidBusSpiDevice device) => device.ActualClockFrequencyHz;
}
