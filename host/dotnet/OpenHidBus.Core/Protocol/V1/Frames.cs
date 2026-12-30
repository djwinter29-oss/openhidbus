// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Protocol.V1;

/// <summary>OHBP v1 channel frame encoding.</summary>
public static class Frames
{
    public static IReadOnlyList<byte[]> Fragment(byte reportId, ReadOnlySpan<byte> message, int maxMessageSize)
    {
        ValidateLimits(reportId, maxMessageSize);
        if (message.Length < 10 || message.Length > maxMessageSize)
            throw new ArgumentOutOfRangeException(nameof(message));
        var frames = new List<byte[]>();
        for (int offset = 0, index = 0; offset < message.Length; index++)
        {
            int length = Math.Min(60, message.Length - offset);
            byte[] frame = new byte[64];
            frame[0] = reportId;
            frame[1] = (byte)((offset == 0 ? 1 : 0) | (offset + length == message.Length ? 2 : 0));
            frame[2] = (byte)index;
            frame[3] = (byte)length;
            message.Slice(offset, length).CopyTo(frame.AsSpan(4));
            frames.Add(frame);
            offset += length;
        }
        return frames;
    }

    internal static void ValidateLimits(byte reportId, int maximum)
    {
        if ((reportId & 1) == 0 || !((reportId is >= 0x21 and <= 0x3f)
            || (reportId is >= 0x41 and <= 0x5f)))
            throw new ArgumentOutOfRangeException(nameof(reportId));
        if (maximum is < 14 or > 1022)
            throw new ArgumentOutOfRangeException(nameof(maximum));
    }
}

/// <summary>Reassembles one response; a framing failure permanently invalidates it.</summary>
public sealed class ResponseReassembler
{
    private readonly byte _reportId;
    private readonly int _maximum;
    private readonly List<byte> _data = [];
    private int _nextIndex;
    private bool _finished;

    public ResponseReassembler(byte reportId, int maxMessageSize)
    {
        Frames.ValidateLimits(reportId, maxMessageSize);
        _reportId = reportId;
        _maximum = maxMessageSize;
    }

    public byte[]? Feed(ReadOnlySpan<byte> report)
    {
        if (_finished)
            throw new InvalidOperationException("Response reassembler is no longer active");
        try
        {
            Wire.Require(report.Length == 64 && report[0] == _reportId, "Invalid response report");
            byte flags = report[1], index = report[2], length = report[3];
            bool start = (flags & 1) != 0, end = (flags & 2) != 0;
            Wire.Require((flags & 0xfc) == 0 && length is >= 1 and <= 60
                && (end || length == 60), "Invalid frame flags or length");
            Wire.Require(index == _nextIndex && start == (index == 0), "Invalid fragment sequence");
            int total = _data.Count + length;
            Wire.Require(total <= _maximum && (total != _maximum || end), "Response exceeds message limit");
            _data.AddRange(report.Slice(4, length).ToArray());
            _nextIndex++;
            if (!end)
                return null;
            Wire.Require(total >= 10, "Response is shorter than its message header");
            _finished = true;
            return _data.ToArray();
        }
        catch (OhbpFormatException)
        {
            _finished = true;
            throw;
        }
    }
}
