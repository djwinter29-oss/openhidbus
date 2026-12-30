// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Diagnostics;
using System.Text.Json;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public sealed class CooperativeOwnershipTests
{
    private static readonly CooperativeOwnershipAssurance Assured = new(true, true, true, true);

    private sealed class GuardFile : IDisposable
    {
        private readonly string _directory = System.IO.Path.Combine(System.IO.Path.GetTempPath(),
            "openhidbus-" + Guid.NewGuid().ToString("N"));
        internal string Path => System.IO.Path.Combine(_directory, "guard");

        internal GuardFile() => Directory.CreateDirectory(_directory);
        public void Dispose()
        {
            File.Delete(Path);
            Directory.Delete(_directory);
        }
    }

    private sealed class Reader : IFeatureReportReader
    {
        private readonly Dictionary<byte, byte[]> _reports;
        internal bool Disposed;
        internal TaskCompletionSource DisposedSignal = new(TaskCreationOptions.RunContinuationsAsynchronously);

        internal Reader()
        {
            string path = System.IO.Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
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
        }

        public byte[] ReadFeatureReport(byte reportId) => _reports[reportId].ToArray();
        public void ValidateDeclaredReports(DeviceIdentity identity) { }
        internal void InvalidateIdentity() => _reports[1][1] = 0;
        public void Dispose()
        {
            Disposed = true;
            DisposedSignal.TrySetResult();
        }
    }

    private sealed class BlockingInspector(ManualResetEventSlim release) : IUsbMetadataInspector
    {
        public UsbMetadataObservation Inspect(IFeatureReportReader reader)
        {
            release.Wait();
            return new(UsbMetadataStatus.Unavailable, null, null);
        }
    }

    [Fact]
    public void GuardRetainsQuarantineUntilExplicitRecoveryOrCleanRelease()
    {
        using var file = new GuardFile();
        using (var guard = CooperativeOwnership.Initialize(file.Path, Assured))
        {
            Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(file.Path));
            using var session = HostSession.Open(new Reader(), guard);
            Assert.Throws<InvalidOperationException>(() => guard.Release(Assured));
            guard.Dispose();
            Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(file.Path));
        }
        Assert.Throws<InvalidOperationException>(() => CooperativeOwnership.Acquire(file.Path));
        using (var recovered = CooperativeOwnership.Recover(file.Path, Assured))
            recovered.Release(Assured);
        using var acquired = CooperativeOwnership.Acquire(file.Path);
        acquired.Release(Assured);
    }

    [Fact]
    public void AttachmentFailureDisposesReaderWithoutReleasingTheExistingOwner()
    {
        using var file = new GuardFile();
        using var guard = CooperativeOwnership.Initialize(file.Path, Assured);
        using var session = HostSession.Open(new Reader(), guard);
        var second = new Reader();
        Assert.Throws<InvalidOperationException>(() => HostSession.Open(second, guard));
        Assert.True(second.Disposed);
        Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(file.Path));
    }

    [Fact]
    public void InvalidStateAndIncompleteAssurancesFailClosed()
    {
        using var file = new GuardFile();
        Assert.Throws<InvalidOperationException>(() =>
            CooperativeOwnership.Initialize(file.Path, Assured with { NoPriorHostTrafficCanArrive = false }));
        File.WriteAllText(file.Path, "invalid");
        Assert.Throws<InvalidDataException>(() => CooperativeOwnership.Acquire(file.Path));
        Assert.Throws<InvalidDataException>(() => CooperativeOwnership.Recover(file.Path, Assured));
    }

    [Theory]
    [InlineData(false, true, true, true)]
    [InlineData(true, false, true, true)]
    [InlineData(true, true, false, true)]
    [InlineData(true, true, true, false)]
    public void CleanReleaseRequiresEverySafetyAssurance(bool operations, bool reset,
        bool selects, bool oldTraffic)
    {
        using var file = new GuardFile();
        using var guard = CooperativeOwnership.Initialize(file.Path, Assured);
        Assert.Throws<InvalidOperationException>(() =>
            guard.Release(new CooperativeOwnershipAssurance(operations, reset, selects, oldTraffic)));
        Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(file.Path));
    }

    [Fact]
    public void GuardCannotBeReusedForAnotherSessionWithoutAnExplicitBoundary()
    {
        using var file = new GuardFile();
        using var guard = CooperativeOwnership.Initialize(file.Path, Assured);
        using (HostSession.Open(new Reader(), guard)) { }
        var next = new Reader();
        Assert.Throws<InvalidOperationException>(() => HostSession.Open(next, guard));
        Assert.True(next.Disposed);
        guard.Release(Assured);
        using var reacquired = CooperativeOwnership.Acquire(file.Path);
        using var session = HostSession.Open(new Reader(), reacquired);
    }

    [Fact]
    public void FailedSessionOpenDetachesReaderButDoesNotClearQuarantine()
    {
        using var file = new GuardFile();
        using (var guard = CooperativeOwnership.Initialize(file.Path, Assured))
        {
            var reader = new Reader();
            reader.InvalidateIdentity();
            Assert.Throws<OpenHidBus.Protocol.OhbpFormatException>(() => HostSession.Open(reader, guard));
            Assert.True(reader.Disposed);
        }
        Assert.Throws<InvalidOperationException>(() => CooperativeOwnership.Acquire(file.Path));
    }

    [Fact]
    public async Task TimedOutManagementCallRetainsOwnershipUntilReaderDisposal()
    {
        using var file = new GuardFile();
        using var guard = CooperativeOwnership.Initialize(file.Path, Assured);
        var reader = new Reader();
        using var session = HostSession.Open(reader, guard);
        using var release = new ManualResetEventSlim();
        try
        {
            Assert.Throws<ManagementCallTimeoutException>(() =>
                session.EnableUsbMetadataInspection(new BlockingInspector(release), false));
            session.Dispose();
            Assert.Throws<InvalidOperationException>(() => guard.Release(Assured));
            Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(file.Path));
        }
        finally { release.Set(); }
        await reader.DisposedSignal.Task.WaitAsync(TimeSpan.FromSeconds(2));
        Assert.True(SpinWait.SpinUntil(() =>
        {
            try { guard.Release(Assured); return true; }
            catch (InvalidOperationException) { return false; }
        }, TimeSpan.FromSeconds(2)));
    }

    [Fact]
    public void LinuxFileLockExcludesAnIndependentProcess()
    {
        if (!OperatingSystem.IsLinux()) return;
        using var file = new GuardFile();
        using var guard = CooperativeOwnership.Initialize(file.Path, Assured);
        int TryLock()
        {
            var start = new ProcessStartInfo("flock") { UseShellExecute = false };
            start.ArgumentList.Add("-n");
            start.ArgumentList.Add(file.Path);
            start.ArgumentList.Add("true");
            using var process = Process.Start(start)!;
            if (!process.WaitForExit(5000))
            {
                process.Kill();
                process.WaitForExit();
                throw new TimeoutException("Independent lock process did not exit");
            }
            return process.ExitCode;
        }
        Assert.NotEqual(0, TryLock());
        guard.Release(Assured);
        Assert.Equal(0, TryLock());
    }
}
