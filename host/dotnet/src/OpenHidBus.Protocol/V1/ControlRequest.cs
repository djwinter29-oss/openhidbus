// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Buffers.Binary;

namespace OpenHidBus.Protocol.V1;

public enum ChannelFamily { I2c, Spi }

/// <summary>Complete SPI configuration; word delay is zero when unsupported.</summary>
public sealed record SpiConfiguration(byte CsPolarityMask, byte Settings, ushort PostTransferDelayUs, byte WordDelayUs);

/// <summary>Peer status and, on a successful clock command, the committed rate.</summary>
public sealed record ControlResult(byte Status, uint? ClockHz);

/// <summary>A channel control request and its response-correlation context.</summary>
/// <remarks>Successful clock, reset and configuration commands require a fresh INFO check.</remarks>
public sealed class ControlRequest
{
    private readonly byte _command;
    private readonly byte[] _payload;
    private readonly uint _requestedHz;
    private readonly SpiInfo? _spiInfo;

    private ControlRequest(ushort sequence, byte command, byte[] payload, uint requestedHz = 0, SpiInfo? spiInfo = null)
    {
        if (sequence == 0) throw new ArgumentOutOfRangeException(nameof(sequence));
        Sequence = sequence;
        _command = command;
        _payload = payload;
        _requestedHz = requestedHz;
        _spiInfo = spiInfo;
    }

    public ushort Sequence { get; }

    public static ControlRequest I2cClock(ushort sequence, uint rateHz)
    {
        if (rateHz is 0 or > 1_000_000) throw new ArgumentOutOfRangeException(nameof(rateHz));
        return Clock(sequence, 0x21, rateHz, null);
    }

    public static ControlRequest SpiClock(ushort sequence, uint ceilingHz, SpiInfo info)
    {
        ArgumentNullException.ThrowIfNull(info);
        if (info.MinHz == 0 || info.MinHz > info.ClockHz || info.ClockHz > info.MaxHz)
            throw new ArgumentException("Invalid SPI INFO clock limits", nameof(info));
        if (ceilingHz < info.MinHz) throw new ArgumentOutOfRangeException(nameof(ceilingHz));
        return Clock(sequence, 0x41, ceilingHz, info);
    }

    private static ControlRequest Clock(ushort sequence, byte command, uint rateHz, SpiInfo? info)
    {
        byte[] payload = new byte[4];
        BinaryPrimitives.WriteUInt32LittleEndian(payload, rateHz);
        return new ControlRequest(sequence, command, payload, rateHz, info);
    }

    public static ControlRequest Reset(ushort sequence, ChannelFamily family) =>
        new(sequence, family switch
        {
            ChannelFamily.I2c => 0x22,
            ChannelFamily.Spi => 0x42,
            _ => throw new ArgumentOutOfRangeException(nameof(family))
        }, []);

    public static ControlRequest ConfigureSpi(ushort sequence, SpiConfiguration configuration, SpiInfo info)
    {
        ArgumentNullException.ThrowIfNull(configuration);
        ArgumentNullException.ThrowIfNull(info);
        if (info.CsCount is < 1 or > 8 || info.MaxExchange == 0 || info.MaxWrite == 0
            || info.MaxRead == 0 || info.OperationMs == 0 || info.MinHz == 0)
            throw new ArgumentException("Invalid SPI INFO limits", nameof(info));
        byte polarity = configuration.CsPolarityMask, settings = configuration.Settings;
        byte wordDelay = configuration.WordDelayUs;
        ushort postDelay = configuration.PostTransferDelayUs;
        if ((polarity >> info.CsCount) != 0 || (settings & 0xfc) != 0 || wordDelay == 0xff)
            throw new ArgumentException("Invalid SPI configuration", nameof(configuration));
        byte features = info.ConfigFeatures;
        if (((features & 1) == 0 && polarity != info.CsPolarityMask)
            || ((features & 2) == 0 && (settings & 1) != 0)
            || ((features & 4) == 0 && (settings & 2) != 0)
            || ((features & 8) == 0 && postDelay != 0)
            || ((features & 16) == 0 && wordDelay != 0))
            throw new NotSupportedException("SPI configuration is not supported");
        ulong bytes = (ulong)Math.Min((int)info.MaxExchange, info.MaxWrite + info.MaxRead);
        ulong delay = postDelay + (bytes - 1) * wordDelay;
        if ((ulong)info.OperationMs * 1000 * info.MinHz < 8_000_000UL * bytes + delay * info.MinHz)
            throw new ArgumentException("SPI configuration exceeds the timing limit", nameof(configuration));
        byte[] payload = [polarity, settings, 0, 0, wordDelay];
        BinaryPrimitives.WriteUInt16LittleEndian(payload.AsSpan(2), postDelay);
        return new ControlRequest(sequence, 0x43, payload);
    }

    public byte[] Encode()
    {
        byte[] message = new byte[10 + _payload.Length];
        new TransferHeader(Sequence, _command, 0, 0, 0, 0).Write(message);
        _payload.CopyTo(message, 10);
        return message;
    }

    public ControlResult ParseResponse(ReadOnlySpan<byte> message)
    {
        var header = TransferHeader.Parse(message);
        Wire.Require(header.Sequence == Sequence && header.Command == _command && header.Target == 0
            && header.WriteCount == 0 && header.ReadCount == 0, "Invalid control response header");
        byte status = header.Status;
        bool allowed = status is 0 or 1 or 8 or 9 or 0x0a or 0x13 or 0x14 or 0x15
            || (status == 4 && _command is 0x21 or 0x43)
            || (status == 5 && _command is 0x21 or 0x41 or 0x43)
            || (status == 6 && _command == 0x43);
        Wire.Require(allowed, "Invalid control response status");
        Wire.Require(message.Length == 10 + (status == 0 ? _payload.Length : 0),
            "Invalid control response length");
        if (status != 0) return new ControlResult(status, null);
        if (_command == 0x43)
            Wire.Require(message[10..].SequenceEqual(_payload), "SPI configuration response does not echo request");
        if (_command == 0x21 || _command == 0x41)
        {
            uint committed = BinaryPrimitives.ReadUInt32LittleEndian(message[10..]);
            if (_command == 0x21)
                Wire.Require(committed == _requestedHz, "I2C clock response does not match request");
            else
            {
                var info = _spiInfo!;
                Wire.Require(committed >= info.MinHz && committed <= Math.Min(_requestedHz, info.MaxHz)
                    && (_requestedHz < info.MaxHz || committed == info.MaxHz)
                    && (info.ClockHz > _requestedHz || committed >= info.ClockHz),
                    "Invalid SPI clock response");
            }
            return new ControlResult(status, committed);
        }
        return new ControlResult(status, null);
    }
}
