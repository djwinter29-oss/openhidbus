// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Protocol.V1;

/// <summary>A v1 SPI exchange and the context needed to validate its response.</summary>
/// <remarks>Encoding a request does not establish that a channel or its chip selects are safe.</remarks>
public sealed class SpiExchange
{
    private readonly byte[] _write;
    private readonly int _readLength;
    private readonly ushort _target;
    private readonly bool _halfDuplex;
    private readonly byte _fill;

    public SpiExchange(ushort sequence, int chipSelect, int mode, bool lsbFirst, bool csHigh,
        bool halfDuplex, ReadOnlySpan<byte> write, int readLength, SpiInfo info, byte fill = 0)
    {
        ArgumentNullException.ThrowIfNull(info);
        if (sequence == 0) throw new ArgumentOutOfRangeException(nameof(sequence));
        if (chipSelect < 0 || chipSelect >= info.CsCount) throw new ArgumentOutOfRangeException(nameof(chipSelect));
        if (mode is < 0 or > 3) throw new ArgumentOutOfRangeException(nameof(mode));
        if ((info.Features & (0x10 << mode)) == 0) throw new NotSupportedException("SPI mode is not supported");
        if (lsbFirst && (info.Features & 1) == 0) throw new NotSupportedException("LSB first is not supported");
        if (csHigh != ((info.CsPolarityMask & (1 << chipSelect)) != 0))
            throw new NotSupportedException("Chip-select polarity does not match INFO");
        if (write.Length > info.MaxWrite || write.Length + 11 > info.MaxMessageSize)
            throw new ArgumentOutOfRangeException(nameof(write));
        if (readLength < 0 || readLength > info.MaxRead || readLength + 10 > info.MaxMessageSize)
            throw new ArgumentOutOfRangeException(nameof(readLength));
        if (write.IsEmpty && readLength == 0) throw new ArgumentException("SPI exchange cannot be empty");
        if ((info.Settings & 2) != 0 && !halfDuplex && !write.IsEmpty && readLength > 0)
            throw new NotSupportedException("Three-wire SPI cannot perform a full-duplex exchange");
        int clocked = halfDuplex ? write.Length + readLength : Math.Max(write.Length, readLength);
        if (clocked > info.MaxExchange) throw new ArgumentException("SPI exchange exceeds the channel limit");

        Sequence = sequence;
        _target = (ushort)(chipSelect | mode << 8 | (lsbFirst ? 0x400 : 0)
            | (csHigh ? 0x800 : 0) | (halfDuplex ? 0x1000 : 0));
        _halfDuplex = halfDuplex;
        _write = write.ToArray();
        _readLength = readLength;
        _fill = fill;
    }

    public ushort Sequence { get; }

    public byte[] Encode()
    {
        byte[] message = new byte[11 + _write.Length];
        new TransferHeader(Sequence, 0x40, 0, (ushort)_write.Length, (ushort)_readLength, _target).Write(message);
        message[10] = _fill;
        _write.CopyTo(message, 11);
        return message;
    }

    public TransferResult ParseResponse(ReadOnlySpan<byte> message)
    {
        var header = TransferHeader.Parse(message);
        TransferValidation.Header(header, Sequence, 0x40, _target, message.Length, _readLength);
        byte status = header.Status;
        int written = header.WriteCount, read = header.ReadCount, requested = _write.Length;
        Wire.Require(status == 0 || TransferValidation.Rejected(status) || status is >= 0x13 and <= 0x15,
            "Invalid SPI exchange status");
        if (status == 0)
            Wire.Require(written == requested && read == _readLength, "Incomplete successful SPI exchange");
        else if (TransferValidation.Rejected(status))
            Wire.Require(written == 0 && read == 0, "Rejected SPI exchange reported progress");
        else
        {
            Wire.Require((requested > 0 || written == 0) && (written == 0xffff || written <= requested),
                "Invalid SPI write progress");
            if (_halfDuplex && requested > 0 && read > 0)
                Wire.Require(written == requested, "SPI read data without completed half-duplex write");
            if (!_halfDuplex && written != 0xffff)
                Wire.Require(written >= Math.Min(requested, read), "Inconsistent full-duplex progress");
        }
        return new TransferResult(status, header.WriteCount, message[10..].ToArray());
    }
}
