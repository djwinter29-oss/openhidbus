// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Protocol;

/// <summary>I²C data report <c>0x21 + 2i</c> codec for I2C_TRANSFER.</summary>
public static class I2cTransfer
{
    private const int Header = 13;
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
    /// <paramref name="lastId"/> is the channel's last completed whole ID, or 0 for none.
    /// Steps that need live bus state are not modelled.
    /// </summary>
    public static DeviceDecision Evaluate(I2cInfo info, ulong lastId, ReadOnlySpan<byte> output, int rOut = 64)
    {
        if (output.Length != rOut || output[0] != info.ReportId + 1)
            return DeviceDecision.Discard;
        if (TransactionId.Seq(output) == 0 || info.State == ControllerState.Resetting)
            return DeviceDecision.Discard;
        if (TransactionId.Epoch(output) != info.ResetEpoch)
            return DeviceDecision.Respond(OhbpStatus.StaleEpoch);
        if (TransactionId.Read(output) == lastId)
            return DeviceDecision.Respond(OhbpStatus.Duplicate);
        byte cmd = output[6];
        if (cmd != Commands.I2cTransfer)
            return DeviceDecision.Respond(OhbpStatus.UnknownCommand);

        ushort address = Wire.U16(output, 7);
        int w = Wire.U16(output, 9), r = Wire.U16(output, 11);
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
        // Step 11, acquiring the bus, needs live line levels and is left to the caller.
        return DeviceDecision.Execute;
    }

    /// <summary>Builds a pre-execution error response: echoed ID and address, status, zero counts and body.</summary>
    public static byte[] ErrorResponse(ReadOnlySpan<byte> request, OhbpStatus status, int rIn = 64)
    {
        var response = new byte[rIn];
        request[..6].CopyTo(response);
        response[6] = (byte)status;
        request[7..9].CopyTo(response.AsSpan(7));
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
        Wire.Require(response[1..6].SequenceEqual(request[1..6]), "Response ID differs");
        Wire.Require(response[7..9].SequenceEqual(request[7..9]), "Response address differs");
        Wire.Require(Commands.IsKnownStatus(response[6]), $"Unknown status 0x{response[6]:x2}");
        var status = (OhbpStatus)response[6];

        int wc = Wire.U16(request, 9), r = Wire.U16(request, 11);
        int wp = Wire.U16(response, 9), rp = Wire.U16(response, 11);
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
        Wire.Require(wc == 0 ? wp == 0 : true, "Write progress present for a write-only count of zero");
        Wire.Require(r == 0 ? rp == 0 : true, "Read progress present for a read count of zero");
        Wire.Require(!wKnown || wp <= wc, "Write progress out of range");
        Wire.Require(rKnown ? rp <= r : r > 0, "Read progress out of range");
        Wire.Require(wc == 0 || r == 0 || wKnown && wp == wc || rp == 0,
            "Read progress before an incomplete combined write");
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
