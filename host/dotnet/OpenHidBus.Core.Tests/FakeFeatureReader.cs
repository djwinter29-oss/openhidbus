// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text.Json;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

internal sealed class FakeFeatureReader : IFeatureReportReader
{
    public readonly Dictionary<byte, byte[]> Reports;
    public readonly List<byte> Reads = [];
    public bool Disposed;
    public bool FailDispose;
    public byte? FailRead;
    public byte? InvalidReport;
    public bool InvalidDescriptor;
    public Action<byte, byte[]>? OnReport;
    public Action? OnValidate;

    public FakeFeatureReader()
    {
        string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
        using var document = JsonDocument.Parse(File.ReadAllText(path));
        byte[] Report(string name) =>
            Convert.FromHexString(document.RootElement.GetProperty(name).GetProperty("report").GetString()!);
        byte[] secondI2c = Report("i2c_info");
        secondI2c[0] = 0x22;
        Reports = new Dictionary<byte, byte[]>
        {
            [0x01] = Report("identity"),
            [0x02] = new byte[64],
            [0x20] = Report("i2c_info"),
            [0x22] = secondI2c,
            [0x40] = Report("spi_info"),
        };
        Reports[0x02][0] = 0x02;
    }

    public byte[] ReadFeatureReport(byte reportId)
    {
        Reads.Add(reportId);
        if (reportId == FailRead) throw new IOException("read failed");
        if (reportId == InvalidReport) throw new OhbpFormatException("invalid report");
        var report = Reports[reportId].ToArray();
        OnReport?.Invoke(reportId, report);
        return report;
    }

    public void ValidateDeclaredReports(DeviceIdentity identity)
    {
        OnValidate?.Invoke();
        if (InvalidDescriptor) throw new OhbpFormatException("invalid descriptor");
    }

    public void Dispose()
    {
        Disposed = true;
        if (FailDispose) throw new IOException("close failed");
    }
}
