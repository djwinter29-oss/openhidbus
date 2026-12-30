// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using HidSharp;
using HidSharp.Reports;
using HidSharp.Reports.Encodings;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.HidSharp;

/// <summary>Read-only candidate discovery through HidSharp.</summary>
public static class HidDiscovery
{
    public static IReadOnlyList<HidDevice> Candidates() => Candidates(null);

    /// <summary>Discover candidates, optionally inspecting only the selected HID path.</summary>
    public static IReadOnlyList<HidDevice> Candidates(string? devicePath) =>
        Candidates(DeviceList.Local.GetHidDevices(), devicePath, device => device.GetReportDescriptor());

    internal static IReadOnlyList<HidDevice> Candidates(IEnumerable<HidDevice> devices, string? devicePath,
        Func<HidDevice, ReportDescriptor> readDescriptor)
    {
        var candidates = new List<HidDevice>();
        foreach (HidDevice device in devices)
        {
            if (devicePath is not null && device.DevicePath != devicePath
                && !(OperatingSystem.IsLinux() && devicePath.StartsWith("/dev/", StringComparison.Ordinal)
                    && device.GetFileSystemName() == devicePath)) continue;
            ReportDescriptor descriptor;
            try { descriptor = readDescriptor(device); }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or NotSupportedException)
            {
                throw new IOException(devicePath is null
                    ? "Cannot inspect a HID report descriptor; discovery is incomplete"
                    : "Cannot inspect the selected HID report descriptor", error);
            }
            if (IsCandidate(descriptor)) candidates.Add(device);
        }
        return candidates.AsReadOnly();
    }

    public static bool IsCandidate(ReportDescriptor descriptor)
    {
        ArgumentNullException.ThrowIfNull(descriptor);
        return descriptor.DeviceItems.Any(item =>
            item.CollectionType == CollectionType.Application
            && item.Usages.GetAllValues().Contains(0xff4f4842u)
            && item.FeatureReports.Any(report => report.ReportID == 1
                && HasReportSize(report) && report.Length == 64
                && report.GetAllUsages().Any()
                && report.GetAllUsages().All(usage => usage == 0xff4f0004)));
    }

    /// <summary>Validate report declarations against a parsed Device Identity.</summary>
    public static void ValidateDescriptor(ReportDescriptor descriptor, DeviceIdentity identity)
    {
        ArgumentNullException.ThrowIfNull(descriptor);
        ArgumentNullException.ThrowIfNull(identity);
        if (descriptor.DeviceItems.Count != 1
            || descriptor.DeviceItems[0].CollectionType != CollectionType.Application
            || !descriptor.DeviceItems[0].Usages.GetAllValues().SequenceEqual([0xff4f4842u])
            || HasNestedApplication(descriptor.DeviceItems[0]))
            throw new OhbpFormatException("Invalid OHBP application collection");

        var expected = new Dictionary<(ReportType Type, byte Id), uint>
        {
            [(ReportType.Feature, 0x01)] = 0xff4f0004,
            [(ReportType.Feature, 0x02)] = 0xff4f0007
        };
        for (int channel = 0; channel < identity.I2cCount; channel++)
        {
            expected.Add((ReportType.Feature, identity.I2cInfoReportId(channel)), 0xff4f0005);
            expected.Add((ReportType.Output, identity.I2cDataReportId(channel)), 0xff4f0002);
            expected.Add((ReportType.Input, identity.I2cDataReportId(channel)), 0xff4f0003);
        }
        for (int channel = 0; channel < identity.SpiCount; channel++)
        {
            expected.Add((ReportType.Feature, identity.SpiInfoReportId(channel)), 0xff4f0006);
            expected.Add((ReportType.Output, identity.SpiDataReportId(channel)), 0xff4f0002);
            expected.Add((ReportType.Input, identity.SpiDataReportId(channel)), 0xff4f0003);
        }
        if (descriptor.Reports.Count != expected.Count)
            throw new OhbpFormatException("HID report declarations do not match channel counts");
        var application = descriptor.DeviceItems[0];
        foreach (var report in descriptor.Reports)
        {
            if (!expected.Remove((report.ReportType, report.ReportID), out uint usage)
                || !HasReportSize(report) || report.Length != 64
                || !report.GetAllUsages().Any() || report.GetAllUsages().Any(value => value != usage)
                || report.DeviceItem != application || report.DataItems.Any(item => !Inside(item, application)))
                throw new OhbpFormatException("Invalid OHBP report declaration");
        }
        if (expected.Count != 0)
            throw new OhbpFormatException("Missing OHBP report declarations");
    }

    private static bool HasReportSize(Report report)
    {
        long bits = 0;
        foreach (var item in report.DataItems)
        {
            bits += (long)item.ElementCount * item.ElementBits;
            if (bits > 504) return false;
        }
        return bits == 504;
    }

    private static bool Inside(DescriptorItem item, DeviceItem application)
    {
        for (DescriptorCollectionItem? parent = item.ParentItem; parent is not null; parent = parent.ParentItem)
            if (ReferenceEquals(parent, application)) return true;
        return false;
    }

    private static bool HasNestedApplication(DescriptorCollectionItem application)
    {
        var pending = new Stack<DescriptorItem>(application.ChildItems);
        while (pending.TryPop(out var item))
        {
            if (item is DescriptorCollectionItem collection && collection.CollectionType == CollectionType.Application)
                return true;
            foreach (var child in item.ChildItems) pending.Push(child);
        }
        return false;
    }

    /// <summary>Open a Feature-only session on supported Linux systems.</summary>
    public static HostSession Open(HidDevice device)
    {
        ArgumentNullException.ThrowIfNull(device);
        return HostSession.Open(LinuxFeatureReader.Open(device));
    }
}
