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
    byte ResetEpoch,
    uint ClockHz,
    uint MinHz,
    uint MaxHz,
    ChannelDiagnostics Diagnostics)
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
            Wire.Require(Wire.AllZero(d[8..10]) && Wire.AllZero(d[32..]), "Nonzero reserved bytes");
        }
        Wire.Require((features & 0xf0) != 0, "No SPI mode advertised");
        Wire.Require(d[1] <= 2, $"Unknown controller_state {d[1]}");
        int maxExchange = Wire.U16(d, 2), csCount = d[4];
        Wire.Require(maxExchange > 0 && maxExchange <= Math.Min(rOut, rIn) - 8,
            "max_exchange outside 1..min(R_out, R_in)-8");
        Wire.Require(csCount is >= 1 and <= 8, "cs_count outside 1..8");
        Wire.Require(d[5] >> csCount == 0, "cs_high bit at or above cs_count");
        int operationMs = Wire.U16(d, 6);
        uint clock = Wire.U32(d, 12), minHz = Wire.U32(d, 16), maxHz = Wire.U32(d, 20);
        Wire.Require(operationMs > 0, "operation_ms is zero");
        Wire.Require(d[10] == 0, "reset reads nonzero");
        Wire.Require(minHz > 0 && minHz <= clock && clock <= maxHz,
            "clock_hz, min_hz and max_hz violate 0 < min_hz <= clock_hz <= max_hz");
        Wire.Require((long)operationMs * minHz >= 8000L * maxExchange,
            "Execution budget impossible at min_hz");
        return new SpiInfo(reportId, features, (ControllerState)d[1], maxExchange, csCount,
            d[5], operationMs, d[11], clock, minHz, maxHz, ChannelDiagnostics.Read(d));
    }

    /// <summary>
    /// Applies the device rules for a Feature write to this channel. Returns
    /// false where the device must stall.
    /// </summary>
    public bool AcceptsWrite(ReadOnlySpan<byte> report)
    {
        if (!ChannelWrite.TryRead(report, ReportId, out uint clock, out byte reset))
            return false;
        if (reset != 0)
            return reset == 1;
        return clock >= MinHz && State == ControllerState.Operational;
    }
}
