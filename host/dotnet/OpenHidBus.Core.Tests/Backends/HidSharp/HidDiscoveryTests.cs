// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using HidSharp;
using HidSharp.Reports;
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

    private sealed class FakeHidDevice(string path, string fileSystemName) : HidDevice
    {
        public override string DevicePath => path;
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
        var report = LinuxFeatureReader.ReadCounted(0x20, buffer =>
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
        Assert.Throws<OhbpFormatException>(() => LinuxFeatureReader.ReadCounted(1, _ => length));
    }

    [Fact]
    public void CountedFeatureReadRejectsWrongIdAndPropagatesIoFailure()
    {
        Assert.Throws<OhbpFormatException>(() => LinuxFeatureReader.ReadCounted(1, buffer =>
        {
            buffer[0] = 2;
            return 64;
        }));
        var error = Assert.Throws<IOException>(() =>
            LinuxFeatureReader.ReadCounted(1, _ => throw new IOException("native read failed")));
        Assert.Equal("native read failed", error.Message);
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
