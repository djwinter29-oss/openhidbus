// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Protocol;

/// <summary>
/// Data-report <c>id</c>: <c>seq</c> (byte 0, nonzero) then the channel's
/// confirmed 32-bit <c>reset_epoch</c> at bytes 1..4. Numerically it is
/// <c>seq | ((ulong)epoch &lt;&lt; 8)</c>.
/// </summary>
public static class TransactionId
{
    /// <summary>Whole ID for <paramref name="seq"/> in <paramref name="epoch"/>.</summary>
    public static ulong Compose(byte seq, uint epoch)
    {
        if (seq == 0)
            throw new ArgumentOutOfRangeException(nameof(seq), "seq is never zero");
        return seq | (ulong)epoch << 8;
    }

    /// <summary>The host's next <c>seq</c>: 1 after a confirmed reset (pass 0), wrapping 255 to 1.</summary>
    public static byte NextSeq(byte seq) => (byte)(seq % 255 + 1);

    /// <summary><c>seq</c> of a data report that starts with its report ID.</summary>
    public static byte Seq(ReadOnlySpan<byte> report) => report[1];

    /// <summary><c>epoch</c> of a data report that starts with its report ID.</summary>
    public static uint Epoch(ReadOnlySpan<byte> report) => Wire.U32(report, 2);

    /// <summary>Whole ID read from a data report that starts with its report ID.</summary>
    public static ulong Read(ReadOnlySpan<byte> report) =>
        report[1] | (ulong)Wire.U32(report, 2) << 8;
}
