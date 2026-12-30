// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Protocol.V1;

/// <summary>A v1 I²C transfer and the context needed to validate its response.</summary>
/// <remarks>Encoding a request does not establish that a channel is safe or synchronized.</remarks>
public sealed class I2cTransfer
{
    private readonly byte[] _write;
    private readonly int _readCapacity;
    private readonly ushort _target;
    private readonly I2cInfo _info;
    private readonly bool _countPrefixed;
    private readonly bool _readProbe;

    public I2cTransfer(ushort sequence, int address, ReadOnlySpan<byte> write, int readLength,
        I2cInfo info, bool tenBit = false, bool countPrefixed = false, bool readProbe = false)
    {
        ArgumentNullException.ThrowIfNull(info);
        if (sequence == 0) throw new ArgumentOutOfRangeException(nameof(sequence));
        if (tenBit ? address is < 0 or > 0x3ff : address is < 0x08 or > 0x77)
            throw new ArgumentOutOfRangeException(nameof(address));
        if (tenBit && (info.Features & 0x01) == 0)
            throw new NotSupportedException("Ten-bit addressing is not supported");
        if (countPrefixed && readProbe)
            throw new ArgumentException("Transfer forms are mutually exclusive");
        if (write.Length > info.MaxWrite || write.Length + 10 > info.MaxMessageSize)
            throw new ArgumentOutOfRangeException(nameof(write));
        if (readLength < 0 || readLength > info.MaxRead || readLength + 10 > info.MaxMessageSize)
            throw new ArgumentOutOfRangeException(nameof(readLength));
        if (readProbe)
        {
            if (tenBit || !write.IsEmpty || readLength != 0)
                throw new ArgumentException("A read-direction probe uses a seven-bit address and no data");
            if ((info.Features & 0x10) == 0)
                throw new NotSupportedException("Read-direction probes are not supported");
        }
        else if (countPrefixed)
        {
            if (readLength != Math.Min(256, (int)info.MaxRead))
                throw new ArgumentException("Count-prefixed response capacity must equal min(256, max_read)");
            if ((info.Features & 0x08) == 0)
                throw new NotSupportedException("Count-prefixed reads are not supported");
        }
        else if (write.IsEmpty && readLength == 0 && (info.Features & 0x04) == 0)
            throw new NotSupportedException("Write-direction probes are not supported");
        if (!write.IsEmpty && readLength != 0 && (info.Features & 0x02) == 0)
            throw new NotSupportedException("Combined write-read is not supported");

        Sequence = sequence;
        _target = (ushort)(address | (tenBit ? 0x8000 : 0));
        _write = write.ToArray();
        _readCapacity = readLength;
        _info = info;
        _countPrefixed = countPrefixed;
        _readProbe = readProbe;
    }

    public ushort Sequence { get; }

    public byte[] Encode()
    {
        byte[] message = new byte[10 + _write.Length];
        new TransferHeader(Sequence, 0x20, 0, _readProbe ? ushort.MaxValue : (ushort)_write.Length,
            _countPrefixed ? ushort.MaxValue : (ushort)_readCapacity, _target).Write(message);
        _write.CopyTo(message, 10);
        return message;
    }

    public TransferResult ParseResponse(ReadOnlySpan<byte> message)
    {
        var header = TransferHeader.Parse(message);
        TransferValidation.Header(header, Sequence, 0x20, _target, message.Length, _readCapacity);
        byte status = header.Status;
        int written = header.WriteCount, read = header.ReadCount, requested = _write.Length;
        bool executionError = status is >= 0x10 and <= 0x15;
        Wire.Require(status == 0 || TransferValidation.Rejected(status) || status == 0x07
            || executionError || (_countPrefixed && status == 0x16), "Invalid I2C transfer status");
        Wire.Require(written <= requested || (written == 0xffff && requested > 0 && executionError),
            "Invalid I2C write progress");
        Wire.Require(!_readProbe || (written == 0 && read == 0), "Read probe reported data progress");
        if (status == 0)
        {
            if (_countPrefixed)
                Wire.Require(written == requested && read >= 2 && message[10] != 0
                    && read == message[10] + 1, "Invalid successful count-prefixed read");
            else
                Wire.Require(written == requested && read == _readCapacity, "Incomplete successful I2C transfer");
        }
        else if (TransferValidation.Rejected(status) || status == 0x07)
            Wire.Require(written == 0 && read == 0, "Rejected I2C transfer reported progress");
        else if (status == 0x16)
            Wire.Require(written == requested && read == 1
                && (message[10] == 0 || message[10] + 1 > _info.MaxRead), "Invalid count error");
        else if (status == 0x10)
            Wire.Require(read == 0 && (written == 0 || (requested > 0 && _readCapacity > 0
                && written == requested)), "Invalid address NACK progress");
        else if (status == 0x11)
            Wire.Require(requested > 0 && read == 0 && (written == 0xffff || written < requested),
                "Invalid data NACK progress");

        if (_countPrefixed && executionError && read > 0)
        {
            int count = message[10];
            bool invalidCount = count == 0 || count + 1 > _info.MaxRead;
            Wire.Require(invalidCount ? status == 0x15 && read == 1 : read <= count + 1,
                "Invalid partial count-prefixed response");
        }
        if (requested > 0 && _readCapacity > 0 && read > 0)
            Wire.Require(written == requested, "I2C read data without completed write");
        return new TransferResult(status, header.WriteCount, message[10..].ToArray());
    }
}
