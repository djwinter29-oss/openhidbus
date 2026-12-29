// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using HidSharp;
using OpenHidBus.Host;
using OpenHidBus.Protocol;
using DeviceIdentity = OpenHidBus.Protocol.V1.DeviceIdentity;

namespace OpenHidBus.HidSharp;

/// <summary>
/// HID reports through a HidSharp stream on Linux hidraw. Feature reads use the
/// counted hidraw reader so the returned byte count can be validated.
/// </summary>
internal sealed class HidSharpReportDevice : IHidReportDevice
{
    private const int ReportSize = 64;
    private const int ReadSliceMs = 100;
    private const int WriteTimeoutMs = 10_000;

    private readonly HidStream _stream;
    private readonly LinuxFeatureReader _features;

    private HidSharpReportDevice(HidStream stream, LinuxFeatureReader features)
    {
        _stream = stream;
        _features = features;
    }

    internal static HidSharpReportDevice Open(HidDevice device)
    {
        ArgumentNullException.ThrowIfNull(device);
        var features = LinuxFeatureReader.Open(device);
        try
        {
            if (device.GetMaxInputReportLength() != ReportSize || device.GetMaxOutputReportLength() != ReportSize
                || device.GetMaxFeatureReportLength() != ReportSize)
                throw new OhbpFormatException("HID report lengths do not match OHBP");
            HidStream stream = device.Open();
            stream.ReadTimeout = ReadSliceMs;
            stream.WriteTimeout = WriteTimeoutMs;
            return new HidSharpReportDevice(stream, features);
        }
        catch
        {
            features.Dispose();
            throw;
        }
    }

    public byte[] ReadFeatureReport(byte reportId) => _features.ReadFeatureReport(reportId);

    public void ValidateDeclaredReports(DeviceIdentity identity) => _features.ValidateDeclaredReports(identity);

    public void WriteOutput(byte[] report) => _stream.Write(report, 0, report.Length);

    public byte[]? ReadInput()
    {
        byte[] buffer = new byte[ReportSize + 1];
        int length;
        try { length = _stream.Read(buffer, 0, buffer.Length); }
        catch (TimeoutException) { return null; }
        return buffer.AsSpan(0, length).ToArray();
    }

    public void WriteFeature(byte[] report) => _stream.SetFeature(report, 0, report.Length);

    public bool WaitForRemoval(TimeSpan timeout) => _features.WaitForRemoval(timeout);

    public void Dispose()
    {
        try { _stream.Dispose(); }
        finally { _features.Dispose(); }
    }
}
