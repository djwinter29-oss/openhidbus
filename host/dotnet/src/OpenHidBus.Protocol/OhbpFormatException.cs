// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Protocol;

/// <summary>A report that violates the OHBP layout or validation rules.</summary>
public sealed class OhbpFormatException(string message) : Exception(message);

internal static class Wire
{
    /// <summary>Feature report length including the report ID.</summary>
    public const int FeatureLength = 64;

    public static ushort U16(ReadOnlySpan<byte> data, int offset) =>
        (ushort)(data[offset] | data[offset + 1] << 8);

    public static uint U32(ReadOnlySpan<byte> data, int offset) =>
        (uint)(data[offset] | data[offset + 1] << 8 | data[offset + 2] << 16 | data[offset + 3] << 24);

    public static bool AllZero(ReadOnlySpan<byte> data) => data.IndexOfAnyExcept((byte)0) < 0;

    /// <summary>Checks length and report ID, and returns the 63 data bytes.</summary>
    public static ReadOnlySpan<byte> FeatureData(ReadOnlySpan<byte> report, byte reportId)
    {
        if (report.Length != FeatureLength)
            throw new OhbpFormatException($"Feature report must be {FeatureLength} bytes, got {report.Length}");
        if (report[0] != reportId)
            throw new OhbpFormatException($"Expected report ID 0x{reportId:x2}, got 0x{report[0]:x2}");
        return report[1..];
    }

    public static void Require(bool condition, string message)
    {
        if (!condition)
            throw new OhbpFormatException(message);
    }
}
