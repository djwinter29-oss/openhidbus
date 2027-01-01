// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using System.Text.Json;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public class I2cChannelCoreTests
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
        }

        public byte[] ReadFeatureReport(byte reportId) => Reports[reportId].ToArray();
        public void ValidateDeclaredReports(OpenHidBus.Protocol.DeviceIdentity identity) { }
        public void Dispose() { }
    }

    private sealed class Backend(FeatureReader reader) : IChannelStreamBackend
    {
        private Action<ReadOnlyMemory<byte>>? _input;
        internal readonly List<byte> Commands = [];
        internal readonly List<byte[]> Requests = [];
        internal byte ClockStatus;
        internal byte TransferStatus;
        internal byte ResetStatus;
        private bool _clockSet;
        internal bool WrongClock;
        internal Task<OutputDelivery>? TransferCompletion;
        public bool SupportsOutputInputInitiationOrdering => true;
        public bool SupportsFragmentedOutput { get; set; } = true;

        public void Start(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure) => _input = input;
        public void Dispose() { }

        public Task<OutputDelivery> SubmitOutput(ReadOnlyMemory<byte> report)
        {
            ReadOnlySpan<byte> frame = report.Span;
            byte[] request = frame.Slice(4, frame[3]).ToArray();
            Commands.Add(request[2]);
            Requests.Add(request.ToArray());
            byte[] response;
            if (request[2] == 0x21)
            {
                if (ClockStatus == 0)
                {
                    reader.Reports[0x20][1] = 0;
                    _clockSet = true;
                    uint rate = BinaryPrimitives.ReadUInt32LittleEndian(request.AsSpan(10));
                    BinaryPrimitives.WriteUInt32LittleEndian(reader.Reports[0x20].AsSpan(8),
                        WrongClock ? rate * 2 : rate);
                    response = request;
                }
                else
                {
                    response = request[..10];
                    response[3] = ClockStatus;
                }
            }
            else if (request[2] == 0x22)
            {
                response = request;
                response[3] = ResetStatus;
                if (ResetStatus == 0) reader.Reports[0x20][1] = _clockSet ? (byte)0 : (byte)3;
            }
            else
            {
                int read = BinaryPrimitives.ReadUInt16LittleEndian(request.AsSpan(6));
                bool counted = read == ushort.MaxValue;
                if (counted) read = 3;
                if (TransferStatus != 0) read = 0;
                response = new byte[10 + read];
                request.AsSpan(0, 10).CopyTo(response);
                response[3] = TransferStatus;
                BinaryPrimitives.WriteUInt16LittleEndian(response.AsSpan(6), (ushort)read);
                if (TransferStatus != 0 || BinaryPrimitives.ReadUInt16LittleEndian(response.AsSpan(4)) == ushort.MaxValue)
                    BinaryPrimitives.WriteUInt16LittleEndian(response.AsSpan(4), 0);
                for (int index = 0; index < read; index++) response[10 + index] = (byte)(index + 1);
                if (counted && read != 0) response[10] = 2;
                if (TransferStatus != 0) reader.Reports[0x20][1] = 1;
            }
            _input!(Assert.Single(Frames.Fragment(frame[0], response, 100)));
            return request[2] == 0x20 && TransferCompletion is not null
                ? TransferCompletion : Task.FromResult(new OutputDelivery(true));
        }
    }

    private static (Backend Backend, TrackedChannelSession Session, I2cChannelCore Channel)
        Open(FeatureReader reader, HostSession information, bool trusted = true)
    {
        var backend = new Backend(reader);
        var session = new TrackedChannelSession(backend, [(0x21, 100)],
            new Dictionary<byte, ushort> { [0x21] = 0 });
        return (backend, session, session.I2c(information, 0, trusted, TimeSpan.Zero));
    }

    [Fact]
    public async Task SharedChannelBindsClockPreparationToEachTransfer()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, session, channel) = Open(reader, information);
        Assert.Same(channel, session.I2c(information, 0, true, TimeSpan.Zero));
        var first = await channel.TransferAsync(0x50, new byte[] { 4 }, 2, 100_000);
        Assert.Equal(new byte[] { 1, 2 }, first.Transfer!.ReadData);
        Assert.Null(first.InfoError);
        await channel.TransferAsync(0x50, new byte[] { 5 }, 0, 100_000);
        await channel.TransferAsync(0x50, new byte[] { 6 }, 0, 200_000);
        Assert.Equal(new byte[] { 0x21, 0x20, 0x20, 0x21, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task OmittedRateFollowsCurrentClockAfterExplicitChange()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        uint initial = BinaryPrimitives.ReadUInt32LittleEndian(reader.Reports[0x20].AsSpan(8));
        await channel.TransferAsync(0x50, new byte[] { 1 }, 0);
        Assert.Equal(initial, BinaryPrimitives.ReadUInt32LittleEndian(backend.Requests[0].AsSpan(10)));
        await channel.SetClockAsync(200_000);
        await channel.TransferAsync(0x50, new byte[] { 2 }, 0);
        Assert.Equal(200_000u, BinaryPrimitives.ReadUInt32LittleEndian(reader.Reports[0x20].AsSpan(8)));
        Assert.Equal(new byte[] { 0x21, 0x20, 0x21, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task UnverifiedHistoryUsesValidatedReadyClockWithoutPreparingAgain()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information, trusted: false);
        var first = await channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000);
        var second = await channel.TransferAsync(0x50, new byte[] { 2 }, 0, 100_000);
        Assert.NotNull(first.ClockPreparation);
        Assert.Null(second.ClockPreparation);
        Assert.Equal(new byte[] { 0x21, 0x20, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task ExplicitClockDoesNotReserveTheRateAgainstALaterTransfer()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        var clock = await channel.SetClockAsync(100_000);
        Assert.Equal(0, clock.Result.Status);
        await channel.TransferAsync(0x50, new byte[] { 1 }, 0, 200_000);
        Assert.Equal(new byte[] { 0x21, 0x21, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task InvalidTransferDoesNotChangeTheClock()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() =>
            channel.TransferAsync(0x50, new byte[33], 0, 100_000));
        await Assert.ThrowsAsync<ArgumentException>(() =>
            channel.TransferAsync(0x50, ReadOnlyMemory<byte>.Empty, 0, 100_000));
        Assert.Empty(backend.Commands);
    }

    [Fact]
    public async Task FailedClockOrInfoCheckDoesNotSubmitTransfer()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        backend.ClockStatus = 8;
        var rejected = await channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000);
        Assert.Equal(8, rejected.ClockPreparation!.Status);
        Assert.Null(rejected.Transfer);
        Assert.Null(rejected.InfoError);
        backend.ClockStatus = 0;
        backend.WrongClock = true;
        var mismatch = await channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000);
        Assert.Equal(0, mismatch.ClockPreparation!.Status);
        Assert.IsType<IOException>(mismatch.InfoError);
        Assert.Null(mismatch.Transfer);
        Assert.Equal(new byte[] { 0x21, 0x21 }, backend.Commands);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000));
        BinaryPrimitives.WriteUInt32LittleEndian(reader.Reports[0x20].AsSpan(8), 100_000);
        await channel.RetryInfoCheckAsync();
        await channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000);
        Assert.Equal(new byte[] { 0x21, 0x21, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task ExplicitWriteProbeDoesNotGetRewrittenAsADataTransfer()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        var result = await channel.ProbeWriteAsync(0x50, 100_000);
        Assert.Equal(0, result.Transfer!.Status);
        Assert.Empty(result.Transfer.ReadData);
        Assert.Equal(new byte[] { 0x21, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task CountedReadAndReadProbeRetainTheirDistinctWireForms()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        var counted = await channel.ReadCountedAsync(0x50, new byte[] { 4 }, 100_000);
        Assert.Equal(new byte[] { 2, 2, 3 }, counted.Transfer!.ReadData);
        var probe = await channel.ProbeReadAsync(0x50, 100_000);
        Assert.Empty(probe.Transfer!.ReadData);
        Assert.Equal(ushort.MaxValue, BinaryPrimitives.ReadUInt16LittleEndian(backend.Requests[1].AsSpan(6)));
        Assert.Equal(ushort.MaxValue, BinaryPrimitives.ReadUInt16LittleEndian(backend.Requests[2].AsSpan(4)));
    }

    [Fact]
    public async Task ConcurrentOperationsCannotChangeClockDuringAnotherTransfer()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        var completion = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
        backend.TransferCompletion = completion.Task;
        var first = channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000);
        var second = channel.TransferAsync(0x50, new byte[] { 2 }, 0, 200_000);
        Assert.Equal(new byte[] { 0x21, 0x20 }, backend.Commands);
        backend.TransferCompletion = null;
        completion.SetResult(new OutputDelivery(true));
        await Task.WhenAll(first, second);
        Assert.Equal(new byte[] { 0x21, 0x20, 0x21, 0x20 }, backend.Commands);
    }

    [Theory]
    [InlineData(0x14)]
    [InlineData(0x15)]
    public async Task ExecutionErrorCanConfirmInhibitedInfoWithoutClaimingReadiness(byte status)
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        backend.TransferStatus = status;
        var result = await channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000);
        Assert.Equal(status, result.Transfer!.Status);
        Assert.Null(result.InfoError);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            channel.TransferAsync(0x50, new byte[] { 2 }, 0, 100_000));
        Assert.Equal(new byte[] { 0x21, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task ExplicitResetPreservesBusyStatusAndRequiresVerifiedRecovery()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        backend.TransferStatus = 0x15;
        _ = await channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000);
        backend.ResetStatus = 8;
        var busy = await channel.ResetAsync();
        Assert.Equal(8, busy.Result.Status);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            channel.TransferAsync(0x50, new byte[] { 2 }, 0, 100_000));
        backend.ResetStatus = 0;
        var reset = await channel.ResetAsync();
        Assert.Equal(0, reset.Result.Status);
        Assert.Null(reset.InfoError);
        backend.TransferStatus = 0;
        await channel.TransferAsync(0x50, new byte[] { 3 }, 0, 100_000);
        Assert.Equal(new byte[] { 0x21, 0x20, 0x22, 0x22, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task SessionChangeDetectedByAnInformationReaderStopsOutstandingBusWork()
    {
        var reader = new FeatureReader();
        using var information = HostSession.Open(reader);
        var (backend, _, channel) = Open(reader, information);
        var completion = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
        backend.TransferCompletion = completion.Task;
        var transfer = channel.TransferAsync(0x50, new byte[] { 1 }, 0, 100_000);
        reader.Reports[0x20][4] = 43;
        Assert.Throws<SessionChangedException>(() => information.ReadI2cInfo(0));
        var error = await Assert.ThrowsAsync<ChannelPreparationException>(() => transfer);
        Assert.Equal(100_000u, error.Clock!.ClockHz);
        Assert.IsType<CompletionUnknownException>(error.InnerException);
        Assert.Equal(new byte[] { 0x21, 0x20 }, backend.Commands);
    }
}
