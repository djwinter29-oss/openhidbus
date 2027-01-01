// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using System.Device.I2c;
using System.Text.Json;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public sealed class OpenHidBusI2cTests
{
    private sealed class Backend : IHostBackend
    {
        private readonly Dictionary<byte, byte[]> _reports;
        private Action<ReadOnlyMemory<byte>>? _input;
        internal readonly List<byte[]> Requests = [];
        internal byte TransferStatus;
        internal byte[] PartialReadData = [];
        public bool SupportsOutputInputInitiationOrdering => true;
        public bool SupportsFragmentedOutput => true;

        internal Backend()
        {
            string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
            using var document = JsonDocument.Parse(File.ReadAllText(path));
            byte[] Report(string name) =>
                Convert.FromHexString(document.RootElement.GetProperty(name).GetProperty("report").GetString()!);
            byte[] secondI2c = Report("i2c_info");
            secondI2c[0] = 0x22;
            _reports = new Dictionary<byte, byte[]>
            {
                [1] = Report("identity"), [2] = new byte[64], [0x20] = Report("i2c_info"),
                [0x22] = secondI2c, [0x40] = Report("spi_info")
            };
            _reports[2][0] = 2;
        }

        public byte[] ReadFeatureReport(byte reportId) => _reports[reportId].ToArray();
        public void ValidateDeclaredReports(OpenHidBus.Protocol.DeviceIdentity identity) { }
        public void StartChannelInput(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure) => _input = input;

        public Task<OutputDelivery> SubmitChannelOutput(ReadOnlyMemory<byte> report)
        {
            ReadOnlySpan<byte> frame = report.Span;
            byte[] request = frame.Slice(4, frame[3]).ToArray();
            Requests.Add(request);
            byte[] response;
            if (request[2] == 0x21)
            {
                _reports[0x20][1] = 0;
                request.AsSpan(10, 4).CopyTo(_reports[0x20].AsSpan(8));
                response = request;
            }
            else
            {
                ushort readLength = BinaryPrimitives.ReadUInt16LittleEndian(request.AsSpan(6));
                response = new byte[10 + (TransferStatus == 0 ? readLength : PartialReadData.Length)];
                request.AsSpan(0, 10).CopyTo(response);
                response[3] = TransferStatus;
                if (TransferStatus == 0)
                {
                    for (int i = 0; i < readLength; i++) response[10 + i] = (byte)(0xa0 + i);
                }
                else
                {
                    if (PartialReadData.Length == 0)
                        BinaryPrimitives.WriteUInt16LittleEndian(response.AsSpan(4), 0);
                    BinaryPrimitives.WriteUInt16LittleEndian(response.AsSpan(6), (ushort)PartialReadData.Length);
                    PartialReadData.CopyTo(response, 10);
                }
            }
            _input!(Assert.Single(Frames.Fragment(frame[0], response, 100)));
            return Task.FromResult(new OutputDelivery(true));
        }

        public void Dispose() { }
    }

    [Fact]
    public void ReadWriteAndWriteReadUseSynchronousUpstreamMethodsAndPreserveWriteReadBoundary()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using I2cDevice device = OpenHidBusI2c.Open(session, new I2cConnectionSettings(0, 0x50), 100_000);

        device.Write([0x03, 0x04]);
        byte[] read = new byte[3];
        device.Read(read);
        byte[] combinedRead = new byte[2];
        device.WriteRead([0x17], combinedRead);

        Assert.Equal(new byte[] { 0xa0, 0xa1, 0xa2 }, read);
        Assert.Equal(new byte[] { 0xa0, 0xa1 }, combinedRead);
        Assert.Equal(new byte[] { 0x21, 0x20, 0x20, 0x20 }, backend.Requests.Select(r => r[2]));
        byte[] combined = backend.Requests[^1];
        Assert.Equal(0x50, BinaryPrimitives.ReadUInt16LittleEndian(combined.AsSpan(8)));
        Assert.Equal(1, BinaryPrimitives.ReadUInt16LittleEndian(combined.AsSpan(4)));
        Assert.Equal(2, BinaryPrimitives.ReadUInt16LittleEndian(combined.AsSpan(6)));
        Assert.Equal(new byte[] { 0x17 }, combined[10..]);

        I2cConnectionSettings copy = device.ConnectionSettings;
        Assert.Equal(0, copy.BusId);
        Assert.Equal(0x50, copy.DeviceAddress);
        Assert.NotSame(copy, device.ConnectionSettings);
    }

    [Fact]
    public void RejectsEmptyPhasesAndInvalidSevenBitAddressBeforeOutput()
    {
        var backend = new Backend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();

        Assert.Throws<ArgumentOutOfRangeException>(() =>
            OpenHidBusI2c.Open(session, new I2cConnectionSettings(0, 0x80), 100_000));
        using I2cDevice device = OpenHidBusI2c.Open(session, new I2cConnectionSettings(0, 0x50), 100_000);
        Assert.Throws<ArgumentException>(() => device.Read(Span<byte>.Empty));
        Assert.Throws<ArgumentException>(() => device.Write(ReadOnlySpan<byte>.Empty));
        Assert.Throws<ArgumentException>(() => device.WriteRead([0x01], Span<byte>.Empty));
        Assert.Throws<ArgumentException>(() => device.WriteRead(ReadOnlySpan<byte>.Empty, new byte[1]));
        Assert.Empty(backend.Requests);
    }

    [Fact]
    public void ReportsPeerFailureWithoutRetryingTheTransfer()
    {
        var backend = new Backend { TransferStatus = (byte)OhbpStatus.AddressNack };
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using I2cDevice device = OpenHidBusI2c.Open(session, new I2cConnectionSettings(0, 0x50), 100_000);

        var error = Assert.Throws<OpenHidBusI2cException>(() => device.Write([0x01]));

        Assert.Contains("0x10", error.Message);
        Assert.Equal((byte)OhbpStatus.AddressNack, error.Result.Transfer!.Status);
        Assert.Equal(new byte[] { 0x21, 0x20 }, backend.Requests.Select(r => r[2]));
    }

    [Fact]
    public void FailedTransferPreservesReliablePartialReadInException()
    {
        var backend = new Backend { TransferStatus = (byte)OhbpStatus.BusTimeout, PartialReadData = [0xa1] };
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using I2cDevice device = OpenHidBusI2c.Open(session, new I2cConnectionSettings(0, 0x50), 100_000);

        var error = Assert.Throws<OpenHidBusI2cException>(() => device.WriteRead([0x01], new byte[2]));
        Assert.Equal((byte)OhbpStatus.BusTimeout, error.Result.Transfer!.Status);
        Assert.Equal(new byte[] { 0xa1 }, error.Result.Transfer.ReadData);
        Assert.Equal(1, error.Result.Transfer.WriteCount);
        Assert.Equal(new byte[] { 0x21, 0x20 }, backend.Requests.Select(r => r[2]));
    }
}
