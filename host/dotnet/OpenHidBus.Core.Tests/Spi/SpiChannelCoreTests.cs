// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using System.Text.Json;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public class SpiChannelCoreTests
{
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
        internal readonly List<byte> Commands = [];
        internal bool WrongConfig;
        internal byte ExchangeStatus;
        internal byte ResetStatus;
        internal bool WrongReset;
        private bool _clockSet;
        internal Task<OutputDelivery>? ExchangeCompletion;
        public bool SupportsFragmentedOutput { get; set; } = true;

        public void Start(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure) => _input = input;
        public void Dispose() { }

        public Task<OutputDelivery> SubmitOutput(ReadOnlyMemory<byte> report)
        {
            ReadOnlySpan<byte> frame = report.Span;
            byte[] request = frame.Slice(4, frame[3]).ToArray();
            Commands.Add(request[2]);
            byte[] response;
            if (request[2] == 0x43)
            {
                byte[] info = reader.Reports[0x40];
                info[29] = request[10];
                info[30] = request[11];
                request.AsSpan(12, 2).CopyTo(info.AsSpan(32));
                info[31] = WrongConfig ? (byte)(request[14] + 1) : request[14];
                response = request;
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
                response = request;
                BinaryPrimitives.WriteUInt32LittleEndian(response.AsSpan(10), rate);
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
        Assert.Throws<NotSupportedException>(() => session.Spi(information, 0, true, TimeSpan.Zero, 2, false));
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
