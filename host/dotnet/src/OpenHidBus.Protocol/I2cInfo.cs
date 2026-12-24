namespace OpenHidBus.Protocol;

/// <summary>Decoded I²C INFO Feature report <c>0x20 + 2i</c>.</summary>
public sealed record I2cInfo(
    byte ReportId,
    byte Features,
    ControllerState State,
    int MaxWrite,
    int MaxRead,
    int OperationMs,
    int ClockKhz,
    byte ResetEpoch,
    byte StdClocks,
    byte Topology,
    int StretchMs,
    byte LineState)
{
    public const byte TenBit = 0x01, WriteRead = 0x02, Probe = 0x04, Monitored = 0x08, BusClear = 0x10;
    private const byte KnownFeatures = 0x1f, KnownStdClocks = 0x0f, KnownLineState = 0x83;

    public bool Has(byte feature) => (Features & feature) != 0;

    public bool LevelsSampled => (LineState & 0x80) != 0;

    /// <summary>True when the levels were sampled and SDA or SCL was low.</summary>
    public bool LineLow => LevelsSampled && (LineState & 0x03) != 0x03;

    /// <summary>
    /// Validates and decodes I²C INFO. <paramref name="newerMinor"/> applies
    /// the INFO extension policy for a newer compatible minor version.
    /// </summary>
    public static I2cInfo Parse(ReadOnlySpan<byte> report, byte reportId,
        int rOut = 64, int rIn = 64, bool newerMinor = false)
    {
        var d = Wire.FeatureData(report, reportId);
        byte features = d[0], std = d[12], line = d[16];
        if (newerMinor)
        {
            features &= KnownFeatures;
            std &= KnownStdClocks;
            line &= KnownLineState;
        }
        else
        {
            Wire.Require((features & ~KnownFeatures) == 0, "Reserved features bit set");
            Wire.Require((std & ~KnownStdClocks) == 0, "Reserved std_clocks bit set");
            Wire.Require((line & ~KnownLineState) == 0, "Reserved line_state bit set");
            Wire.Require(Wire.AllZero(d[17..]), "Nonzero reserved bytes");
        }
        Wire.Require(d[1] <= 2, $"Unknown controller_state {d[1]}");
        int maxWrite = Wire.U16(d, 2), maxRead = Wire.U16(d, 4);
        int operationMs = Wire.U16(d, 6), clock = Wire.U16(d, 8);
        Wire.Require(maxWrite > 0 && maxWrite <= rOut - 10, "max_write outside 1..R_out-10");
        Wire.Require(maxRead > 0 && maxRead <= rIn - 10, "max_read outside 1..R_in-10");
        Wire.Require(operationMs > 0, "operation_ms is zero");
        Wire.Require(clock is >= 1 and <= 1000, "clock_khz outside 1..1000");
        Wire.Require(d[10] == 0, "reset reads nonzero");
        Wire.Require(d[13] <= 1, $"Unknown topology {d[13]}");
        int stretch = Wire.U16(d, 14);
        Wire.Require(stretch <= operationMs, "stretch_ms exceeds operation_ms");
        Wire.Require((line & 0x80) != 0 || (line & 0x03) == 0, "Unsampled line_state with level bits");

        var info = new I2cInfo(reportId, features, (ControllerState)d[1], maxWrite, maxRead,
            operationMs, clock, d[11], std, d[13], stretch, line);
        Wire.Require(info.BudgetHolds(clock), "Execution budget impossible at clock_khz");
        foreach (var (bit, rate) in StdRates)
            if ((std & bit) != 0)
                Wire.Require(info.BudgetHolds(rate), $"std_clocks rate {rate} kHz breaks the budget");
        return info;
    }

    private static readonly (byte Bit, int Khz)[] StdRates = [(1, 10), (2, 100), (4, 400), (8, 1000)];

    /// <summary>The nominal clocking minimum for every supported maximum transfer.</summary>
    public bool BudgetHolds(int clockKhz)
    {
        bool ten = Has(TenBit);
        long available = (long)OperationMs * clockKhz;
        bool ok = available >= 9L * (MaxWrite + (ten ? 2 : 1))
               && available >= 9L * (MaxRead + (ten ? 3 : 1));
        if (Has(WriteRead))
            ok &= available >= 9L * (MaxWrite + MaxRead + (ten ? 3 : 2));
        return ok;
    }

    /// <summary>
    /// Applies the device rules for a Feature write to this channel. Returns
    /// false where the device must stall. Rejections that depend on the
    /// controller's achievable rates are not modelled.
    /// </summary>
    public bool AcceptsWrite(ReadOnlySpan<byte> report)
    {
        if (report.Length != Wire.FeatureLength || report[0] != ReportId)
            return false;
        var d = report[1..];
        int clock = Wire.U16(d, 8);
        byte reset = d[10];
        for (int k = 0; k < d.Length; k++)
            if (k is not (8 or 9 or 10) && d[k] != 0)
                return false;
        if ((clock != 0) == (reset != 0))
            return false;
        if (reset != 0)
            return reset == 1 || (reset == 2 && Has(BusClear) && Topology == 1);
        return clock <= 1000 && State == ControllerState.Operational && BudgetHolds(clock);
    }
}

/// <summary>Channel controller state shared by I²C and SPI INFO.</summary>
public enum ControllerState : byte
{
    Operational = 0,
    Inhibited = 1,
    Resetting = 2,
}
