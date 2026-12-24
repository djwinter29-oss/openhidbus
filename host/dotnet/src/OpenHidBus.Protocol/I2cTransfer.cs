namespace OpenHidBus.Protocol;

/// <summary>I²C data report <c>0x21 + 2i</c> codec for I2C_TRANSFER.</summary>
public static class I2cTransfer
{
    private const int Header = 10;
    private const ushort Unknown = 0xffff;

    /// <summary><c>address</c> bit 15: ten-bit address.</summary>
    public const ushort TenBitFlag = 0x8000;

    /// <summary><c>address</c> bits 10..14, reserved and zero.</summary>
    public const ushort ReservedAddressBits = 0x7c00;

    /// <summary>
    /// Encodes the <c>address</c> field. Throws <see cref="ArgumentOutOfRangeException"/>
    /// for a seven-bit address outside <c>0x08..0x77</c> or a ten-bit address above <c>0x3ff</c>.
    /// </summary>
    public static ushort EncodeAddress(int address, bool tenBit = false)
    {
        if (tenBit ? address is < 0 or > 0x3ff : address is < 0x08 or > 0x77)
            throw new ArgumentOutOfRangeException(nameof(address));
        return (ushort)(tenBit ? address | TenBitFlag : address);
    }

    /// <summary>
    /// Applies the I²C request-processing table up to execution.
    /// <paramref name="lastId"/> is the channel's last completed ID, or 0 for none.
    /// Steps that need live bus state use the INFO snapshot.
    /// </summary>
    public static DeviceDecision Evaluate(I2cInfo info, ushort lastId, ReadOnlySpan<byte> output, int rOut = 64)
    {
        if (output.Length != rOut || output[0] != info.ReportId + 1)
            return DeviceDecision.Discard;
        ushort id = Wire.U16(output, 1);
        if (id == 0 || info.State == ControllerState.Resetting)
            return DeviceDecision.Discard;
        if (id == lastId)
            return DeviceDecision.Respond(OhbpStatus.Duplicate);
        byte cmd = output[3];
        if (cmd == Commands.SpiExchange)
            return DeviceDecision.Respond(OhbpStatus.Unsupported);
        if (cmd != Commands.I2cTransfer)
            return DeviceDecision.Respond(OhbpStatus.UnknownCommand);

        ushort address = Wire.U16(output, 4);
        int w = Wire.U16(output, 6), r = Wire.U16(output, 8);
        var data = output[Header..];
        if ((address & ReservedAddressBits) != 0 || w > data.Length || !Wire.AllZero(data[w..]))
            return DeviceDecision.Respond(OhbpStatus.Malformed);
        bool tenBit = (address & TenBitFlag) != 0;
        if (!tenBit && address is < 0x08 or > 0x77)
            return DeviceDecision.Respond(OhbpStatus.Invalid);
        if ((tenBit && !info.Has(I2cInfo.TenBit))
            || (w > 0 && r > 0 && !info.Has(I2cInfo.WriteRead))
            || (w == 0 && r == 0 && !info.Has(I2cInfo.Probe)))
            return DeviceDecision.Respond(OhbpStatus.Unsupported);
        if (w > info.MaxWrite || r > info.MaxRead)
            return DeviceDecision.Respond(OhbpStatus.Limit);
        if (info.State == ControllerState.Inhibited)
            return DeviceDecision.Respond(OhbpStatus.ControllerInhibited);
        if (info.Topology == 0 && !info.Has(I2cInfo.Monitored))
            return DeviceDecision.Respond(OhbpStatus.BusBusy);
        // Acquisition needs both lines high; a sampled low line is BUS_BUSY without START.
        if (info.LineLow)
            return DeviceDecision.Respond(OhbpStatus.BusBusy);
        return DeviceDecision.Execute;
    }

    /// <summary>Builds a pre-execution error response: echoed ID and address, status, zero counts and body.</summary>
    public static byte[] ErrorResponse(ReadOnlySpan<byte> request, OhbpStatus status, int rIn = 64)
    {
        var response = new byte[rIn];
        request[..3].CopyTo(response);
        response[3] = (byte)status;
        request[4..6].CopyTo(response.AsSpan(4));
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
        Wire.Require(response[4..6].SequenceEqual(request[4..6]), "Response address differs");
        Wire.Require(Commands.IsKnownStatus(response[3]), $"Unknown status 0x{response[3]:x2}");
        var status = (OhbpStatus)response[3];

        int wc = Wire.U16(request, 6), r = Wire.U16(request, 8);
        int wp = Wire.U16(response, 6), rp = Wire.U16(response, 8);
        var body = response[Header..];

        if (status == OhbpStatus.Ok)
        {
            Wire.Require(wp == wc && rp == r, "OK counts differ from the request");
            Wire.Require(r <= body.Length && Wire.AllZero(body[r..]), "Nonzero padding after read data");
            return status;
        }
        Wire.Require(Wire.AllZero(body), "Error response carries data");
        if (!Commands.CarriesProgress(status))
        {
            Wire.Require(wp == 0 && rp == 0, "Nonzero counts on an error without progress");
            return status;
        }

        bool wKnown = wp != Unknown, rKnown = rp != Unknown;
        Wire.Require(!wKnown || wp <= wc, "Write progress out of range");
        Wire.Require(rKnown ? rp <= r : r > 0, "Read progress out of range");
        Wire.Require(!rKnown || rp == 0 || !wKnown || wp == wc, "Read progress before the write completed");
        switch (status)
        {
            case OhbpStatus.AddressNack:
                Wire.Require(rp == 0 && (wp == 0 || (r > 0 && wp == wc)),
                    "ADDRESS_NACK counts must be 0/0 or, after Sr, write_count/0");
                break;
            case OhbpStatus.DataNack:
                Wire.Require(wc > 0 && rp == 0 && (!wKnown || wp < wc),
                    "DATA_NACK must stop before the last write byte");
                break;
        }
        return status;
    }
}
