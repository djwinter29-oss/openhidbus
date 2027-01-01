// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using HidSharp;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.HidSharp;

internal static class FeatureReportReader
{
    internal static IFeatureReportReader Open(HidDevice device, Action? checkDeadline = null)
    {
        if (OperatingSystem.IsLinux()) return LinuxFeatureReader.Open(device, checkDeadline);
        if (OperatingSystem.IsMacOS()) return MacFeatureReader.Open(device, checkDeadline);
        throw new PlatformNotSupportedException("Counted Feature reads require Linux x64/arm64 or macOS");
    }

    internal static byte[] ReadCounted(byte reportId, Func<byte[], int> getFeature)
    {
        byte[] report = new byte[64];
        report[0] = reportId;
        int length = getFeature(report);
        if (length != report.Length || report[0] != reportId)
            throw new OhbpFormatException("Invalid HID Feature report length or ID");
        return report;
    }
}
