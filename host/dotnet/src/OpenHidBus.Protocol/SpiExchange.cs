namespace OpenHidBus.Protocol;

/// <summary>SPI data report <c>0x41 + 2i</c> codec for SPI_EXCHANGE.</summary>
public static class SpiExchange
{
    private const int Header = 8;
    private const ushort Unknown = 0xffff;

    /// <summary>
    /// Applies the SPI request-processing table up to execution.
    /// <paramref name="lastId"/> is the channel's last completed ID, or 0 for none.
    /// </summary>
    public static DeviceDecision Evaluate(SpiInfo info, ushort lastId, ReadOnlySpan<byte> output, int rOut = 64)
    {
        if (output.Length != rOut || output[0] != info.ReportId + 1)
            return DeviceDecision.Discard;
        ushort id = Wire.U16(output, 1);
        if (id == 0 || info.State == ControllerState.Resetting)
            return DeviceDecision.Discard;
        if (id == lastId)
            return DeviceDecision.Respond(OhbpStatus.Duplicate);
        byte cmd = output[3];
        if (cmd == Commands.I2cTransfer)
            return DeviceDecision.Respond(OhbpStatus.Unsupported);
        if (cmd != Commands.SpiExchange)
            return DeviceDecision.Respond(OhbpStatus.UnknownCommand);

        byte flags = output[4], cs = output[5];
        int n = Wire.U16(output, 6);
        var data = output[Header..];
        if (n > data.Length || (flags & 0xf0) != 0 || !Wire.AllZero(data[n..]))
            return DeviceDecision.Respond(OhbpStatus.Malformed);
        if (n == 0 || cs >= info.CsCount)
            return DeviceDecision.Respond(OhbpStatus.Invalid);
        bool lsb = (flags & 0x04) != 0, high = (flags & 0x08) != 0;
        if (!info.SupportsMode(flags & 0x03)
            || (lsb && (info.Features & SpiInfo.LsbFirst) == 0)
            || high != info.ActiveHigh(cs))
            return DeviceDecision.Respond(OhbpStatus.Unsupported);
        if (n > info.MaxExchange)
            return DeviceDecision.Respond(OhbpStatus.Limit);
        if (info.State == ControllerState.Inhibited)
            return DeviceDecision.Respond(OhbpStatus.ControllerInhibited);
        return DeviceDecision.Execute;
    }

    /// <summary>Builds a pre-execution error response: echoed ID, flags and select; zero count and body.</summary>
    public static byte[] ErrorResponse(ReadOnlySpan<byte> request, OhbpStatus status, int rIn = 64)
    {
        var response = new byte[rIn];
        request[..3].CopyTo(response);
        response[3] = (byte)status;
        response[4] = request[4];
        response[5] = request[5];
        return response;
    }

    /// <summary>
    /// Host-side check that <paramref name="response"/> is a legal result for
    /// <paramref name="request"/>. Throws <see cref="OhbpFormatException"/> otherwise.
    /// </summary>
    public static OhbpStatus ValidateResponse(ReadOnlySpan<byte> request, ReadOnlySpan<byte> response, int rIn = 64)
    {
        Wire.Require(response.Length == rIn, "Input report length is not R_in");
        Wire.Require(response[0] == request[0], "Response report ID differs");
        Wire.Require(response[1..3].SequenceEqual(request[1..3]), "Response ID differs");
        Wire.Require(response[4] == request[4] && response[5] == request[5], "flags or cs not echoed");
        Wire.Require(Commands.IsKnownStatus(response[3]), $"Unknown status 0x{response[3]:x2}");
        var status = (OhbpStatus)response[3];
        Wire.Require(status is not (OhbpStatus.BusBusy or OhbpStatus.AddressNack
            or OhbpStatus.DataNack or OhbpStatus.ArbitrationLost), $"{status} is impossible on SPI");

        int n = Wire.U16(request, 6), progress = Wire.U16(response, 6);
        var body = response[Header..];
        if (status == OhbpStatus.Ok)
        {
            Wire.Require(progress == n, "OK count differs from the request");
            Wire.Require(Wire.AllZero(body[n..]), "Nonzero padding after received data");
            return status;
        }
        Wire.Require(Wire.AllZero(body), "Error response carries data");
        if (Commands.CarriesProgress(status))
            Wire.Require(progress == Unknown || progress <= n, "Progress exceeds the request");
        else
            Wire.Require(progress == 0, "Nonzero count on an error without progress");
        return status;
    }
}
