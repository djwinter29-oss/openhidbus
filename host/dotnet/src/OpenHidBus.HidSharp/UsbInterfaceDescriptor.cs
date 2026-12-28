// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;
using OpenHidBus.Protocol;

namespace OpenHidBus.HidSharp;

internal enum UsbSpeed { Full, High }

internal readonly record struct UsbEndpoints(byte Input, byte Output, TimeSpan MaximumPollingInterval);

/// <summary>Validate one active USB interface in a complete configuration descriptor.</summary>
internal static class UsbInterfaceDescriptor
{
    internal static UsbEndpoints Validate(ReadOnlySpan<byte> configuration, byte interfaceNumber,
        byte alternateSetting, UsbSpeed speed)
    {
        if (speed is not (UsbSpeed.Full or UsbSpeed.High))
            throw new ArgumentOutOfRangeException(nameof(speed));
        if (configuration.Length < 9 || configuration[0] != 9 || configuration[1] != 2
            || BinaryPrimitives.ReadUInt16LittleEndian(configuration[2..]) != configuration.Length)
            throw new OhbpFormatException("Invalid USB configuration descriptor");

        bool selected = false, matched = false;
        byte? input = null, output = null;
        int endpoints = 0;
        TimeSpan maximumInterval = TimeSpan.Zero;
        for (int offset = 0; offset < configuration.Length;)
        {
            if (configuration.Length - offset < 2)
                throw new OhbpFormatException("Truncated USB descriptor");
            int length = configuration[offset];
            byte type = configuration[offset + 1];
            if (length < 2 || length > configuration.Length - offset)
                throw new OhbpFormatException("Invalid USB descriptor length");
            ReadOnlySpan<byte> descriptor = configuration.Slice(offset, length);
            if (type == 4)
            {
                if (length < 9) throw new OhbpFormatException("Invalid USB interface descriptor");
                selected = descriptor[2] == interfaceNumber && descriptor[3] == alternateSetting;
                if (selected)
                {
                    if (matched || descriptor[4] != 2 || descriptor[5] != 3
                        || descriptor[6] != 0 || descriptor[7] != 0)
                        throw new OhbpFormatException("Invalid OHBP USB interface");
                    matched = true;
                }
            }
            else if (type == 5 && selected)
            {
                if (length < 7) throw new OhbpFormatException("Invalid USB endpoint descriptor");
                byte address = descriptor[2], interval = descriptor[6];
                if ((address & 0x70) != 0 || (address & 0x0f) == 0
                    || (descriptor[3] & 3) != 3
                    || BinaryPrimitives.ReadUInt16LittleEndian(descriptor[4..]) != 64
                    || (speed == UsbSpeed.Full ? interval != 1 : interval is < 1 or > 4))
                    throw new OhbpFormatException("Invalid OHBP interrupt endpoint");
                endpoints++;
                if ((address & 0x80) != 0)
                {
                    if (input is not null) throw new OhbpFormatException("Duplicate USB Input endpoint");
                    input = address;
                }
                else
                {
                    if (output is not null) throw new OhbpFormatException("Duplicate USB Output endpoint");
                    output = address;
                }
                TimeSpan period = speed == UsbSpeed.Full
                    ? TimeSpan.FromMilliseconds(1)
                    : TimeSpan.FromTicks(1250L << (interval - 1));
                if (period > maximumInterval) maximumInterval = period;
            }
            offset += length;
        }
        if (!matched || endpoints != 2 || input is null || output is null)
            throw new OhbpFormatException("Missing OHBP interrupt endpoints");
        return new UsbEndpoints(input.Value, output.Value, maximumInterval);
    }
}
