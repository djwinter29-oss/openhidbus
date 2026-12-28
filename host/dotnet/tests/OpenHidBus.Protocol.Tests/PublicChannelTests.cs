// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using System.Text.Json;
using OpenHidBus.Host;
using OpenHidBus.Protocol.V1;

namespace OpenHidBus.Protocol.Tests;

public class PublicChannelTests
{
    private sealed class Backend : IHostBackend
    {
        private readonly Dictionary<byte, byte[]> _reports;
        private Action<ReadOnlyMemory<byte>>? _input;
        internal readonly List<byte> Commands = [];
        internal bool InvalidUsb;
        internal bool FailStart;
        internal int DisposeCount;
        internal int StartCount;
        internal TaskCompletionSource<OutputDelivery>? FirstOutputCompletion;
        internal byte[]? LastTransferWrite;
        internal bool IncorrectI2cClock;
        private byte[]? _requestedI2cClock;
        public TimeSpan MaximumEndpointPollInterval => TimeSpan.FromMilliseconds(1);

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

        public byte[] ReadFeatureReport(byte reportId) => _reports[reportId].ToArray();
        internal void ChangeSession() => _reports[1][6] ^= 0x80;
        internal void RestoreI2cClock() => _requestedI2cClock!.CopyTo(_reports[0x20], 8);
        public void ValidateDeclaredReports(OpenHidBus.Protocol.V1.DeviceIdentity identity) { }
        public void ValidateUsbInterface()
        {
            if (InvalidUsb) throw new IOException("invalid USB interface");
        }

        public void StartChannelInput(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure)
        {
            StartCount++;
            if (FailStart) throw new IOException("input start failed");
            _input = input;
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

        public void Dispose() => DisposeCount++;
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
        Assert.Equal(new byte[] { 0x21, 0x20, 0x21, 0x20 }, backend.Commands);
    }

    [Fact]
    public async Task SpiRequiresBoardPolarityAndExplicitNoExternalSelects()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        Assert.Throws<NotSupportedException>(() => session.Spi(0, 2, false));
        using var channel = session.Spi(0, 2, true);
        var request = new SpiOperationRequest(new SpiConfiguration(2, 0, 10, 5),
            1_000_000, 1, 0, false, true, true, 0);
        var result = await channel.ExchangeAsync(request, new byte[] { 1 }, 2);
        Assert.Equal(new byte[] { 1, 2 }, result.Exchange!.ReadData);
        Assert.Equal(new byte[] { 0x41, 0x40 }, backend.Commands);
    }

    [Fact]
    public void InvalidUsbStopsChannelStartupWithoutClosingReadOnlySession()
    {
        var backend = new Backend { InvalidUsb = true };
        using var session = HostSession.Open(backend);
        Assert.Throws<IOException>(() => session.EnableUnverifiedBusIo());
        Assert.Equal(0, backend.StartCount);
        Assert.Equal(0, session.ReadI2cInfo(0).Channel);
        Assert.Empty(backend.Commands);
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
