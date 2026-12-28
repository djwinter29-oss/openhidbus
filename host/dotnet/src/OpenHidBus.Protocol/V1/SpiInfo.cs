// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Protocol.V1;

/// <summary>Validated v1 SPI INFO snapshot; it does not establish physical safety.</summary>
public sealed record SpiInfo(
    int Channel, byte State, byte Features, byte ConfigFeatures, ushort SessionId,
    ushort MaxMessageSize, uint ClockHz, uint MinHz, uint MaxHz, ushort MaxWrite,
    ushort MaxRead, ushort MaxExchange, ushort OperationMs, byte CsCount,
    byte CsPolarityMask, byte Settings, byte WordDelayUs, ushort PostTransferDelayUs,
    ushort CounterControls, uint CounterTransactions, uint CounterTxBytes,
    uint CounterRxBytes, ushort CounterFaults, ushort CounterDiscards)
{
    public static SpiInfo Parse(ReadOnlySpan<byte> report, int channel)
    {
        if (channel is < 0 or > 15)
            throw new ArgumentOutOfRangeException(nameof(channel));
        Wire.FeatureData(report, (byte)(0x40 + 2 * channel));
        byte state = report[1], features = report[2], config = report[3];
        ushort session = Wire.U16(report, 4), maximum = Wire.U16(report, 6);
        uint clock = Wire.U32(report, 8), minHz = Wire.U32(report, 12), maxHz = Wire.U32(report, 16);
        ushort write = Wire.U16(report, 20), read = Wire.U16(report, 22);
        ushort exchange = Wire.U16(report, 24), operation = Wire.U16(report, 26);
        byte csCount = report[28], polarity = report[29], settings = report[30], wordDelay = report[31];
        ushort postDelay = Wire.U16(report, 32);
        Wire.Require(state <= 3 && (features & 0x0e) == 0 && (features & 0xf0) != 0
            && (config & 0xe0) == 0 && (settings & 0xfc) == 0
            && Wire.AllZero(report[52..]), "Invalid SPI INFO fields");
        Wire.Require(session != 0 && operation != 0 && maximum is >= 15 and <= 1022
            && csCount is >= 1 and <= 8 && (polarity >> csCount) == 0
            && ((settings & 1) == 0 || (config & 2) != 0)
            && ((settings & 2) == 0 || (config & 4) != 0)
            && ((config & 8) != 0 || postDelay == 0)
            && ((config & 16) != 0 ? wordDelay != 0xff : wordDelay == 0xff)
            && exchange >= 1 && write >= 1 && write <= Math.Min(exchange, maximum - 11)
            && read >= 1 && read <= Math.Min(exchange, maximum - 10)
            && minHz > 0 && minHz <= clock && clock <= maxHz,
            "Invalid SPI INFO limits or configuration");
        ulong bytes = (ulong)Math.Min((int)exchange, write + read);
        ulong delay = (ulong)postDelay + (bytes - 1) * ((config & 16) != 0 ? wordDelay : 0u);
        Wire.Require((ulong)operation * 1000 * minHz >= 8_000_000UL * bytes + delay * minHz,
            "SPI timing budget is impossible");
        return new SpiInfo(channel, state, features, config, session, maximum, clock, minHz, maxHz,
            write, read, exchange, operation, csCount, polarity, settings, wordDelay, postDelay,
            Wire.U16(report, 34), Wire.U32(report, 36), Wire.U32(report, 40),
            Wire.U32(report, 44), Wire.U16(report, 48), Wire.U16(report, 50));
    }
}
