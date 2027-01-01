// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using System.Text;
using System.Text.Json;
using OpenHidBus.Cli;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Cli.Tests;

public sealed class I2cCommandTests
{
    [Fact]
    public void ParsesI2cGetByteWordAndFixedBlockForms()
    {
        var single = I2cCommands.Parse("i2cget", ["0", "0x50"]);
        Assert.Equal([], single.Write);
        Assert.Equal(1, single.ReadLength);

        var word = I2cCommands.Parse("i2cget", ["0", "0x50", "0x10", "w"]);
        Assert.Equal([0x10], word.Write);
        Assert.Equal(2, word.ReadLength);
        Assert.Equal(I2cReadFormat.Word, word.ReadFormat);

        var block = I2cCommands.Parse("i2cget", ["0", "0x50", "0x10", "i", "3"]);
        Assert.Equal([0x10], block.Write);
        Assert.Equal(3, block.ReadLength);
    }

    [Fact]
    public void ParsesI2cSetModesAndLittleEndianWord()
    {
        var shortWrite = I2cCommands.Parse("i2cset", ["0", "0x50", "0x10"]);
        Assert.Equal([0x10], shortWrite.Write);

        var byteWrite = I2cCommands.Parse("i2cset", ["0", "0x50", "0x10", "0xab"]);
        Assert.Equal([0x10, 0xab], byteWrite.Write);

        var wordWrite = I2cCommands.Parse("i2cset", ["0", "0x50", "0x10", "0x1234", "w"]);
        Assert.Equal([0x10, 0x34, 0x12], wordWrite.Write);

        var blockWrite = I2cCommands.Parse("i2cset", ["0", "0x50", "0x10", "1", "2", "i"]);
        Assert.Equal([0x10, 1, 2], blockWrite.Write);
    }

    [Fact]
    public void ParsesOneWriteReadPairAsOneRequest()
    {
        var request = I2cCommands.Parse("i2ctransfer",
            ["--i2c-rate-hz", "100000", "0", "w2@0x50", "0x10", "0x34", "r3"]);

        Assert.Equal(0x50, request.Address);
        Assert.Equal([0x10, 0x34], request.Write);
        Assert.Equal(3, request.ReadLength);
        Assert.Equal((uint)100000, request.Rate);
    }

    [Fact]
    public void ParsesCommonDeviceRateAndConfirmationOptions()
    {
        var request = I2cCommands.Parse("i2cget",
            ["--device", "adapter path", "--config", "board.json", "--confirm-board",
                "--no-external-selects", "1", "--i2c-rate-hz", "100000", "-y", "0", "0x50"]);

        Assert.Equal("adapter path", request.Device);
        Assert.Equal("board.json", request.Config);
        Assert.True(request.ConfirmBoard);
        Assert.Equal([1], request.NoExternalSelects);
        Assert.Equal((uint)100000, request.Rate);
        Assert.True(request.Yes);
    }

    [Theory]
    [InlineData("i2cget", "0", "0x07")]
    [InlineData("i2cget", "0", "0x50", "0x100")]
    [InlineData("i2cget", "0", "0x50", "0x10", "i", "0")]
    [InlineData("i2cget", "0", "0x50", "0x10", "w", "2")]
    [InlineData("i2cset", "0", "0x50", "0x10", "0x100")]
    [InlineData("i2cset", "0", "0x50", "0x10", "1", "2", "b")]
    [InlineData("i2cset", "0", "0x50", "0x10", "w")]
    [InlineData("i2ctransfer", "0", "r0@0x50")]
    [InlineData("i2ctransfer", "0", "r1")]
    [InlineData("i2ctransfer", "0", "r1@0x50", "w1", "0")]
    [InlineData("i2ctransfer", "0", "w2@0x50", "1")]
    [InlineData("i2ctransfer", "0", "w1@0x50", "1", "r1@0x51")]
    public void RejectsInvalidSyntaxBeforeOpeningAnything(string command, params string[] args) =>
        Assert.Throws<ArgumentException>(() => I2cCommands.Parse(command, args));

    [Fact]
    public void AppliesSavedRateOnlyWithConfirmationAndNeverSelectsDeviceImplicitly()
    {
        var config = BoardConfiguration.Parse(Encoding.UTF8.GetBytes(
            """{"version":1,"device":"adapter path","i2c":{"0":{"rate_hz":100000}}}"""));
        var unconfirmed = I2cCommands.Parse("i2cget",
            ["--config", "board.json", "0", "0x50"]);
        Assert.Throws<ArgumentException>(() => I2cCommands.ApplyConfiguration(unconfirmed, config));

        var confirmed = I2cCommands.Parse("i2cget",
            ["--config", "board.json", "--confirm-board", "0", "0x50"]);
        var configured = I2cCommands.ApplyConfiguration(confirmed, config);
        Assert.Equal((uint)100000, configured.Rate);
        Assert.Null(configured.Device);

        var overridden = I2cCommands.Parse("i2cget",
            ["--config", "board.json", "--i2c-rate-hz", "200000", "0", "0x50"]);
        Assert.Equal((uint)200000, I2cCommands.ApplyConfiguration(overridden, config).Rate);
    }

    [Fact]
    public async Task WordReadUsesOneCombinedTransactionAndFormatsLittleEndian()
    {
        var backend = new FakeI2cBackend { ReadData = [0x34, 0x12] };
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        var request = I2cCommands.Parse("i2cget", ["0", "0x50", "0x10", "w"]);
        var output = new StringWriter();
        var error = new StringWriter();

        int exit = await I2cCommands.ExecuteAsync(request, channel, output, error);

        Assert.Equal(0, exit);
        Assert.Equal("0x1234" + Environment.NewLine, output.ToString());
        Assert.Empty(error.ToString());
        var sent = Assert.Single(backend.Requests);
        Assert.Equal(1, BinaryPrimitives.ReadUInt16LittleEndian(sent.AsSpan(4)));
        Assert.Equal(2, BinaryPrimitives.ReadUInt16LittleEndian(sent.AsSpan(6)));
        Assert.Equal((ushort)0x50, BinaryPrimitives.ReadUInt16LittleEndian(sent.AsSpan(8)));
        Assert.Equal([0x10], sent[10..]);
    }

    [Fact]
    public async Task TransferWriteReadRemainsOneProtocolTransaction()
    {
        var backend = new FakeI2cBackend { ReadData = [0xaa, 0xbb] };
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        var request = I2cCommands.Parse("i2ctransfer", ["0", "w1@0x50", "0x10", "r2"]);
        var output = new StringWriter();
        var error = new StringWriter();

        int exit = await I2cCommands.ExecuteAsync(request, channel, output, error);

        Assert.Equal(0, exit);
        Assert.Equal("0xaa 0xbb" + Environment.NewLine, output.ToString());
        Assert.Empty(error.ToString());
        var sent = Assert.Single(backend.Requests);
        Assert.Equal(1, BinaryPrimitives.ReadUInt16LittleEndian(sent.AsSpan(4)));
        Assert.Equal(2, BinaryPrimitives.ReadUInt16LittleEndian(sent.AsSpan(6)));
        Assert.Equal([0x10], sent[10..]);
    }

    [Fact]
    public async Task SetWritesRegisterAndValueOnceWithoutReadOutput()
    {
        var backend = new FakeI2cBackend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        var request = I2cCommands.Parse("i2cset", ["0", "0x50", "0x10", "0xab"]);
        var output = new StringWriter();
        var error = new StringWriter();

        int exit = await I2cCommands.ExecuteAsync(request, channel, output, error);

        Assert.Equal(0, exit);
        Assert.Empty(output.ToString());
        Assert.Empty(error.ToString());
        var sent = Assert.Single(backend.Requests);
        Assert.Equal(2, BinaryPrimitives.ReadUInt16LittleEndian(sent.AsSpan(4)));
        Assert.Equal(0, BinaryPrimitives.ReadUInt16LittleEndian(sent.AsSpan(6)));
        Assert.Equal([0x10, 0xab], sent[10..]);
    }

    [Fact]
    public async Task FailedPartialReadPrintsOnlyReliableBytesAndCounts()
    {
        var backend = new FakeI2cBackend
        {
            Status = 0x14,
            WriteCount = 1,
            ReadData = [0x12]
        };
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        var request = I2cCommands.Parse("i2cget", ["0", "0x50", "0x10", "w"]);
        var output = new StringWriter();
        var error = new StringWriter();

        int exit = await I2cCommands.ExecuteAsync(request, channel, output, error);

        Assert.Equal(1, exit);
        Assert.Equal("0x12" + Environment.NewLine, output.ToString());
        Assert.Contains("partial read data from failed operation", error.ToString());
        Assert.Contains("status 0x14 (BusError)", error.ToString());
        Assert.Contains("write count 1, read count 1", error.ToString());
    }

    [Theory]
    [InlineData(0x09, "ResourceBusy")]
    [InlineData(0x0b, "ClockNotSet")]
    public async Task FailedTransferReportsCurrentStatusName(byte status, string name)
    {
        var request = I2cCommands.Parse("i2cget", ["0", "0x50"]);
        var error = new StringWriter();

        int exit = await I2cCommands.ExecuteWithOperationAsync(request,
            () => Task.FromResult(new I2cOperationResult(null, new TransferResult(status, 0, []), null)),
            new StringWriter(), error);

        Assert.Equal(1, exit);
        Assert.Contains($"status 0x{status:x2} ({name})", error.ToString());
    }

    [Fact]
    public async Task FailedClockPreparationReportsCurrentStatusName()
    {
        var request = I2cCommands.Parse("i2cget", ["0", "0x50"]);
        var error = new StringWriter();

        int exit = await I2cCommands.ExecuteWithOperationAsync(request,
            () => Task.FromResult(new I2cOperationResult(new ControlResult(0x09, null), null, null)),
            new StringWriter(), error);

        Assert.Equal(1, exit);
        Assert.Contains("status 0x09 (ResourceBusy)", error.ToString());
    }

    [Fact]
    public async Task OutputFailurePreservesPeerEvidenceWithoutRetry()
    {
        int calls = 0;
        var request = I2cCommands.Parse("i2cget", ["0", "0x50"]);
        var error = new StringWriter();
        int exit = await I2cCommands.ExecuteWithOperationAsync(request, () =>
        {
            calls++;
            return Task.FromResult(new I2cOperationResult(new ControlResult(0, 100000),
                new TransferResult(0, 0, [0x12]), null));
        }, new FailingWriter(), error);
        Assert.Equal(1, exit);
        Assert.Equal(1, calls);
        Assert.Contains("peer status 0x00", error.ToString());
        Assert.Contains("clock response status 0x00, rate 100000 Hz", error.ToString());
        Assert.Contains("will not be retried", error.ToString());
    }

    private sealed class FailingWriter : StringWriter
    {
        public override void WriteLine(string? value) => throw new IOException("closed output");
    }

    [Fact]
    public async Task InfoFailureAfterSuccessfulReadStillReportsFailedOperationData()
    {
        var request = I2cCommands.Parse("i2cget", ["0", "0x50"]);
        var output = new StringWriter();
        var error = new StringWriter();

        int exit = await I2cCommands.ExecuteWithOperationAsync(request,
            () => Task.FromResult(new I2cOperationResult(null,
                new TransferResult(0, 0, [0x42]), new IOException("INFO could not be verified"))),
            output, error);

        Assert.Equal(1, exit);
        Assert.Equal("0x42" + Environment.NewLine, output.ToString());
        Assert.Contains("read data from failed operation", error.ToString());
        Assert.Contains("INFO verification failed", error.ToString());
    }

    [Fact]
    public async Task FailedTransferReportsEarlierAcceptedClock()
    {
        var request = I2cCommands.Parse("i2cget", ["0", "0x50"]);
        var error = new StringWriter();
        int exit = await I2cCommands.ExecuteWithOperationAsync(request,
            () => Task.FromResult(new I2cOperationResult(new ControlResult(0, 100000),
                new TransferResult(0x14, 0, []), null)),
            new StringWriter(), error);
        Assert.Equal(1, exit);
        Assert.Contains("earlier clock response status 0x00, rate 100000 Hz", error.ToString());
        Assert.Contains("status 0x14", error.ToString());
    }

    [Fact]
    public async Task UnknownCompletionIsReportedAndNeverRetried()
    {
        var request = I2cCommands.Parse("i2cset", ["0", "0x50", "0x10", "0xaa"]);
        var error = new StringWriter();
        int calls = 0;

        int exit = await I2cCommands.ExecuteWithOperationAsync(request, () =>
        {
            calls++;
            return Task.FromException<I2cOperationResult>(
                new CompletionUnknownException("fake response timeout"));
        }, new StringWriter(), error);

        Assert.Equal(1, exit);
        Assert.Equal(1, calls);
        Assert.Contains("completion may be unknown", error.ToString());
        Assert.Contains("write count unknown", error.ToString());
    }

    [Fact]
    public async Task InterruptionBeforeSubmissionDoesNotStartBusWork()
    {
        var backend = new FakeI2cBackend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        var request = I2cCommands.Parse("i2cset", ["0", "0x50", "0x10", "0xaa"]);

        int exit = await I2cCommands.ExecuteAsync(request, channel, new StringWriter(),
            new StringWriter(), () => true);

        Assert.Equal(130, exit);
        Assert.Empty(backend.Requests);
    }

    [Fact]
    public void DecliningConfirmationStopsBeforeDeviceDiscovery()
    {
        TextReader oldInput = Console.In;
        TextWriter oldOutput = Console.Out;
        TextWriter oldError = Console.Error;
        var output = new StringWriter();
        var error = new StringWriter();
        try
        {
            Console.SetIn(new StringReader("n\n"));
            Console.SetOut(output);
            Console.SetError(error);

            int exit = I2cCommands.Run(["i2cset", "0", "0x50", "0x10"]);

            Assert.Equal(1, exit);
            Assert.Contains("Aborted.", error.ToString());
            Assert.Empty(output.ToString());
        }
        finally
        {
            Console.SetIn(oldInput);
            Console.SetOut(oldOutput);
            Console.SetError(oldError);
        }
    }

    [Fact]
    public async Task InterruptionDuringOperationWaitsForOneResultAndDoesNotRetry()
    {
        int interrupted = 0;
        var backend = new FakeI2cBackend
        {
            ReadData = [0x5a],
            AfterSubmit = () => Interlocked.Exchange(ref interrupted, 1)
        };
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        var request = I2cCommands.Parse("i2cget", ["0", "0x50"]);
        var output = new StringWriter();
        var error = new StringWriter();

        int exit = await I2cCommands.ExecuteAsync(request, channel, output, error,
            () => Volatile.Read(ref interrupted) != 0);

        Assert.Equal(130, exit);
        Assert.Equal("0x5a" + Environment.NewLine, output.ToString());
        Assert.Contains("interrupted; no retry was attempted", error.ToString());
        Assert.Single(backend.Requests);
    }

    private sealed class FakeI2cBackend : IHostBackend
    {
        private readonly Dictionary<byte, byte[]> _reports;
        private Action<ReadOnlyMemory<byte>>? _input;

        internal List<byte[]> Requests { get; } = [];
        internal byte Status { get; init; }
        internal ushort? WriteCount { get; init; }
        internal byte[] ReadData { get; init; } = [];
        internal Action? AfterSubmit { get; init; }
        public bool SupportsOutputInputInitiationOrdering => true;
        public bool SupportsFragmentedOutput => true;

        internal FakeI2cBackend()
        {
            string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
            using var document = JsonDocument.Parse(File.ReadAllText(path));
            byte[] Report(string name) =>
                Convert.FromHexString(document.RootElement.GetProperty(name).GetProperty("report").GetString()!);
            byte[] i2c = Report("i2c_info");
            i2c[1] = 0;
            byte[] otherI2c = i2c.ToArray();
            otherI2c[0] = 0x22;
            byte[] reset = new byte[64];
            reset[0] = 2;
            _reports = new()
            {
                [1] = Report("identity"),
                [2] = reset,
                [0x20] = i2c,
                [0x22] = otherI2c,
                [0x40] = Report("spi_info"),
            };
        }

        public byte[] ReadFeatureReport(byte reportId) => _reports[reportId].ToArray();
        public void ValidateDeclaredReports(DeviceIdentity identity) { }
        public void StartChannelInput(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure) => _input = input;

        public Task<OutputDelivery> SubmitChannelOutput(ReadOnlyMemory<byte> report)
        {
            byte[] frame = report.ToArray();
            byte[] message = frame.AsSpan(4, frame[3]).ToArray();
            Requests.Add(message);

            var response = new byte[10 + ReadData.Length];
            message.AsSpan(0, 10).CopyTo(response);
            response[3] = Status;
            BinaryPrimitives.WriteUInt16LittleEndian(response.AsSpan(4),
                WriteCount ?? BinaryPrimitives.ReadUInt16LittleEndian(message.AsSpan(4)));
            BinaryPrimitives.WriteUInt16LittleEndian(response.AsSpan(6), (ushort)ReadData.Length);
            ReadData.CopyTo(response, 10);
            _input!(Assert.Single(Frames.Fragment(frame[0], response, 100)));
            AfterSubmit?.Invoke();
            return Task.FromResult(new OutputDelivery(true));
        }

        public void Dispose() { }
    }
}
