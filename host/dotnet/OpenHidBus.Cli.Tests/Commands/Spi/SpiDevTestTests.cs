// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Cli;
using OpenHidBus.Host;
using OpenHidBus.Protocol;
using System.Buffers.Binary;
using System.Text;
using System.Text.Json;

namespace OpenHidBus.Cli.Tests;

public class SpiDevTestTests
{
    [Fact]
    public void ParsesPayloadAndBoardSafety()
    {
        var options = SpiDevTest.Parse(["--channel", "0", "--cs", "1", "--spi-cs-polarity-mask", "0x02",
            "--no-external-selects", "0", "-C", "-p", @"Aé\xff", "-y"]);
        Assert.Equal(new byte[] { 0x41, 0xc3, 0xa9, 0xff }, options.Payload);
        Assert.Equal((byte)2, options.PolarityMask);
        Assert.True(options.CsHigh);
    }

    [Theory]
    [InlineData("--channel", "0", "--cs", "0", "-p", @"\xzz")]
    [InlineData("--channel", "0", "--cs", "0", "-p", "")]
    [InlineData("--channel", "0", "--cs", "0", "--mode", "1", "-H", "-p", "a")]
    [InlineData("--channel", "0", "--cs", "0", "-b", "16", "-p", "a")]
    [InlineData("--channel", "0", "--cs", "0", "-d", "1", "-p", "a")]
    [InlineData("--channel", "0", "--cs", "8", "-p", "a")]
    public void InvalidArgumentsFailBeforeBusWork(params string[] args) =>
        Assert.Throws<ArgumentException>(() => SpiDevTest.Parse(args));

    [Fact]
    public void SavedSpiSettingsRequireBoardConfirmationAndMatchingMask()
    {
        var config = BoardConfiguration.Parse(Encoding.UTF8.GetBytes(
            """{"version":1,"device":"x","spi":{"0":{"polarity_mask":2,"external_selects":"none"}}}"""));
        var options = SpiDevTest.Parse(["--channel", "0", "--cs", "1", "-C", "-p", "a"]);
        Assert.Throws<ArgumentException>(() => SpiDevTest.ApplyBoardSettings(options, config));
        var applied = SpiDevTest.ApplyBoardSettings(options with { ConfirmBoard = true }, config);
        Assert.Equal((byte)2, applied.PolarityMask);
        Assert.Contains(0, applied.NoExternalSelects);
        Assert.Throws<ArgumentException>(() => SpiDevTest.ApplyBoardSettings(
            options with { ConfirmBoard = true, PolarityMask = 0 }, config));
    }

    [Fact]
    public void RejectsMissingOrConflictingSelectionSafety()
    {
        var options = SpiDevTest.Parse(["--channel", "0", "--cs", "1", "-p", "a"]);
        Assert.Throws<ArgumentException>(() => SpiDevTest.ApplyBoardSettings(options, null));
        Assert.Throws<ArgumentException>(() => SpiDevTest.ApplyBoardSettings(
            options with { PolarityMask = 2, NoExternalSelects = [0] }, null));
    }

    [Fact]
    public async Task ExchangePrintsPartialDataAndDoesNotRetry()
    {
        var output = new StringWriter();
        var error = new StringWriter();
        int calls = 0;
        var result = new SpiOperationResult(null, null, new TransferResult(0x13, 1, [0x12]), null);
        int exit = await SpiDevTest.ExecuteAsync(() => { calls++; return Task.FromResult(result); },
            2, false, [1, 2], output, error, () => false);
        Assert.Equal(1, exit);
        Assert.Equal(1, calls);
        Assert.Equal($"0x12{Environment.NewLine}", output.ToString());
        Assert.Contains("partial", error.ToString(), StringComparison.OrdinalIgnoreCase);
        Assert.Contains("0x13", error.ToString());
    }

    [Fact]
    public async Task InterruptedExchangeKeepsConfirmedData()
    {
        var output = new StringWriter();
        var result = new SpiOperationResult(null, null, new TransferResult(0, 1, [0x34]), null);
        bool interrupted = false;
        int exit = await SpiDevTest.ExecuteAsync(() => { interrupted = true; return Task.FromResult(result); },
            1, false, [1], output, new StringWriter(), () => interrupted);
        Assert.Equal(130, exit);
        Assert.Equal($"34{Environment.NewLine}", output.ToString());
    }

    [Fact]
    public async Task InterruptionBeforeExchangePreventsSubmission()
    {
        int calls = 0;
        int exit = await SpiDevTest.ExecuteAsync(() =>
        {
            calls++;
            return Task.FromResult(new SpiOperationResult(null, null, null, null));
        }, 1, false, [1], new StringWriter(), new StringWriter(), () => true);
        Assert.Equal(130, exit);
        Assert.Equal(0, calls);
    }

    [Fact]
    public async Task OutputFailurePreservesPeerStatusAndDoesNotRetry()
    {
        int calls = 0;
        var error = new StringWriter();
        int exit = await SpiDevTest.ExecuteAsync(() =>
        {
            calls++;
            return Task.FromResult(new SpiOperationResult(new ControlResult(0, null),
                new ControlResult(0, 500000), new TransferResult(0, 1, [1]), null));
        }, 1, false, [1], new FailingWriter(), error, () => false);
        Assert.Equal(1, exit);
        Assert.Equal(1, calls);
        Assert.Contains("peer status 0x00", error.ToString());
        Assert.Contains("configuration response status 0x00", error.ToString());
        Assert.Contains("clock response status 0x00, rate 500000 Hz", error.ToString());
        Assert.Contains("will not be retried", error.ToString());
    }

    [Fact]
    public async Task ExchangeUsesOneTrackedSpiTransaction()
    {
        var backend = new SpiBackend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.Spi(0, 2, true);
        var request = new SpiOperationRequest(null, null, 1, 0, false, true, false, 0);
        var output = new StringWriter();
        byte[] write = [0x10, 0x20];
        int exit = await SpiDevTest.ExecuteAsync(() => channel.ExchangeAsync(request, write, 2),
            2, false, write, output, new StringWriter(), () => false);
        Assert.Equal(0, exit);
        Assert.Equal($"a0a1{Environment.NewLine}", output.ToString());
        Assert.Single(backend.Requests);
        Assert.Equal(0x40, backend.Requests[0][2]);
        Assert.Equal(write, backend.Requests[0][11..]);
    }

    private sealed class SpiBackend : IHostBackend
    {
        private readonly Dictionary<byte, byte[]> _reports;
        private Action<ReadOnlyMemory<byte>>? _input;
        internal readonly List<byte[]> Requests = [];
        public bool SupportsOutputInputInitiationOrdering => true;
        public bool SupportsFragmentedOutput => true;

        internal SpiBackend()
        {
            string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
            using var document = JsonDocument.Parse(File.ReadAllText(path));
            byte[] Report(string name) =>
                Convert.FromHexString(document.RootElement.GetProperty(name).GetProperty("report").GetString()!);
            byte[] second = Report("i2c_info");
            second[0] = 0x22;
            _reports = new()
            {
                [1] = Report("identity"), [2] = new byte[64], [0x20] = Report("i2c_info"),
                [0x22] = second, [0x40] = Report("spi_info")
            };
            _reports[2][0] = 2;
            _reports[0x40][1] = 0;
            _reports[0x40][30] = 0;
        }

        public byte[] ReadFeatureReport(byte reportId) => _reports[reportId].ToArray();
        public void ValidateDeclaredReports(DeviceIdentity identity) { }
        public void StartChannelInput(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure) => _input = input;
        public Task<OutputDelivery> SubmitChannelOutput(ReadOnlyMemory<byte> report)
        {
            ReadOnlySpan<byte> frame = report.Span;
            byte[] request = frame.Slice(4, frame[3]).ToArray();
            Requests.Add(request);
            int readLength = BinaryPrimitives.ReadUInt16LittleEndian(request.AsSpan(6));
            byte[] response = new byte[10 + readLength];
            request.AsSpan(0, 10).CopyTo(response);
            for (int i = 0; i < readLength; i++) response[10 + i] = (byte)(0xa0 + i);
            _input!(Assert.Single(Frames.Fragment(frame[0], response, 100)));
            return Task.FromResult(new OutputDelivery(true));
        }

        public void Dispose() { }
    }

    private sealed class FailingWriter : StringWriter
    {
        public override void WriteLine(string? value) => throw new IOException("closed output");
    }
}
