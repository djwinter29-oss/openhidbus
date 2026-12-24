namespace OpenHidBus.Protocol;

/// <summary>Decoded SPI INFO Feature report <c>0x40 + 2i</c>.</summary>
public sealed record SpiInfo(
    byte ReportId,
    byte Features,
    ControllerState State,
    int MaxExchange,
    int CsCount,
    byte CsHigh,
    int OperationMs,
    int ClockKhz,
    byte ResetEpoch,
    uint ActualHz)
{
    public const byte LsbFirst = 0x01;
    private const byte KnownFeatures = 0xf1;

    public bool SupportsMode(int mode) => (Features & (0x10 << mode)) != 0;

    public bool ActiveHigh(int cs) => (CsHigh & (1 << cs)) != 0;

    /// <summary>
    /// Validates and decodes SPI INFO. <paramref name="newerMinor"/> applies
    /// the INFO extension policy for a newer compatible minor version.
    /// </summary>
    public static SpiInfo Parse(ReadOnlySpan<byte> report, byte reportId,
        int rOut = 64, int rIn = 64, bool newerMinor = false)
    {
        var d = Wire.FeatureData(report, reportId);
        byte features = d[0];
        if (newerMinor)
            features &= KnownFeatures;
        else
        {
            Wire.Require((features & ~KnownFeatures) == 0, "Reserved features bit set");
            Wire.Require(Wire.AllZero(d[16..]), "Nonzero reserved bytes");
        }
        Wire.Require((features & 0xf0) != 0, "No SPI mode advertised");
        Wire.Require(d[1] <= 2, $"Unknown controller_state {d[1]}");
        int maxExchange = Wire.U16(d, 2), csCount = d[4];
        Wire.Require(maxExchange > 0 && maxExchange <= Math.Min(rOut, rIn) - 8,
            "max_exchange outside 1..min(R_out, R_in)-8");
        Wire.Require(csCount is >= 1 and <= 8, "cs_count outside 1..8");
        Wire.Require(d[5] >> csCount == 0, "cs_high bit at or above cs_count");
        int operationMs = Wire.U16(d, 6), clock = Wire.U16(d, 8);
        uint actual = Wire.U32(d, 12);
        Wire.Require(operationMs > 0, "operation_ms is zero");
        Wire.Require(clock > 0, "clock_khz is zero");
        Wire.Require(d[10] == 0, "reset reads nonzero");
        Wire.Require(actual > 0 && actual <= 1000L * clock, "actual_hz outside 1..1000*clock_khz");
        Wire.Require((long)operationMs * actual >= 8000L * maxExchange,
            "Execution budget impossible at actual_hz");
        return new SpiInfo(reportId, features, (ControllerState)d[1], maxExchange, csCount,
            d[5], operationMs, clock, d[11], actual);
    }

    /// <summary>
    /// Applies the device rules for a Feature write to this channel. Returns
    /// false where the device must stall. The achievable rate, and so the
    /// budget at the new ceiling, is device-specific and not modelled.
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
            return reset == 1;
        return State == ControllerState.Operational;
    }
}
