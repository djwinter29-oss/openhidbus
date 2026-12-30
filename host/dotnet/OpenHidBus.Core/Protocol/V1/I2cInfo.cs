// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Protocol.V1;

/// <summary>Validated v1 I²C INFO snapshot; it does not establish stream synchronization.</summary>
public sealed record I2cInfo(
    int Channel, byte State, byte Features, ushort SessionId, ushort MaxMessageSize,
    uint ClockHz, ushort MaxWrite, ushort MaxRead, ushort StretchMs, ushort OperationMs,
    ushort CounterControls, ushort CounterFaults, uint CounterTransactions,
    uint CounterTxBytes, uint CounterRxBytes, ushort CounterDiscards)
{
    public static I2cInfo Parse(ReadOnlySpan<byte> report, int channel)
    {
        if (channel is < 0 or > 15)
            throw new ArgumentOutOfRangeException(nameof(channel));
        Wire.FeatureData(report, (byte)(0x20 + 2 * channel));
        byte state = report[1], features = report[2];
        ushort session = Wire.U16(report, 4), maximum = Wire.U16(report, 6);
        uint clock = Wire.U32(report, 8);
        ushort write = Wire.U16(report, 12), read = Wire.U16(report, 14);
        ushort stretch = Wire.U16(report, 16), operation = Wire.U16(report, 18);
        Wire.Require(state <= 3 && (features & 0xe0) == 0 && report[3] == 1
            && Wire.AllZero(report[38..]), "Invalid I2C INFO fields");
        Wire.Require(session != 0 && operation != 0 && maximum is >= 14 and <= 1022
            && write >= 1 && write <= maximum - 10 && read >= 1 && read <= maximum - 10
            && ((features & 0x08) == 0 || read >= 2)
            && stretch <= operation && clock is >= 1 and <= 1_000_000,
            "Invalid I2C INFO limits or timing");

        bool ten = (features & 0x01) != 0;
        int writeAddress = ten ? 2 : 1, readAddress = ten ? 3 : 1;
        long cost = Math.Max(9L * (write + writeAddress) + 2,
            9L * (read + readAddress) + (ten ? 3 : 2));
        if ((features & 0x02) != 0)
            cost = Math.Max(cost, 9L * (write + read + (ten ? 3 : 2)) + 3);
        if ((features & 0x04) != 0)
            cost = Math.Max(cost, 9L * writeAddress + 2);
        if ((features & 0x10) != 0)
            cost = Math.Max(cost, 11);
        if ((features & 0x08) != 0)
        {
            int counted = Math.Min(256, (int)read);
            cost = Math.Max(cost, 9L * (counted + readAddress) + (ten ? 3 : 2));
            if ((features & 0x02) != 0)
                cost = Math.Max(cost, 9L * (write + counted + (ten ? 3 : 2)) + 3);
        }
        Wire.Require((long)operation * clock >= 1000L * cost, "I2C timing budget is impossible");
        return new I2cInfo(channel, state, features, session, maximum, clock, write, read,
            stretch, operation, Wire.U16(report, 20), Wire.U16(report, 22),
            Wire.U32(report, 24), Wire.U32(report, 28), Wire.U32(report, 32),
            Wire.U16(report, 36));
    }
}
