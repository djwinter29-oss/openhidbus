// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using System.Diagnostics;
using System.Text.Json;
using OpenHidBus.Cli;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Cli.Tests;

public class I2cDetectTests
{
    [Fact]
    public void ParsesExplicitScanOptions()
    {
        var options = I2cDetect.Parse(["--device", "/dev/hidraw5", "--i2c-rate-hz", "100000",
            "--probe-mode", "read", "--start-address", "0x10", "--end-address", "0x12", "-y", "0"]);
        Assert.Equal(new ScanOptions(0, "/dev/hidraw5", 100000, true, true, 0x10, 0x12), options);
    }

    [Fact]
    public void ParsesBoardConfigurationAndDeclarations()
    {
        var options = I2cDetect.Parse(["--config", "board.json", "--confirm-board",
            "--no-external-selects", "0", "--no-external-selects", "1", "0"]);
        Assert.Equal("board.json", options.Config);
        Assert.True(options.ConfirmBoard);
        Assert.Equal(new[] { 0, 1 }, options.NoExternalSelects);
    }

    [Theory]
    [InlineData("--start-address", "0x07", "0")]
    [InlineData("--end-address", "0x78", "0")]
    [InlineData("--start-address", "0x30", "--end-address", "0x20", "0")]
    [InlineData("--probe-mode", "invalid", "0")]
    [InlineData("--i2c-rate-hz", "0", "0")]
    [InlineData("--no-external-selects", "16", "0")]
    [InlineData("--confirm-board", "--confirm-board", "0")]
    [InlineData("16")]
    [InlineData("0", "-y")]
    public void InvalidScanArgumentsFailBeforeOpening(params string[] args) =>
        Assert.Throws<ArgumentException>(() => I2cDetect.Parse(args));

    [Fact]
    public async Task ScanReportsAckAndNackInOrder()
    {
        var output = new StringWriter();
        var error = new StringWriter();
        var addresses = new List<int>();
        var options = new ScanOptions(0, null, null, true, false, 0x10, 0x11);
        Task<I2cOperationResult> Probe(int address)
        {
            addresses.Add(address);
            return Task.FromResult(Result(address == 0x10 ? (byte)0 : (byte)0x10));
        }

        int exit = await I2cDetect.ScanAsync(options, output, error, Probe, () => false);
        Assert.Equal(0, exit);
        Assert.Equal([0x10, 0x11], addresses);
        Assert.Contains("10: 10 --", output.ToString());
        Assert.Empty(error.ToString());
    }

    [Fact]
    public async Task ScanStopsAfterFailureAndPreservesConfirmedCells()
    {
        var output = new StringWriter();
        var error = new StringWriter();
        var addresses = new List<int>();
        var options = new ScanOptions(0, null, null, true, false, 0x10, 0x12);
        Task<I2cOperationResult> Probe(int address)
        {
            addresses.Add(address);
            return address == 0x11
                ? Task.FromException<I2cOperationResult>(new IOException("transport failed"))
                : Task.FromResult(Result(0));
        }

        int exit = await I2cDetect.ScanAsync(options, output, error, Probe, () => false);
        Assert.Equal(1, exit);
        Assert.Equal([0x10, 0x11], addresses);
        Assert.Contains("10: 10 ?? ??", output.ToString());
        Assert.Contains("completion may be unknown", error.ToString(), StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public async Task FailedInfoCheckKeepsConfirmedResultAndStops()
    {
        var output = new StringWriter();
        var error = new StringWriter();
        int calls = 0;
        var options = new ScanOptions(0, null, null, true, false, 0x10, 0x11);
        Task<I2cOperationResult> Probe(int _)
        {
            calls++;
            return Task.FromResult(new I2cOperationResult(new ControlResult(0, 100000),
                new TransferResult(0, 0, []), new IOException("INFO failed")));
        }

        int exit = await I2cDetect.ScanAsync(options, output, error, Probe, () => false);
        Assert.Equal(1, exit);
        Assert.Equal(1, calls);
        Assert.Contains("10: 10 ??", output.ToString());
        Assert.Contains("INFO check failed", error.ToString());
        Assert.Contains("clock response status 0x00, rate 100000 Hz", error.ToString());
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task RejectedProbeOrClockPreparationStopsScan(bool rejectClock)
    {
        var output = new StringWriter();
        var error = new StringWriter();
        int calls = 0;
        var options = new ScanOptions(0, null, null, true, false, 0x10, 0x11);
        Task<I2cOperationResult> Probe(int _)
        {
            calls++;
            return Task.FromResult(rejectClock
                ? new I2cOperationResult(new ControlResult(0x04, null), null, null)
                : Result(0x13));
        }

        int exit = await I2cDetect.ScanAsync(options, output, error, Probe, () => false);
        Assert.Equal(1, exit);
        Assert.Equal(1, calls);
        Assert.Contains("10: ?? ??", output.ToString());
        Assert.Contains(rejectClock ? "status 0x04" : "status 0x13", error.ToString());
    }

    [Fact]
    public async Task InterruptStopsBeforeNextProbe()
    {
        var output = new StringWriter();
        var error = new StringWriter();
        int calls = 0;
        var options = new ScanOptions(0, null, null, true, false, 0x10, 0x11);
        Task<I2cOperationResult> Probe(int _)
        {
            calls++;
            return Task.FromResult(Result(0x10));
        }
        int exit = await I2cDetect.ScanAsync(options, output, error, Probe, () => calls > 0);
        Assert.Equal(130, exit);
        Assert.Equal(1, calls);
        Assert.Contains("10: -- ??", output.ToString());
    }

    [Fact]
    public async Task ScanUsesTrackedChannelWithFakeBackend()
    {
        var backend = new ScanBackend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        var output = new StringWriter();
        var error = new StringWriter();
        var options = new ScanOptions(0, null, null, true, false, 0x10, 0x11);
        int exit = await I2cDetect.ScanAsync(options, output, error,
            address => channel.ProbeWriteAsync(address), () => false);
        Assert.Equal(0, exit);
        Assert.Equal([0x10, 0x11], backend.Addresses);
        Assert.All(backend.WriteCounts, count => Assert.Equal(0, count));
        Assert.Contains("10: 10 --", output.ToString());
        Assert.Empty(error.ToString());
    }

    [Fact]
    public async Task ReadProbeUsesItsDistinctWireForm()
    {
        var backend = new ScanBackend();
        using var session = HostSession.Open(backend);
        session.EnableUnverifiedBusIo();
        using var channel = session.I2c(0);
        var options = new ScanOptions(0, null, null, true, true, 0x10, 0x10);
        int exit = await I2cDetect.ScanAsync(options, new StringWriter(), new StringWriter(),
            address => channel.ProbeReadAsync(address), () => false);
        Assert.Equal(0, exit);
        Assert.Equal([ushort.MaxValue], backend.WriteCounts);
    }

    [Fact]
    public async Task OutputFailureStopsBeforeAnotherProbe()
    {
        int calls = 0;
        var error = new StringWriter();
        var options = new ScanOptions(0, null, null, true, false, 0x10, 0x11);
        Task<I2cOperationResult> Probe(int _)
        {
            calls++;
            return Task.FromResult(new I2cOperationResult(new ControlResult(0, 100000),
                new TransferResult(0, 0, []), new IOException("INFO failed")));
        }
        int exit = await I2cDetect.ScanAsync(options, new FailingWriter(2),
            error, Probe, () => false);
        Assert.Equal(1, exit);
        Assert.Equal(1, calls);
        Assert.Contains("1 accepted probe", error.ToString());
        Assert.Contains("peer status 0x00", error.ToString());
        Assert.Contains("INFO failed", error.ToString());
        Assert.Contains("clock response status 0x00, rate 100000 Hz", error.ToString());
        Assert.Contains("not be retried", error.ToString());
    }

    [Fact]
    public async Task OutputFailureBeforeFirstProbePreventsSubmission()
    {
        int calls = 0;
        var error = new StringWriter();
        var options = new ScanOptions(0, null, null, true, false, 0x10, 0x11);
        int exit = await I2cDetect.ScanAsync(options, new FailingWriter(1), error, _ =>
        {
            calls++;
            return Task.FromResult(Result(0));
        }, () => false);
        Assert.Equal(1, exit);
        Assert.Equal(0, calls);
        Assert.Contains("0 accepted probe", error.ToString());
    }

    [Fact]
    public async Task OutputFailureAfterScanRetainsLastPeerStatus()
    {
        var error = new StringWriter();
        var options = new ScanOptions(0, null, null, true, false, 0x10, 0x10);
        int exit = await I2cDetect.ScanAsync(options, new FailingWriter(3), error,
            _ => Task.FromResult(Result(0x10)), () => false);
        Assert.Equal(1, exit);
        Assert.Contains("1 accepted probe", error.ToString());
        Assert.Contains("peer status 0x10", error.ToString());
    }

    [Fact]
    public void DecliningConfirmationDoesNotOpenDevice()
    {
        var start = new ProcessStartInfo("dotnet")
        {
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false
        };
        foreach (string arg in new[] { Path.Combine(AppContext.BaseDirectory, "OpenHidBus.Cli.dll"),
            "i2cdetect", "--device", "nonexistent-device", "0" })
            start.ArgumentList.Add(arg);
        using var process = Process.Start(start)!;
        process.StandardInput.WriteLine("n");
        process.StandardInput.Close();
        string error = process.StandardError.ReadToEnd();
        process.WaitForExit();
        Assert.Equal(1, process.ExitCode);
        Assert.Contains("Aborted.", error);
        Assert.DoesNotContain("not found", error);
    }

    private static I2cOperationResult Result(byte status) =>
        new(null, new TransferResult(status, 0, []), null);

    private sealed class FailingWriter(int failOnFlush) : StringWriter
    {
        private int _flushes;
        public override void Flush()
        {
            if (++_flushes == failOnFlush) throw new IOException("output failed");
            base.Flush();
        }
    }

    private sealed class ScanBackend : IHostBackend
    {
        private readonly Dictionary<byte, byte[]> _reports;
        private Action<ReadOnlyMemory<byte>>? _input;
        internal List<int> Addresses { get; } = [];
        internal List<ushort> WriteCounts { get; } = [];
        public bool SupportsOutputInputInitiationOrdering => true;
        public bool SupportsFragmentedOutput => true;

        internal ScanBackend()
        {
            string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
            using var document = JsonDocument.Parse(File.ReadAllText(path));
            byte[] Report(string name) =>
                Convert.FromHexString(document.RootElement.GetProperty(name).GetProperty("report").GetString()!);
            byte[] first = Report("i2c_info");
            first[1] = 0;
            byte[] second = first.ToArray();
            second[0] = 0x22;
            byte[] reset = new byte[64];
            reset[0] = 2;
            _reports = new()
            {
                [1] = Report("identity"), [2] = reset,
                [0x20] = first, [0x22] = second, [0x40] = Report("spi_info")
            };
        }

        public byte[] ReadFeatureReport(byte reportId) => _reports[reportId].ToArray();
        public void ValidateDeclaredReports(DeviceIdentity identity) { }
        public void StartChannelInput(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure) => _input = input;

        public Task<OutputDelivery> SubmitChannelOutput(ReadOnlyMemory<byte> report)
        {
            ReadOnlySpan<byte> frame = report.Span;
            byte[] message = frame.Slice(4, frame[3]).ToArray();
            Assert.Equal(0x20, message[2]);
            int address = BinaryPrimitives.ReadUInt16LittleEndian(message.AsSpan(8));
            Addresses.Add(address);
            WriteCounts.Add(BinaryPrimitives.ReadUInt16LittleEndian(message.AsSpan(4)));
            message[3] = address == 0x11 ? (byte)0x10 : (byte)0;
            message[4] = message[5] = 0;
            _input!(Assert.Single(Frames.Fragment(frame[0], message, 100)));
            return Task.FromResult(new OutputDelivery(true));
        }

        public void Dispose() { }
    }
}
