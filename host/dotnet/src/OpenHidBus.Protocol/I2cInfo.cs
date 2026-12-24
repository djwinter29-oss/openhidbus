namespace OpenHidBus.Protocol;

/// <summary>Decoded I²C INFO Feature report <c>0x20 + 2i</c>.</summary>
public sealed record I2cInfo(
    byte ReportId,
    byte Features,
    ControllerState State,
    int MaxWrite,
    int MaxRead,
    int OperationMs,
    byte ResetEpoch,
    uint ClockHz,
    byte StdClocks,
    byte Topology,
    int StretchMs,
    ChannelDiagnostics Diagnostics)
{
    public const byte TenBit = 0x01, WriteRead = 0x02, Probe = 0x04;
    public const uint MaxClockHz = 1_000_000;
    private const byte KnownFeatures = 0x07, KnownStdClocks = 0x0f;

    public bool Has(byte feature) => (Features & feature) != 0;

    /// <summary>
    /// Validates and decodes I²C INFO. <paramref name="newerMinor"/> applies
    /// the INFO extension policy for a newer compatible minor version.
    /// </summary>
    public static I2cInfo Parse(ReadOnlySpan<byte> report, byte reportId,
        int rOut = 64, int rIn = 64, bool newerMinor = false)
    {
        var d = Wire.FeatureData(report, reportId);
        byte features = d[0], std = d[16];
        if (newerMinor)
        {
            features &= KnownFeatures;
            std &= KnownStdClocks;
        }
        else
        {
            Wire.Require((features & ~KnownFeatures) == 0, "Reserved features bit set");
            Wire.Require((std & ~KnownStdClocks) == 0, "Reserved std_clocks bit set");
            Wire.Require(Wire.AllZero(d[8..10]) && Wire.AllZero(d[20..24]) && Wire.AllZero(d[32..]),
                "Nonzero reserved bytes");
        }
        Wire.Require(d[1] <= 2, $"Unknown controller_state {d[1]}");
        int maxWrite = Wire.U16(d, 2), maxRead = Wire.U16(d, 4), operationMs = Wire.U16(d, 6);
        uint clock = Wire.U32(d, 12);
        Wire.Require(maxWrite > 0 && maxWrite <= rOut - 10, "max_write outside 1..R_out-10");
        Wire.Require(maxRead > 0 && maxRead <= rIn - 10, "max_read outside 1..R_in-10");
        Wire.Require(operationMs > 0, "operation_ms is zero");
        Wire.Require(d[10] == 0, "reset reads nonzero");
        Wire.Require(clock is >= 1 and <= MaxClockHz, "clock_hz outside 1..1000000");
        Wire.Require(d[17] == 1, $"Unknown topology {d[17]}");
        int stretch = Wire.U16(d, 18);
        Wire.Require(stretch <= operationMs, "stretch_ms exceeds operation_ms");

        var info = new I2cInfo(reportId, features, (ControllerState)d[1], maxWrite, maxRead,
            operationMs, d[11], clock, std, d[17], stretch, ChannelDiagnostics.Read(d));
        Wire.Require(info.BudgetHolds(clock), "Execution budget impossible at clock_hz");
        foreach (var (bit, rate) in StdRates)
            if ((std & bit) != 0)
                Wire.Require(info.BudgetHolds(rate), $"std_clocks rate {rate} Hz breaks the budget");
        return info;
    }

    private static readonly (byte Bit, uint Hz)[] StdRates =
        [(1, 10_000), (2, 100_000), (4, 400_000), (8, 1_000_000)];

    /// <summary>The nominal clocking minimum for every supported maximum transfer at <paramref name="clockHz"/>.</summary>
    public bool BudgetHolds(uint clockHz)
    {
        bool ten = Has(TenBit);
        long available = (long)OperationMs * clockHz;
        bool Fits(int bytes, int addressBytes, int conditions) =>
            available >= 1000L * (9L * (bytes + addressBytes) + conditions);
        bool ok = Fits(MaxWrite, ten ? 2 : 1, 2) && Fits(MaxRead, ten ? 3 : 1, ten ? 3 : 2);
        if (Has(WriteRead))
            ok &= Fits(MaxWrite + MaxRead, ten ? 3 : 2, 3);
        return ok;
    }

    /// <summary>
    /// Applies the device rules for a Feature write to this channel. Returns
    /// false where the device must stall. Rejections that depend on the
    /// controller's achievable rates are not modelled.
    /// </summary>
    public bool AcceptsWrite(ReadOnlySpan<byte> report)
    {
        if (!ChannelWrite.TryRead(report, ReportId, out uint clock, out byte reset))
            return false;
        if (reset != 0)
            return reset == 1;
        return clock <= MaxClockHz && State == ControllerState.Operational && BudgetHolds(clock);
    }
}

/// <summary>Channel controller state shared by I²C and SPI INFO.</summary>
public enum ControllerState : byte
{
    Operational = 0,
    Inhibited = 1,
    Resetting = 2,
}

/// <summary>Best-effort channel diagnostic counters at INFO offsets 24..31.</summary>
public readonly record struct ChannelDiagnostics(uint Transactions, uint Faults)
{
    internal static ChannelDiagnostics Read(ReadOnlySpan<byte> data) =>
        new(Wire.U32(data, 24), Wire.U32(data, 28));
}

/// <summary>Shape rules shared by I²C and SPI channel Feature writes.</summary>
internal static class ChannelWrite
{
    /// <summary>
    /// Reads a channel Feature write that sets exactly one of <c>clock_hz</c>
    /// (offset 12) and <c>reset</c> (offset 10) with every other byte zero.
    /// </summary>
    public static bool TryRead(ReadOnlySpan<byte> report, byte reportId, out uint clock, out byte reset)
    {
        clock = 0;
        reset = 0;
        if (report.Length != Wire.FeatureLength || report[0] != reportId)
            return false;
        var d = report[1..];
        for (int k = 0; k < d.Length; k++)
            if (k is not (10 or 12 or 13 or 14 or 15) && d[k] != 0)
                return false;
        clock = Wire.U32(d, 12);
        reset = d[10];
        return (clock != 0) != (reset != 0);
    }
}
