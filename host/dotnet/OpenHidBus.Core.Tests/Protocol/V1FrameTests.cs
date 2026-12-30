// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol;
using OpenHidBus.Protocol.V1;

namespace OpenHidBus.Core.Tests;

public class V1FrameTests
{
    [Theory]
    [InlineData(10)]
    [InlineData(60)]
    [InlineData(61)]
    [InlineData(1022)]
    public void FragmentsAndReassemblesAtBoundaries(int length)
    {
        byte[] message = Enumerable.Range(0, length).Select(i => (byte)i).ToArray();
        var frames = Frames.Fragment(0x21, message, 1022);
        Assert.All(frames, frame => Assert.Equal(64, frame.Length));
        Assert.Equal(0x01, frames[0][1] & 1);
        Assert.Equal(0x02, frames[^1][1] & 2);
        if (length == 60)
        {
            Assert.Single(frames);
            Assert.Equal(new byte[] { 0x21, 3, 0, 60 }, frames[0][..4]);
        }
        if (length == 61)
        {
            Assert.Equal(2, frames.Count);
            Assert.Equal(new byte[] { 0x21, 1, 0, 60 }, frames[0][..4]);
            Assert.Equal(new byte[] { 0x21, 2, 1, 1 }, frames[1][..4]);
        }
        var reassembler = new ResponseReassembler(0x21, 1022);
        for (int i = 0; i < frames.Count - 1; i++)
            Assert.Null(reassembler.Feed(frames[i]));
        Assert.Equal(message, reassembler.Feed(frames[^1]));
        Assert.Throws<InvalidOperationException>(() => reassembler.Feed(frames[^1]));
    }

    [Fact]
    public void RejectsMalformedFramesAndPermanentlyInvalidatesReassembler()
    {
        byte[] message = new byte[61];
        var frames = Frames.Fragment(0x41, message, 128);
        frames[1][2] = 2;
        var reassembler = new ResponseReassembler(0x41, 128);
        Assert.Null(reassembler.Feed(frames[0]));
        Assert.Throws<OhbpFormatException>(() => reassembler.Feed(frames[1]));
        Assert.Throws<InvalidOperationException>(() => reassembler.Feed(frames[0]));
    }

    [Fact]
    public void RejectsIncompleteMessageAtAdvertisedLimit()
    {
        var frame = Frames.Fragment(0x21, new byte[60], 60)[0];
        frame[1] = 1;
        var reassembler = new ResponseReassembler(0x21, 60);
        Assert.Throws<OhbpFormatException>(() => reassembler.Feed(frame));
    }

    [Fact]
    public void EncodesKnownSingleFrameAndIgnoresReceivedPadding()
    {
        byte[] message = Convert.FromHexString("01002000010000005000ab");
        var frames = Frames.Fragment(0x21, message, 64);
        byte[] expected = new byte[64];
        Convert.FromHexString("2103000b01002000010000005000ab").CopyTo(expected, 0);
        Assert.Equal(expected, Assert.Single(frames));
        expected[63] = 0x7f;
        Assert.Equal(message, new ResponseReassembler(0x21, 64).Feed(expected));
    }
}
