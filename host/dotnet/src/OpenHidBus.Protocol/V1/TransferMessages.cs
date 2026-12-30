// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;

namespace OpenHidBus.Protocol.V1;

/// <summary>Peer status, confirmed write progress and the reliably received prefix.</summary>
/// <remarks>A write count of 0xffff means the adapter could not determine progress.</remarks>
public sealed record TransferResult(byte Status, ushort WriteCount, byte[] ReadData);

internal readonly record struct TransferHeader(
    ushort Sequence, byte Command, byte Status, ushort WriteCount, ushort ReadCount, ushort Target)
{
    internal static TransferHeader Parse(ReadOnlySpan<byte> message)
    {
        Wire.Require(message.Length >= 10, "Response is shorter than its header");
        var result = new TransferHeader(
            BinaryPrimitives.ReadUInt16LittleEndian(message), message[2], message[3],
            BinaryPrimitives.ReadUInt16LittleEndian(message[4..]),
            BinaryPrimitives.ReadUInt16LittleEndian(message[6..]),
            BinaryPrimitives.ReadUInt16LittleEndian(message[8..]));
        Wire.Require(result.Sequence != 0, "Invalid response sequence");
        return result;
    }

    internal void Write(Span<byte> message)
    {
        BinaryPrimitives.WriteUInt16LittleEndian(message, Sequence);
        message[2] = Command;
        message[3] = Status;
        BinaryPrimitives.WriteUInt16LittleEndian(message[4..], WriteCount);
        BinaryPrimitives.WriteUInt16LittleEndian(message[6..], ReadCount);
        BinaryPrimitives.WriteUInt16LittleEndian(message[8..], Target);
    }
}

internal static class TransferValidation
{
    internal static bool Rejected(byte status) =>
        status is 0x01 or 0x04 or 0x05 or 0x06 or 0x08 or 0x09 or 0x0a or 0x0b;

    internal static void Header(TransferHeader header, ushort sequence, byte command,
        ushort target, int length, int readCapacity)
    {
        Wire.Require(header.Sequence == sequence && header.Command == command && header.Target == target,
            "Response does not match request");
        Wire.Require(header.ReadCount <= readCapacity && length == 10 + header.ReadCount,
            "Invalid response length or read count");
    }
}
