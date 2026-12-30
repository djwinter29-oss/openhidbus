// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Host;
using OpenHidBus.Protocol;
using OpenHidBus.Protocol.V1;

namespace OpenHidBus.Core.Tests;

public class PendingChannelResponseTests
{
    private static readonly byte[] Message = Convert.FromHexString("01002000000000005000");

    private static PendingChannelResponse<byte[]> Pending() =>
        new(0x21, 64, message => message);

    private static byte[] Frame() => Assert.Single(Frames.Fragment(0x21, Message, 64));

    [Fact]
    public void InputBeforeEndHandoffPreventsSubmission()
    {
        var pending = Pending();
        Assert.Throws<CompletionUnknownException>(() => pending.Feed(Frame()));
        bool submitted = false;
        Assert.Throws<CompletionUnknownException>(() => pending.HandoffEnd(() => submitted = true));
        Assert.False(submitted);
    }

    [Fact]
    public void InputObservedBeforeHandoffIsRejectedEvenIfDispatchedAfterward()
    {
        long events = 0;
        long Next() => Interlocked.Increment(ref events);
        var pending = new PendingChannelResponse<byte[]>(0x21, 64, message => message, Next);
        long observed = Next();
        pending.HandoffEnd(() => { });
        Assert.Throws<CompletionUnknownException>(() => pending.FeedObserved(Frame(), observed));
    }

    [Fact]
    public void ResponseIsProvisionalUntilEndSubmissionIsTerminal()
    {
        var pending = Pending();
        pending.HandoffEnd(() => { });
        pending.Feed(Frame());
        Assert.False(pending.TryGetResult(out _));
        pending.CompleteEndSubmission(couldHaveCompletedBeforeResponse: true);
        Assert.True(pending.TryGetResult(out byte[]? result));
        Assert.Equal(Message, result);
    }

    [Fact]
    public void TerminalEvidenceCanExcludeProvisionalResponse()
    {
        var pending = Pending();
        pending.HandoffEnd(() => { });
        pending.Feed(Frame());
        Assert.Throws<CompletionUnknownException>(() =>
            pending.CompleteEndSubmission(couldHaveCompletedBeforeResponse: false));
        Assert.Throws<CompletionUnknownException>(() => pending.TryGetResult(out _));
    }

    [Fact]
    public void TerminalEvidenceCanExcludeALaterResponse()
    {
        var pending = Pending();
        pending.HandoffEnd(() => { });
        pending.CompleteEndSubmission(couldHaveCompletedBeforeResponse: false);
        Assert.Throws<CompletionUnknownException>(() => pending.Feed(Frame()));
        Assert.Throws<CompletionUnknownException>(() => pending.TryGetResult(out _));
    }

    [Fact]
    public void TerminalSubmissionCanPrecedeResponse()
    {
        var pending = Pending();
        pending.HandoffEnd(() => { });
        pending.CompleteEndSubmission(couldHaveCompletedBeforeResponse: true);
        Assert.False(pending.TryGetResult(out _));
        pending.Feed(Frame());
        Assert.True(pending.TryGetResult(out byte[]? result));
        Assert.Equal(Message, result);
    }

    [Fact]
    public void InvalidInputAndSubmissionFailuresPreserveTheirCauses()
    {
        var pending = Pending();
        pending.HandoffEnd(() => { });
        byte[] frame = Frame();
        frame[2] = 1;
        var invalid = Assert.Throws<CompletionUnknownException>(() => pending.Feed(frame));
        Assert.IsType<OhbpFormatException>(invalid.InnerException);
        Assert.Throws<CompletionUnknownException>(() => pending.TryGetResult(out _));

        pending = Pending();
        var failure = Assert.Throws<CompletionUnknownException>(() =>
            pending.HandoffEnd(() => throw new IOException("write failed")));
        Assert.Equal("write failed", failure.InnerException!.Message);
        pending.Feed(Frame());
        Assert.False(pending.TryGetResult(out _));
        pending.Abandon();
        Assert.Throws<CompletionUnknownException>(() => pending.TryGetResult(out _));
    }

    [Fact]
    public void AbandonmentNeverReturnsALateResponseAsTheCallerResult()
    {
        var pending = Pending();
        pending.HandoffEnd(() => { });
        pending.Feed(Frame());
        pending.Abandon();
        Assert.Throws<CompletionUnknownException>(() => pending.TryGetResult(out _));
        Assert.False(pending.TryGetReconciledResult(out _));
        pending.CompleteEndSubmission(true);
        Assert.True(pending.TryGetReconciledResult(out byte[]? result));
        Assert.Equal(Message, result);
        Assert.Throws<CompletionUnknownException>(() => pending.TryGetResult(out _));
    }

    [Fact]
    public void LateResponseCanBeReconciledOnlyInternally()
    {
        var pending = Pending();
        pending.HandoffEnd(() => { });
        pending.Abandon();
        pending.CompleteEndSubmission(true);
        pending.Feed(Frame());
        Assert.True(pending.TryGetReconciledResult(out byte[]? result));
        Assert.Equal(Message, result);
        Assert.Throws<CompletionUnknownException>(() => pending.TryGetResult(out _));
    }
}
