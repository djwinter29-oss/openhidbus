// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using HidSharp;
using HidSharp.Reports;
using OpenHidBus.Host;
using OpenHidBus.HidSharp;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public class HidDiscoveryTests
{
    private const string Descriptor =
        "064fff0a4248a101150026ff00750885010904953fb102" +
        "85020907953fb10285200905953fb10285210902953f9102" +
        "0903953f8102c0";
    private static readonly string FullDescriptor = Descriptor[..^2] +
        "85400906953fb10285410902953f91020903953f8102c0";

    [Fact]
    public void FindsTheOhbpApplicationCollectionAndIdentityReport()
    {
        Assert.True(HidDiscovery.IsCandidate(new ReportDescriptor(Convert.FromHexString(Descriptor))));
    }

    [Fact]
    public void SelectedPathSkipsUnrelatedDescriptorFailures()
    {
        var inaccessible = new FakeHidDevice("other", "/dev/hidraw1");
        var selected = new FakeHidDevice("selected", "/dev/hidraw2");
        HidDevice[] devices = [inaccessible, selected];
        ReportDescriptor Read(HidDevice device) => device == inaccessible
            ? throw new UnauthorizedAccessException("access denied")
            : new ReportDescriptor(Convert.FromHexString(Descriptor));

        Assert.Equal([selected], HidDiscovery.Candidates(devices, "selected", Read));
        if (OperatingSystem.IsLinux())
            Assert.Equal([selected], HidDiscovery.Candidates(devices, "/dev/hidraw2", Read));
        Assert.Throws<IOException>(() => HidDiscovery.Candidates(devices, null, Read));
        Assert.Throws<IOException>(() => HidDiscovery.Candidates(devices, "other", Read));
    }

    [Fact]
    public void SelectedPathStillRequiresMatchingDescriptor()
    {
        var selected = new FakeHidDevice("selected", "/dev/hidraw2");
        Assert.Empty(HidDiscovery.Candidates([selected], "selected", _ =>
            new ReportDescriptor(Convert.FromHexString("064fff0a4348a101150026ff00750885010904953fb102c0"))));
    }

    [Fact]
    public void ExpiredDescriptorReadDoesNotInspectAnotherDevice()
    {
        var first = new FakeHidDevice("first", "/dev/hidraw1");
        var second = new FakeHidDevice("second", "/dev/hidraw2");
        bool expired = false;
        var inspected = new List<HidDevice>();
        Assert.Throws<TimeoutException>(() => HidDiscovery.Candidates([first, second], null, device =>
        {
            inspected.Add(device);
            expired = true;
            return new ReportDescriptor(Convert.FromHexString(Descriptor));
        }, () =>
        {
            if (expired) throw new TimeoutException("discovery expired");
        }));
        Assert.Equal([first], inspected);
    }

    [Fact]
    public async Task BlockedCandidateDiscoveryTimesOutAndDiscardsLateResult()
    {
        var first = new FakeHidDevice("first", "/dev/hidraw1");
        var second = new FakeHidDevice("second", "/dev/hidraw2");
        var inspected = new List<HidDevice>();
        using var release = new ManualResetEventSlim();
        using var entered = new ManualResetEventSlim();
        try
        {
            var error = Assert.Throws<ManagementCallTimeoutException>(() =>
                HidDiscovery.Discover(check => HidDiscovery.Candidates([first, second], null, device =>
                {
                    inspected.Add(device);
                    entered.Set();
                    release.Wait();
                    return new ReportDescriptor(Convert.FromHexString(Descriptor));
                }, check), TimeSpan.FromMilliseconds(200)));
            Assert.True(entered.IsSet);
            Assert.NotNull(error.CallCompletion);
            Assert.NotNull(error.CleanupCompletion);
            Assert.IsNotAssignableFrom<Task<IReadOnlyList<HidDevice>>>(error.CallCompletion);
            Assert.False(error.CleanupCompletion.IsCompleted);
            release.Set();
            await Assert.ThrowsAsync<TimeoutException>(async () =>
                await error.CallCompletion.WaitAsync(TimeSpan.FromSeconds(5)));
            await Assert.ThrowsAsync<TimeoutException>(async () =>
                await error.CleanupCompletion.WaitAsync(TimeSpan.FromSeconds(5)));
            Assert.Equal([first], inspected);
        }
        finally { release.Set(); }
    }

    [Fact]
    public async Task BlockedCandidateWorkersHaveBoundedCapacity()
    {
        using var release = new ManualResetEventSlim();
        var pending = new List<ManagementCallTimeoutException>();
        try
        {
            for (int i = 0; i < 4; i++)
            {
                using var entered = new ManualResetEventSlim();
                var error = Assert.Throws<ManagementCallTimeoutException>(() =>
                    HidDiscovery.Discover(_ =>
                    {
                        entered.Set();
                        release.Wait();
                        return [];
                    }, TimeSpan.FromMilliseconds(200)));
                pending.Add(error);
                Assert.True(entered.IsSet);
            }
            var exhausted = Assert.Throws<InvalidOperationException>(() =>
                HidDiscovery.Discover(_ => [], TimeSpan.FromSeconds(1)));
            Assert.Contains("capacity", exhausted.Message);
        }
        finally { release.Set(); }
        foreach (var error in pending)
        {
            Assert.NotNull(error.CallCompletion);
            Assert.NotNull(error.CleanupCompletion);
            await Assert.ThrowsAsync<TimeoutException>(async () =>
                await error.CallCompletion.WaitAsync(TimeSpan.FromSeconds(5)));
            await Assert.ThrowsAsync<TimeoutException>(async () =>
                await error.CleanupCompletion.WaitAsync(TimeSpan.FromSeconds(5)));
        }
        Assert.Empty(HidDiscovery.Discover(_ => [], TimeSpan.FromSeconds(1)));
    }

    [Fact]
    public async Task CandidatePathAccessIsIncludedInDiscoveryDeadline()
    {
        using var release = new ManualResetEventSlim();
        using var entered = new ManualResetEventSlim();
        var device = new FakeHidDevice("selected", "/dev/hidraw2", () =>
        {
            entered.Set();
            release.Wait();
            return "selected";
        });
        try
        {
            var error = Assert.Throws<HidDiscoveryTimeoutException>(() =>
                HidDiscovery.CandidatePaths(_ => [device], TimeSpan.FromMilliseconds(200)));
            Assert.True(entered.IsSet);
            Assert.False(error.Completion.IsCompleted);
            release.Set();
            await Assert.ThrowsAsync<TimeoutException>(async () =>
                await error.Completion.WaitAsync(TimeSpan.FromSeconds(5)));
        }
        finally { release.Set(); }
    }

    [Fact]
    public async Task OpenDeadlineDiscardsLateResultAndReportsCleanupFailure()
    {
        using var release = new ManualResetEventSlim();
        using var entered = new ManualResetEventSlim();
        bool disposed = false;
        try
        {
            var error = Assert.Throws<HidDiscoveryTimeoutException>(() =>
                HidDiscovery.RunOpen(_ =>
                {
                    entered.Set();
                    release.Wait();
                    return new object();
                }, _ =>
                {
                    disposed = true;
                    throw new IOException("late cleanup failed");
                }, TimeSpan.FromMilliseconds(200)));
            Assert.True(entered.IsSet);
            Assert.False(error.Completion.IsCompleted);
            release.Set();
            var failure = await Assert.ThrowsAsync<IOException>(async () =>
                await error.Completion.WaitAsync(TimeSpan.FromSeconds(5)));
            Assert.Equal("late cleanup failed", failure.Message);
            Assert.True(disposed);
        }
        finally { release.Set(); }
    }

    [Fact]
    public async Task SelectionAndOpenShareOneDeadline()
    {
        using var release = new ManualResetEventSlim();
        using var entered = new ManualResetEventSlim();
        var started = System.Diagnostics.Stopwatch.StartNew();
        try
        {
            var error = Assert.Throws<HidDiscoveryTimeoutException>(() =>
                HidDiscovery.RunOpen(deadline =>
                {
                    Thread.Sleep(150);
                    HidDiscovery.CheckDeadline(deadline);
                    entered.Set();
                    release.Wait();
                    HidDiscovery.CheckDeadline(deadline);
                    return new object();
                }, _ => { }, TimeSpan.FromMilliseconds(300)));
            Assert.True(entered.IsSet);
            Assert.InRange(started.ElapsedMilliseconds, 200, 1500);
            release.Set();
            await Assert.ThrowsAsync<TimeoutException>(async () =>
                await error.Completion.WaitAsync(TimeSpan.FromSeconds(5)));
        }
        finally { release.Set(); }
    }

    [Fact]
    public async Task OpenReportsTimeoutBeforeBlockedCleanup()
    {
        using var release = new ManualResetEventSlim();
        using var entered = new ManualResetEventSlim();
        try
        {
            var error = Assert.Throws<HidDiscoveryTimeoutException>(() =>
                HidDiscovery.RunOpen<object>(_ =>
                {
                    try { throw new IOException("open failed"); }
                    finally
                    {
                        entered.Set();
                        release.Wait();
                    }
                }, _ => { }, TimeSpan.FromMilliseconds(200)));
            Assert.True(entered.IsSet);
            Assert.False(error.Completion.IsCompleted);
            release.Set();
            var failure = await Assert.ThrowsAsync<IOException>(async () =>
                await error.Completion.WaitAsync(TimeSpan.FromSeconds(5)));
            Assert.Equal("open failed", failure.Message);
        }
        finally { release.Set(); }
    }

    [Fact]
    public async Task OpenWorkersStayReservedUntilLateCleanupFinishes()
    {
        using var release = new ManualResetEventSlim();
        var pending = new List<HidDiscoveryTimeoutException>();
        try
        {
            for (int i = 0; i < 4; i++)
                pending.Add(Assert.Throws<HidDiscoveryTimeoutException>(() =>
                    HidDiscovery.RunOpen(_ =>
                    {
                        release.Wait();
                        return new object();
                    }, _ => { }, TimeSpan.FromMilliseconds(100))));
            var error = Assert.Throws<InvalidOperationException>(() =>
                HidDiscovery.RunOpen(_ => new object(), _ => { }, TimeSpan.FromSeconds(1)));
            Assert.Contains("capacity", error.Message);
        }
        finally { release.Set(); }
        foreach (var error in pending)
            await error.Completion.WaitAsync(TimeSpan.FromSeconds(5));
    }

    [Fact]
    public async Task DefaultOpenDeadlineIsTenSeconds()
    {
        using var release = new ManualResetEventSlim();
        using var entered = new ManualResetEventSlim();
        var started = System.Diagnostics.Stopwatch.StartNew();
        try
        {
            var error = Assert.Throws<HidDiscoveryTimeoutException>(() =>
                HidDiscovery.RunOpen(_ =>
                {
                    entered.Set();
                    release.Wait();
                    return new object();
                }, _ => { }));
            Assert.True(entered.IsSet);
            Assert.InRange(started.Elapsed.TotalSeconds, 9, 15);
            Assert.False(error.Completion.IsCompleted);
            release.Set();
            await error.Completion.WaitAsync(TimeSpan.FromSeconds(5));
        }
        finally { release.Set(); }
    }

    private sealed class FakeHidDevice(string path, string fileSystemName, Func<string>? getPath = null) : HidDevice
    {
        public override string DevicePath => getPath is null ? path : getPath();
        public override string GetFileSystemName() => fileSystemName;
        public override int ProductID => 0;
        public override int ReleaseNumberBcd => 0;
        public override int VendorID => 0;
        public override int GetMaxInputReportLength() => 0;
        public override int GetMaxOutputReportLength() => 0;
        public override int GetMaxFeatureReportLength() => 0;
        protected override DeviceStream OpenDeviceDirectly(OpenConfiguration openConfig) =>
            throw new NotSupportedException();
    }

    [Theory]
    [InlineData("064fff0a4348a101150026ff00750885010904953fb102c0")]
    [InlineData("064fff0a4248a101150026ff00750885030904953fb102c0")]
    [InlineData("064fff0a4248a101150026ff00750885010904953eb102c0")]
    [InlineData("064fff0a4248a101150026ff00750885010905953fb102c0")]
    [InlineData("064fff0a4248a101150026ff00750885010904973f000020b102c0")]
    public void RejectsWrongUsageReportIdOrLength(string descriptor)
    {
        Assert.False(HidDiscovery.IsCandidate(new ReportDescriptor(Convert.FromHexString(descriptor))));
    }

    [Fact]
    public void CountedFeatureReadRequestsAndValidatesCanonicalReport()
    {
        var report = FeatureReportReader.ReadCounted(0x20, buffer =>
        {
            Assert.Equal(0x20, buffer[0]);
            buffer[1] = 0x7f;
            return 64;
        });
        Assert.Equal(0x20, report[0]);
        Assert.Equal(0x7f, report[1]);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(63)]
    [InlineData(65)]
    public void CountedFeatureReadRejectsWrongLength(int length)
    {
        Assert.Throws<OhbpFormatException>(() => FeatureReportReader.ReadCounted(1, _ => length));
    }

    [Fact]
    public void CountedFeatureReadRejectsWrongIdAndPropagatesIoFailure()
    {
        Assert.Throws<OhbpFormatException>(() => FeatureReportReader.ReadCounted(1, buffer =>
        {
            buffer[0] = 2;
            return 64;
        }));
        var error = Assert.Throws<IOException>(() =>
            FeatureReportReader.ReadCounted(1, _ => throw new IOException("native read failed")));
        Assert.Equal("native read failed", error.Message);
    }

    [Fact]
    public void MacFeatureReaderValidatesActualLengthAndOwnsItsHandle()
    {
        int length = 64;
        int closes = 0;
        var descriptor = new ReportDescriptor(Convert.FromHexString(Descriptor));
        var reader = new MacFeatureReader(descriptor, report =>
        {
            Assert.Equal(0x20, report[0]);
            report[1] = 0x7f;
            return length;
        }, () => closes++);

        Assert.Equal(0x7f, reader.ReadFeatureReport(0x20)[1]);
        length = 63;
        Assert.Throws<OhbpFormatException>(() => reader.ReadFeatureReport(0x20));
        reader.Dispose();
        reader.Dispose();
        Assert.Equal(1, closes);
        Assert.Throws<ObjectDisposedException>(() => reader.ReadFeatureReport(0x20));
    }

    [Fact]
    public void MacFeatureReaderRejectsMissingNativeRegistryEntry()
    {
        if (!OperatingSystem.IsMacOS()) return;
        var device = new FakeHidDevice("IOService:/openhidbus-nonexistent-entry", "");
        Assert.Throws<IOException>(() => MacFeatureReader.Open(device));
    }

    [Fact]
    public void MacFeatureReaderPropagatesNativeReadAndCleanupFailures()
    {
        int closes = 0;
        var reader = new MacFeatureReader(new ReportDescriptor(Convert.FromHexString(Descriptor)),
            _ => throw new IOException("Feature read failed"),
            () => { closes++; throw new IOException("Feature close failed"); });
        Assert.Equal("Feature read failed", Assert.Throws<IOException>(() => reader.ReadFeatureReport(1)).Message);
        Assert.Equal("Feature close failed", Assert.Throws<IOException>(() => reader.Dispose()).Message);
        reader.Dispose();
        Assert.Equal(1, closes);
    }

    [Fact]
    public void WindowsFeatureDiscoveryDoesNotAssumeAnUnreportedLength()
    {
        if (!OperatingSystem.IsWindows()) return;
        var device = new FakeHidDevice("candidate", "");
        Assert.Throws<PlatformNotSupportedException>(() => FeatureReportReader.Open(device));
    }

    [Fact]
    public void NativeIoctlErrorsAreSurfaced()
    {
        if (!OperatingSystem.IsLinux()) return;
        using var handle = File.OpenHandle("/dev/null", FileMode.Open, FileAccess.Read);
        using var reader = new LinuxFeatureReader(handle, new ReportDescriptor(Convert.FromHexString(Descriptor)));
        Assert.Throws<IOException>(() => reader.ReadFeatureReport(1));
    }

    private static DeviceIdentity Identity() => new(42, null, null, null, 1, 1);

    [Fact]
    public void DeclaredReportsMatchIdentityAndUsages()
    {
        HidDiscovery.ValidateDescriptor(new ReportDescriptor(Convert.FromHexString(FullDescriptor)), Identity());
    }

    [Theory]
    [InlineData("85020907", "85020908")]
    [InlineData("85200905", "85200906")]
    [InlineData("85210902", "85210903")]
    [InlineData("85010904953f", "85010904953e")]
    [InlineData("85010904953fb102", "85010904973f000020b102")]
    [InlineData("85200905953fb102", "85200905953f9102")]
    public void DeclaredReportsRejectWrongUsageOrSize(string original, string replacement)
    {
        var descriptor = new ReportDescriptor(Convert.FromHexString(FullDescriptor.Replace(original, replacement)));
        Assert.Throws<OhbpFormatException>(() => HidDiscovery.ValidateDescriptor(descriptor, Identity()));
    }

    [Fact]
    public void DeclaredReportsRejectDataOutsideApplicationCollection()
    {
        string invalid = FullDescriptor.Replace("85010904953fb102", "85010904953eb102")
            + "850109049501b102";
        var descriptor = new ReportDescriptor(Convert.FromHexString(invalid));
        Assert.Throws<OhbpFormatException>(() => HidDiscovery.ValidateDescriptor(descriptor, Identity()));
    }

    [Fact]
    public void DeclaredReportsRejectNestedApplicationCollection()
    {
        string invalid = FullDescriptor[..^2] + "0901a101c0c0";
        var descriptor = new ReportDescriptor(Convert.FromHexString(invalid));
        Assert.Throws<OhbpFormatException>(() => HidDiscovery.ValidateDescriptor(descriptor, Identity()));
    }

    [Fact]
    public void DeclaredReportsRejectWrongCountsAndReservedIds()
    {
        var descriptor = new ReportDescriptor(Convert.FromHexString(FullDescriptor));
        Assert.Throws<OhbpFormatException>(() => HidDiscovery.ValidateDescriptor(descriptor, Identity() with { I2cCount = 2 }));
        string extra = FullDescriptor[..^2] + "85600904953fb102c0";
        descriptor = new ReportDescriptor(Convert.FromHexString(extra));
        Assert.Throws<OhbpFormatException>(() => HidDiscovery.ValidateDescriptor(descriptor, Identity()));
    }
}
