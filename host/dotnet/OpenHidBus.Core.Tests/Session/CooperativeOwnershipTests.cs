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
        internal Action? OnValidate;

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
        public void ValidateDeclaredReports(DeviceIdentity identity) => OnValidate?.Invoke();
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

    [Fact]
    public void FencedGuardCanBeInspectedAcrossInvocationsWithoutClearingQuarantine()
    {
        using var file = new GuardFile();
        using (CooperativeOwnership.Initialize(file.Path, Assured)) { }
        using (var quarantined = QuarantinedOwnership.Acquire(file.Path))
        {
            using (var inspection = quarantined.OpenInformation(new Reader()))
            {
                Assert.Equal(SystemResetStatus.Ready, inspection.ReadSystemStatus());
                Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(file.Path));
                Assert.Throws<InvalidOperationException>(() =>
                    quarantined.Recover(new ResetRecoveryAssurance(Assured, true)));
                Assert.Throws<InvalidOperationException>(() =>
                    inspection.Complete(new ResetRecoveryAssurance(Assured, false)));
            }
            using (var inspection = quarantined.OpenInformation(new Reader()))
                Assert.Equal(SystemResetStatus.Ready, inspection.ReadSystemStatus());
        }
        Assert.Throws<InvalidOperationException>(() => CooperativeOwnership.Acquire(file.Path));
    }

    [Fact]
    public void QuarantinedGuardTransfersOnlyAfterExplicitRecoveryAssurance()
    {
        using var file = new GuardFile();
        using (CooperativeOwnership.Initialize(file.Path, Assured)) { }
        using var quarantined = QuarantinedOwnership.Acquire(file.Path);
        using (quarantined.OpenInformation(new Reader())) { }
        Assert.Throws<InvalidOperationException>(() =>
            quarantined.Recover(new ResetRecoveryAssurance(Assured, false)));
        Assert.Throws<InvalidOperationException>(() =>
            quarantined.Recover(new ResetRecoveryAssurance(Assured with { NoUnresolvedReset = false }, true)));
        using var guard = quarantined.Recover(new ResetRecoveryAssurance(Assured, true));
        using (HostSession.Open(new Reader(), guard)) { }
        guard.Release(Assured);
        using var clean = CooperativeOwnership.Acquire(file.Path);
        clean.Release(Assured);
    }

    [Fact]
    public void QuarantinedReaderFactoryHoldsReservationAndCanRetryAfterFailure()
    {
        using var file = new GuardFile();
        using (CooperativeOwnership.Initialize(file.Path, Assured)) { }
        using var quarantined = QuarantinedOwnership.Acquire(file.Path);
        Assert.Throws<IOException>(() => quarantined.OpenInformation((Func<IFeatureReportReader>)(() =>
        {
            Assert.Throws<InvalidOperationException>(() =>
                quarantined.Recover(new ResetRecoveryAssurance(Assured, true)));
            throw new IOException("open failed");
        })));
        using var inspection = quarantined.OpenInformation(() => new Reader());
        Assert.Equal(SystemResetStatus.Ready, inspection.ReadSystemStatus());
    }

    [Fact]
    public void QuarantinedAcquisitionRejectsCleanOrInvalidGuard()
    {
        using var file = new GuardFile();
        using (var guard = CooperativeOwnership.Initialize(file.Path, Assured)) guard.Release(Assured);
        Assert.Throws<InvalidOperationException>(() => QuarantinedOwnership.Acquire(file.Path));
        File.WriteAllText(file.Path, "invalid");
        Assert.Throws<InvalidDataException>(() => QuarantinedOwnership.Acquire(file.Path));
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
    public void HandoverKeepsGuardFencedAndRequiresOneAuthorizationPerSession()
    {
        using var file = new GuardFile();
        using var guard = CooperativeOwnership.Initialize(file.Path, Assured);
        Assert.Throws<InvalidOperationException>(() => guard.AuthorizeHandover(Assured));
        using (HostSession.Open(new Reader(), guard))
            Assert.Throws<InvalidOperationException>(() => guard.AuthorizeHandover(Assured));

        guard.AuthorizeHandover(Assured);
        Assert.Throws<InvalidOperationException>(() => guard.AuthorizeHandover(Assured));
        Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(file.Path));
        using (HostSession.Open(new Reader(), guard))
            Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(file.Path));

        Assert.Throws<InvalidOperationException>(() => HostSession.Open(new Reader(), guard));
        guard.Dispose();
        Assert.Throws<InvalidOperationException>(() => CooperativeOwnership.Acquire(file.Path));
    }

    [Theory]
    [InlineData(false, true, true, true)]
    [InlineData(true, false, true, true)]
    [InlineData(true, true, false, true)]
    [InlineData(true, true, true, false)]
    public void HandoverRequiresEverySafetyAssurance(bool operations, bool reset,
        bool selects, bool oldTraffic)
    {
        using var file = new GuardFile();
        using var guard = CooperativeOwnership.Initialize(file.Path, Assured);
        using (HostSession.Open(new Reader(), guard)) { }
        Assert.Throws<InvalidOperationException>(() =>
            guard.AuthorizeHandover(new CooperativeOwnershipAssurance(operations, reset, selects, oldTraffic)));
        Assert.Throws<InvalidOperationException>(() => HostSession.Open(new Reader(), guard));
        guard.AuthorizeHandover(Assured);
        using var next = HostSession.Open(new Reader(), guard);
    }

    [Fact]
    public void FailedHandoverOpenConsumesAuthorizationAndRetainsQuarantine()
    {
        using var file = new GuardFile();
        using var guard = CooperativeOwnership.Initialize(file.Path, Assured);
        using (HostSession.Open(new Reader(), guard)) { }
        guard.AuthorizeHandover(Assured);
        var invalid = new Reader();
        invalid.InvalidateIdentity();
        Assert.Throws<OhbpFormatException>(() => HostSession.Open(invalid, guard));
        Assert.True(invalid.Disposed);
        Assert.Throws<InvalidOperationException>(() => HostSession.Open(new Reader(), guard));
        Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(file.Path));
        guard.AuthorizeHandover(Assured);
        using var next = HostSession.Open(new Reader(), guard);
    }

    [Fact]
    public void DiscoveryReservationRetainsLockUntilOutstandingReaderDetaches()
    {
        using var file = new GuardFile();
        using var guard = CooperativeOwnership.Initialize(file.Path, Assured);
        using (HostSession.Open(new Reader(), guard)) { }
        using var reservation = guard.ReserveHandover(Assured);
        reservation.Attach();
        Assert.Throws<InvalidOperationException>(() => reservation.Attach());
        guard.Dispose();
        reservation.Dispose();
        Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(file.Path));
        guard.Detach();
        Assert.Throws<InvalidOperationException>(() => CooperativeOwnership.Acquire(file.Path));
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
            Assert.Throws<InvalidOperationException>(() => guard.AuthorizeHandover(Assured));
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
    public async Task TimedOutOpenValidationRetainsGuardUntilCleanup()
    {
        using var file = new GuardFile();
        using var guard = CooperativeOwnership.Initialize(file.Path, Assured);
        using var release = new ManualResetEventSlim();
        using var entered = new ManualResetEventSlim();
        var reader = new Reader { OnValidate = () => { entered.Set(); release.Wait(); } };
        var open = Task.Run(() => Record.Exception(() =>
        {
            using var session = HostSession.Open(reader, guard);
        }));
        try
        {
            Assert.True(entered.Wait(TimeSpan.FromSeconds(2)));
            var error = Assert.IsType<ManagementCallTimeoutException>(
                await open.WaitAsync(TimeSpan.FromSeconds(5)));
            Assert.NotNull(error.CleanupCompletion);
            guard.Dispose();
            Assert.False(reader.Disposed);
            Assert.Throws<IOException>(() => CooperativeOwnership.Acquire(file.Path));
            release.Set();
            await error.CleanupCompletion.WaitAsync(TimeSpan.FromSeconds(2));
            Assert.True(reader.Disposed);
            Assert.Throws<InvalidOperationException>(() => CooperativeOwnership.Acquire(file.Path));
        }
        finally { release.Set(); }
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
