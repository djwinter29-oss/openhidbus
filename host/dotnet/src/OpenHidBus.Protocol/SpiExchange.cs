// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Protocol;

/// <summary>SPI data report <c>0x41 + 2i</c> codec for SPI_EXCHANGE.</summary>
public static class SpiExchange
{
    private const int Header = 11;
    private const ushort Unknown = 0xffff;

    /// <summary><c>flags</c> bit 4: <c>data</c> carries the bytes to transmit.</summary>
    public const byte Transmit = 0x10;

    /// <summary><c>flags</c> bit 5: the response carries the received bytes.</summary>
    public const byte Receive = 0x20;

    /// <summary><c>flags</c> bits 6..7, reserved and zero.</summary>
    public const byte ReservedFlags = 0xc0;

    /// <summary>
    /// Applies the SPI request-processing table up to execution.
    /// <paramref name="lastId"/> is the channel's last completed whole ID, or 0 for none.
    /// </summary>
    public static DeviceDecision Evaluate(SpiInfo info, ulong lastId, ReadOnlySpan<byte> output, int rOut = 64)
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
        if (cmd != Commands.SpiExchange)
            return DeviceDecision.Respond(OhbpStatus.UnknownCommand);

        byte flags = output[7], cs = output[8];
        int n = Wire.U16(output, 9);
        var data = output[Header..];
        // The payload depends only on TX: n bytes, or one fill byte.
        bool tx = (flags & Transmit) != 0, rx = (flags & Receive) != 0;
        int payload = tx ? n : 1;
        if (payload > data.Length || (flags & ReservedFlags) != 0 || !Wire.AllZero(data[payload..]))
            return DeviceDecision.Respond(OhbpStatus.Malformed);
        if (n == 0 || !(tx || rx) || cs >= info.CsCount)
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
        request[..6].CopyTo(response);
        response[6] = (byte)status;
        response[7] = request[7];
        response[8] = request[8];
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
        Wire.Require(response[7] == request[7] && response[8] == request[8], "flags or cs not echoed");
        Wire.Require(Commands.IsKnownStatus(response[6]), $"Unknown status 0x{response[6]:x2}");
        var status = (OhbpStatus)response[6];
        Wire.Require(status is not (OhbpStatus.BusBusy or OhbpStatus.AddressNack
            or OhbpStatus.DataNack or OhbpStatus.ArbitrationLost), $"{status} is impossible on SPI");

        int n = Wire.U16(request, 9), progress = Wire.U16(response, 9);
        var body = response[Header..];
        if (status == OhbpStatus.Ok)
        {
            Wire.Require(progress == n, "OK count differs from the request");
            int received = (request[7] & Receive) != 0 ? n : 0;
            Wire.Require(received <= body.Length && Wire.AllZero(body[received..]),
                received == 0 ? "OK without RX carries data" : "Nonzero padding after received data");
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
