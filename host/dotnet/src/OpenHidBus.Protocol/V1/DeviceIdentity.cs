// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text;

namespace OpenHidBus.Protocol.V1;

/// <summary>Validated OHBP v1 Device Identity, not an authenticated identity.</summary>
public sealed record DeviceIdentity(
    ushort SessionId,
    string? BoardName,
    string? McuName,
    Version? FirmwareVersion,
    byte I2cCount,
    byte SpiCount)
{
    public static DeviceIdentity Parse(ReadOnlySpan<byte> report)
    {
        Wire.FeatureData(report, 0x01);
        Wire.Require(report.Slice(1, 4).SequenceEqual("OHB1"u8), "Invalid identity signature");
        Wire.Require(report[5] == 1, "Unsupported protocol version");
        ushort sessionId = Wire.U16(report, 6);
        byte i2cCount = report[27], spiCount = report[28];
        Wire.Require(sessionId != 0, "Session ID is zero");
        Wire.Require(i2cCount <= 16 && spiCount <= 16 && i2cCount + spiCount > 0,
            "Invalid channel counts");
        Wire.Require(Wire.AllZero(report[29..]), "Nonzero identity reserved bytes");
        Version? firmware = (report[24] | report[25] | report[26]) == 0
            ? null : new Version(report[24], report[25], report[26]);
        return new DeviceIdentity(
            sessionId, Name(report.Slice(8, 8)), Name(report.Slice(16, 8)),
            firmware, i2cCount, spiCount);
    }

    private static string? Name(ReadOnlySpan<byte> field)
    {
        int end = field.IndexOf((byte)0);
        ReadOnlySpan<byte> text = end < 0 ? field : field[..end];
        if (end >= 0 && !Wire.AllZero(field[end..]))
            return null;
        foreach (byte value in text)
            if (value is < 0x20 or > 0x7e)
                return null;
        return text.IsEmpty ? null : Encoding.ASCII.GetString(text);
    }

    public byte I2cInfoReportId(int channel) => ReportId(channel, I2cCount, 0x20);
    public byte I2cDataReportId(int channel) => ReportId(channel, I2cCount, 0x21);
    public byte SpiInfoReportId(int channel) => ReportId(channel, SpiCount, 0x40);
    public byte SpiDataReportId(int channel) => ReportId(channel, SpiCount, 0x41);

    private static byte ReportId(int channel, int count, int first)
    {
        ArgumentOutOfRangeException.ThrowIfNegative(channel);
        if (channel >= count)
            throw new ArgumentOutOfRangeException(nameof(channel));
        return (byte)(first + 2 * channel);
    }
}
