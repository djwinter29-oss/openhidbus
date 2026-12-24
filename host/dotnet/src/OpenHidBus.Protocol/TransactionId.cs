namespace OpenHidBus.Protocol;

/// <summary>
/// Data-report <c>id</c>: <c>seq</c> (byte 0, nonzero) then <c>epoch</c> (byte 1,
/// the channel's confirmed <c>reset_epoch</c>). As a little-endian
/// <see cref="ushort"/> the whole ID is <c>seq | epoch &lt;&lt; 8</c>.
/// </summary>
public static class TransactionId
{
    /// <summary>Whole ID for <paramref name="seq"/> in <paramref name="epoch"/>.</summary>
    public static ushort Compose(byte seq, byte epoch)
    {
        if (seq == 0)
            throw new ArgumentOutOfRangeException(nameof(seq), "seq is never zero");
        return (ushort)(seq | epoch << 8);
    }

    /// <summary>The host's next <c>seq</c>: 1 after a confirmed reset (pass 0), wrapping 255 to 1.</summary>
    public static byte NextSeq(byte seq) => (byte)(seq % 255 + 1);

    /// <summary><c>seq</c> of a data report that starts with its report ID.</summary>
    public static byte Seq(ReadOnlySpan<byte> report) => report[1];

    /// <summary><c>epoch</c> of a data report that starts with its report ID.</summary>
    public static byte Epoch(ReadOnlySpan<byte> report) => report[2];
}
