// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text;

namespace OpenHidBus.Protocol;

/// <summary>Decoded Device Identity Feature report <c>0x01</c>.</summary>
public sealed record DeviceIdentity(
    byte[] DeviceUid,
    byte ProtocolMajor,
    byte ProtocolMinor,
    (byte Major, byte Minor, byte Patch) FirmwareVersion,
    string McuName,
    string BoardName,
    int I2cCount,
    int SpiCount)
{
    public const byte ReportId = 0x01;
    public const int MaxChannels = 8;

    /// <summary>
    /// Validates and decodes a Device Identity report, including its report ID.
    /// Only the <c>(0,0)</c> design profile is implemented.
    /// </summary>
    public static DeviceIdentity Parse(ReadOnlySpan<byte> report)
    {
        var d = Wire.FeatureData(report, ReportId);
        Wire.Require(d[..4].SequenceEqual("OHBP"u8), "product_id is not OHBP");
        Wire.Require(d[12] == 0 && d[13] == 0, $"Unsupported protocol version ({d[12]},{d[13]})");
        int i2c = d[49], spi = d[50];
        Wire.Require(i2c <= MaxChannels && spi <= MaxChannels, "Channel count above 8");
        Wire.Require(i2c + spi > 0, "No channels");
        Wire.Require(Wire.AllZero(d[51..]), "Nonzero reserved bytes");
        return new DeviceIdentity(
            d[4..12].ToArray(),
            d[12], d[13],
            (d[14], d[15], d[16]),
            Name(d.Slice(17, 16)),
            Name(d.Slice(33, 16)),
            i2c, spi);
    }

    private static string Name(ReadOnlySpan<byte> field)
    {
        int end = field.IndexOf((byte)0);
        var text = end < 0 ? field : field[..end];
        foreach (byte b in text)
            Wire.Require(b is >= 0x20 and <= 0x7e, "Name byte outside printable ASCII");
        if (end >= 0)
            Wire.Require(Wire.AllZero(field[end..]), "Nonzero byte after name terminator");
        return Encoding.ASCII.GetString(text);
    }
}
