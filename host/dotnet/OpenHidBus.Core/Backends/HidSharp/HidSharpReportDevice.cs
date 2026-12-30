// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using HidSharp;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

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

    internal static HidSharpReportDevice Open(HidDevice device, Action? checkDeadline = null)
    {
        ArgumentNullException.ThrowIfNull(device);
        var features = LinuxFeatureReader.Open(device, checkDeadline);
        HidStream? stream = null;
        try
        {
            checkDeadline?.Invoke();
            int input = device.GetMaxInputReportLength();
            checkDeadline?.Invoke();
            if (input != ReportSize) throw new OhbpFormatException("HID report lengths do not match OHBP");
            int output = device.GetMaxOutputReportLength();
            checkDeadline?.Invoke();
            if (output != ReportSize) throw new OhbpFormatException("HID report lengths do not match OHBP");
            int feature = device.GetMaxFeatureReportLength();
            checkDeadline?.Invoke();
            if (feature != ReportSize)
                throw new OhbpFormatException("HID report lengths do not match OHBP");
            stream = device.Open();
            checkDeadline?.Invoke();
            stream.ReadTimeout = ReadSliceMs;
            checkDeadline?.Invoke();
            stream.WriteTimeout = WriteTimeoutMs;
            checkDeadline?.Invoke();
            return new HidSharpReportDevice(stream, features);
        }
        catch (Exception error)
        {
            var failures = new List<Exception> { error };
            try { stream?.Dispose(); }
            catch (Exception cleanup) { failures.Add(cleanup); }
            try { features.Dispose(); }
            catch (Exception cleanup) { failures.Add(cleanup); }
            if (failures.Count > 1) throw new AggregateException("HID open and cleanup failed", failures);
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
