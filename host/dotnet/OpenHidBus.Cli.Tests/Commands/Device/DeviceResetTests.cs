// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Diagnostics;
using System.Text.Json;
using OpenHidBus.Cli;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Cli.Tests;

public class DeviceResetTests
{
    private sealed class NotificationWriter(string marker = "manual intervention is required") : StringWriter
    {
        internal TaskCompletionSource Notified = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public override void WriteLine(string? value)
        {
            base.WriteLine(value);
            if (value?.Contains(marker, StringComparison.Ordinal) == true)
                Notified.TrySetResult();
        }
    }

    private sealed class Backend : ISystemResetBackend
    {
        private readonly Dictionary<byte, byte[]> _reports;
        internal int Writes;
        internal bool FailWrite;
        internal bool FailClose;
        internal ManualResetEventSlim? CloseGate;
        internal TaskCompletionSource CloseStarted = new(TaskCreationOptions.RunContinuationsAsynchronously);
        internal TaskCompletionSource Closed = new(TaskCreationOptions.RunContinuationsAsynchronously);

        internal Backend(ushort? sessionId = null)
        {
            string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
            using var document = JsonDocument.Parse(File.ReadAllText(path));
            byte[] Report(string name) =>
                Convert.FromHexString(document.RootElement.GetProperty(name).GetProperty("report").GetString()!);
            byte[] identity = Report("identity");
            byte[] i2c = Report("i2c_info");
            byte[] secondI2c = i2c.ToArray();
            byte[] spi = Report("spi_info");
            secondI2c[0] = 0x22;
            if (sessionId is ushort id)
            {
                identity[6] = i2c[4] = secondI2c[4] = spi[4] = (byte)id;
                identity[7] = i2c[5] = secondI2c[5] = spi[5] = (byte)(id >> 8);
            }
            _reports = new()
            {
                [1] = identity,
                [2] = [2, .. new byte[63]],
                [0x20] = i2c,
                [0x22] = secondI2c,
                [0x40] = spi
            };
        }

        public byte[] ReadFeatureReport(byte reportId) => _reports[reportId].ToArray();
        public void ValidateDeclaredReports(DeviceIdentity identity) { }
        public void WriteSystemReset(byte[] report)
        {
            Writes++;
            Assert.Equal(0x02, report[0]);
            Assert.Equal(0x01, report[1]);
            if (FailWrite) throw new IOException("write completion lost");
        }
        public bool WaitForDisconnect(TimeSpan timeout) => throw new InvalidOperationException("Unexpected disconnect wait");
        public void Dispose()
        {
            CloseStarted.TrySetResult();
            CloseGate?.Wait();
            Closed.TrySetResult();
            if (FailClose) throw new IOException("close failed");
        }
    }

    [Fact]
    public void ConfirmedResetWritesOnceAndReportsReturningAdapter()
    {
        var old = new Backend();
        var next = new Backend(42);
        using var output = new StringWriter();
        using var error = new StringWriter();
        int rediscoveries = 0;
        int result = DeviceReset.Run(["-y"], TextReader.Null, output, error,
            _ => (HostSession.Open(old), "old"),
            (outcome, path, timeout) =>
            {
                rediscoveries++;
                Assert.True(outcome.Accepted);
                Assert.True(timeout > TimeSpan.Zero && timeout <= TimeSpan.FromSeconds(5));
                Assert.Equal("old", path);
                return (HostSession.Open(next), "new");
            });
        Assert.Equal(0, result);
        Assert.Equal(1, old.Writes);
        Assert.Equal(1, rediscoveries);
        Assert.Contains("System Reset complete", output.ToString());
        Assert.Contains("adapter: \"new\"", output.ToString());
        Assert.Contains("session_id: 42", output.ToString());
        Assert.Equal("", error.ToString());
    }

    [Fact]
    public void UnknownAcceptanceIsNotRetriedOrReportedAsSuccess()
    {
        var old = new Backend { FailWrite = true };
        using var output = new StringWriter();
        using var error = new StringWriter();
        int result = DeviceReset.Run(["-y"], TextReader.Null, output, error,
            _ => (HostSession.Open(old), "old"),
            (_, _, _) => throw new InvalidOperationException("unexpected rediscovery"));
        Assert.Equal(1, result);
        Assert.Equal(1, old.Writes);
        Assert.Contains("acceptance is unknown", error.ToString());
        Assert.Contains("Do not repeat", error.ToString());
        Assert.Equal("", output.ToString());
    }

    [Fact]
    public async Task BlockedCleanupConsumesReturnDeadlineWithoutRediscovery()
    {
        using var gate = new ManualResetEventSlim();
        var old = new Backend { CloseGate = gate };
        using var output = new StringWriter();
        using var error = new NotificationWriter();
        Task<int> run = Task.Run(() => DeviceReset.Run(["-y", "--timeout", "0.1"],
            TextReader.Null, output, error, _ => (HostSession.Open(old), "old"),
            (_, _, _) => throw new InvalidOperationException("unexpected rediscovery")));
        try
        {
            await error.Notified.Task.WaitAsync(TimeSpan.FromSeconds(5));
            Assert.False(run.IsCompleted);
            Assert.Equal(1, old.Writes);
            Assert.Contains("accepted but restart was not confirmed", error.ToString());
            Assert.Contains("manual intervention is required", error.ToString());
        }
        finally
        {
            gate.Set();
            await run.WaitAsync(TimeSpan.FromSeconds(5));
            await old.Closed.Task.WaitAsync(TimeSpan.FromSeconds(5));
        }
        Assert.Equal(1, await run);
    }

    [Fact]
    public async Task UnknownAcceptanceIsReportedBeforeBlockedCleanup()
    {
        using var gate = new ManualResetEventSlim();
        var old = new Backend { FailWrite = true, CloseGate = gate, FailClose = true };
        using var output = new StringWriter();
        using var error = new NotificationWriter();
        Task<int> run = Task.Run(() => DeviceReset.Run(["-y"], TextReader.Null, output, error,
            _ => (HostSession.Open(old), "old"),
            (_, _, _) => throw new InvalidOperationException("unexpected rediscovery")));
        try
        {
            await error.Notified.Task.WaitAsync(TimeSpan.FromSeconds(5));
            Assert.False(run.IsCompleted);
            Assert.Equal(1, old.Writes);
            Assert.Contains("acceptance is unknown", error.ToString());
            Assert.Contains("Do not repeat", error.ToString());
        }
        finally
        {
            gate.Set();
            await run.WaitAsync(TimeSpan.FromSeconds(5));
        }
        Assert.Equal(1, await run);
        Assert.Contains("close failed", error.ToString());
    }

    [Fact]
    public async Task DefaultReturnBudgetIsFiveSeconds()
    {
        using var gate = new ManualResetEventSlim();
        var old = new Backend { CloseGate = gate };
        using var output = new StringWriter();
        using var error = new NotificationWriter();
        var elapsed = Stopwatch.StartNew();
        Task<int> run = Task.Run(() => DeviceReset.Run(["-y"], TextReader.Null, output, error,
            _ => (HostSession.Open(old), "old"),
            (_, _, _) => throw new InvalidOperationException("unexpected rediscovery")));
        try
        {
            await error.Notified.Task.WaitAsync(TimeSpan.FromSeconds(8));
            elapsed.Stop();
            Assert.False(run.IsCompleted);
            Assert.InRange(elapsed.Elapsed.TotalSeconds, 4.5, 8);
            Assert.Contains("accepted but restart was not confirmed", error.ToString());
        }
        finally
        {
            gate.Set();
            await run.WaitAsync(TimeSpan.FromSeconds(5));
            await old.Closed.Task.WaitAsync(TimeSpan.FromSeconds(5));
        }
        Assert.Equal(1, await run);
    }

    [Fact]
    public void RediscoveryTimeoutDoesNotRetryReset()
    {
        var old = new Backend();
        using var output = new StringWriter();
        using var error = new StringWriter();
        int result = DeviceReset.Run(["-y"], TextReader.Null, output, error,
            _ => (HostSession.Open(old), "old"),
            (_, _, _) => throw new TimeoutException("no adapter returned"));
        Assert.Equal(1, result);
        Assert.Equal(1, old.Writes);
        Assert.Contains("accepted but restart was not confirmed", error.ToString());
        Assert.Contains("Do not repeat", error.ToString());
        Assert.Equal("", output.ToString());
    }

    [Fact]
    public void ReturningAdapterCloseFailurePreservesConfirmedReset()
    {
        var old = new Backend();
        var next = new Backend(42) { FailClose = true };
        using var output = new StringWriter();
        using var error = new StringWriter();
        int result = DeviceReset.Run(["-y"], TextReader.Null, output, error,
            _ => (HostSession.Open(old), "old"),
            (_, _, _) => (HostSession.Open(next), "new"));
        Assert.Equal(1, result);
        Assert.Contains("System Reset complete", output.ToString());
        Assert.Contains("reset was confirmed", error.ToString());
        Assert.Contains("close failed", error.ToString());
    }

    [Fact]
    public async Task ConfirmedResetIsReportedBeforeBlockedReturningClose()
    {
        using var gate = new ManualResetEventSlim();
        var old = new Backend();
        var next = new Backend(42) { CloseGate = gate };
        using var output = new NotificationWriter("System Reset complete");
        using var error = new StringWriter();
        Task<int> run = Task.Run(() => DeviceReset.Run(["-y"], TextReader.Null, output, error,
            _ => (HostSession.Open(old), "old"),
            (_, _, _) => (HostSession.Open(next), "new")));
        try
        {
            await output.Notified.Task.WaitAsync(TimeSpan.FromSeconds(5));
            await next.CloseStarted.Task.WaitAsync(TimeSpan.FromSeconds(5));
            Assert.False(run.IsCompleted);
        }
        finally
        {
            gate.Set();
            await run.WaitAsync(TimeSpan.FromSeconds(5));
        }
        Assert.Equal(0, await run);
        Assert.Equal("", error.ToString());
    }

    [Theory]
    [InlineData("--timeout", "0")]
    [InlineData("--timeout", "NaN")]
    [InlineData("--device", "")]
    public void InvalidOptionsDoNotOpenAdapter(string option, string value)
    {
        using var output = new StringWriter();
        using var error = new StringWriter();
        int result = DeviceReset.Run([option, value], TextReader.Null, output, error,
            _ => throw new InvalidOperationException("unexpected open"),
            (_, _, _) => throw new InvalidOperationException("unexpected rediscovery"));
        Assert.Equal(2, result);
    }

    [Fact]
    public void DeclinedConfirmationDoesNotOpenAdapter()
    {
        using var output = new StringWriter();
        using var error = new StringWriter();
        int result = DeviceReset.Run([], new StringReader("no"), output, error,
            _ => throw new InvalidOperationException("unexpected open"),
            (_, _, _) => throw new InvalidOperationException("unexpected rediscovery"));
        Assert.Equal(1, result);
        Assert.Contains("Aborted", error.ToString());
    }
}
