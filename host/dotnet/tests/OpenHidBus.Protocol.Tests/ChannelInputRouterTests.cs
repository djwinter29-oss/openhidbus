// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Host;
using OpenHidBus.Protocol.V1;

namespace OpenHidBus.Protocol.Tests;

public class ChannelInputRouterTests
{
    private static readonly byte[] Message = Convert.FromHexString("01002000000000005000");

    private static ChannelInputRouter Router() => new([(0x21, 64), (0x41, 64)],
        new Dictionary<byte, ushort> { [0x21] = 0, [0x41] = 0 });
    private static byte[] Frame(byte id)
    {
        byte[] response = Message.ToArray();
        response[2] = id < 0x40 ? (byte)0x20 : (byte)0x40;
        return Assert.Single(Frames.Fragment(id, response, 64));
    }
    private static PendingChannelResponse<byte[]> Start(ChannelInputRouter router, byte id) =>
        router.Prepare(id, sequence =>
        {
            byte[] request = Message.ToArray();
            System.Buffers.Binary.BinaryPrimitives.WriteUInt16LittleEndian(request, sequence);
            request[2] = id < 0x40 ? (byte)0x20 : (byte)0x40;
            return new EncodedChannelRequest<byte[]>(request, message => message);
        }).Response;

    private static PreparedChannelRequest<ControlResult> PrepareClock(ChannelInputRouter router) =>
        router.Prepare(0x21, sequence =>
        {
            var request = ControlRequest.I2cClock(sequence, 100_000);
            return new EncodedChannelRequest<ControlResult>(request.Encode(), response => request.ParseResponse(response));
        });

    [Fact]
    public void SequenceHistoryIsRequiredAndWrapsWithoutZero()
    {
        Assert.Throws<ArgumentException>(() =>
            new ChannelInputRouter([(0x21, 64)], new Dictionary<byte, ushort>()));
        var router = new ChannelInputRouter([(0x21, 64)],
            new Dictionary<byte, ushort> { [0x21] = ushort.MaxValue });
        var first = PrepareClock(router);
        Assert.Equal(1, first.Sequence);
        router.HandoffEnd(0x21, first.Response, () => { });
        first.Response.CompleteEndSubmission(true);
        router.Dispatch(Assert.Single(first.Frames));
        Assert.True(router.TryTakeResult(0x21, first.Response, false, out _));
        router.ConfirmInfo(0x21, () => { });
        Assert.Equal(2, PrepareClock(router).Sequence);
    }

    [Fact]
    public void InvalidRequestDoesNotConsumeSequenceOrRegisterOutput()
    {
        var router = Router();
        Assert.Throws<ArgumentException>(() => router.Prepare(0x21, _ =>
            new EncodedChannelRequest<byte[]>(new byte[10], message => message)));
        Assert.Equal(1, PrepareClock(router).Sequence);
    }

    [Fact]
    public void InputObservedBeforeRegistrationCannotBecomeTheNewResponse()
    {
        var router = Router();
        long observed = router.ObserveInput();
        Assert.Throws<InvalidOperationException>(() => PrepareClock(router));
        Assert.Throws<CompletionUnknownException>(() =>
            router.DispatchObserved(Frame(0x21), observed));
        Assert.Throws<InvalidOperationException>(() => PrepareClock(router));
    }

    [Fact]
    public void UndispatchedEarlyInputPreventsEndSubmission()
    {
        var router = Router();
        var pending = Start(router, 0x21);
        long observed = router.ObserveInput();
        bool submitted = false;
        Assert.Throws<InvalidOperationException>(() =>
            router.HandoffEnd(0x21, pending, () => submitted = true));
        Assert.False(submitted);
        Assert.Throws<CompletionUnknownException>(() => router.DispatchObserved(Frame(0x21), observed));
        Assert.Throws<InvalidOperationException>(() =>
            router.HandoffEnd(0x21, pending, () => submitted = true));
        Assert.False(submitted);
    }

    [Fact]
    public void InputObservationsMustBeDispatchedInOrder()
    {
        var router = Router();
        long first = router.ObserveInput();
        long second = router.ObserveInput();
        Assert.Throws<InvalidOperationException>(() => router.DispatchObserved([0x7f], second));
        Assert.Throws<CompletionUnknownException>(() => router.DispatchObserved([0x7f], first));
        Assert.Throws<CompletionUnknownException>(() => router.DispatchObserved([0x7f], second));
    }

    [Fact]
    public void UndispatchedInputPreventsCommittingAPreviousResponse()
    {
        var router = Router();
        var request = PrepareClock(router);
        router.HandoffEnd(0x21, request.Response, () => { });
        request.Response.CompleteEndSubmission(true);
        router.Dispatch(Assert.Single(request.Frames));
        long observed = router.ObserveInput();
        Assert.False(router.TryTakeResult(0x21, request.Response, false, out _));
        Assert.Throws<CompletionUnknownException>(() => router.DispatchObserved([0x7f], observed));
        Assert.Throws<CompletionUnknownException>(() =>
            router.TryTakeResult(0x21, request.Response, false, out _));
    }

    [Fact]
    public void UncertainNonEndFragmentBlocksLaterOutputUntilResolved()
    {
        var router = Router();
        var request = router.Prepare(0x21, sequence =>
        {
            byte[] message = new byte[61];
            System.Buffers.Binary.BinaryPrimitives.WriteUInt16LittleEndian(message, sequence);
            message[2] = 0x20;
            return new EncodedChannelRequest<byte[]>(message, response => response);
        });
        var pending = request.Response;
        Assert.Throws<InvalidOperationException>(() => router.HandoffEnd(0x21, pending, () => { }));
        Assert.Throws<ArgumentNullException>(() => router.HandoffFragment(0x21, pending, null!));
        router.HandoffFragment(0x21, pending, () => { });
        Assert.Throws<InvalidOperationException>(() => router.HandoffEnd(0x21, pending, () => { }));
        pending.CompleteFragment(false);
        Assert.Throws<InvalidOperationException>(() => router.HandoffEnd(0x21, pending, () => { }));
        pending.CompleteFragment(true);
        router.HandoffEnd(0x21, pending, () => { });
    }

    [Fact]
    public void ThrowingFragmentSubmissionRemainsUncertainUntilDeliveryIsProven()
    {
        var router = Router();
        var request = router.Prepare(0x21, sequence =>
        {
            byte[] message = new byte[61];
            System.Buffers.Binary.BinaryPrimitives.WriteUInt16LittleEndian(message, sequence);
            message[2] = 0x20;
            return new EncodedChannelRequest<byte[]>(message, response => response);
        });
        var error = Assert.Throws<CompletionUnknownException>(() =>
            router.HandoffFragment(0x21, request.Response, () => throw new IOException("submission failed")));
        Assert.IsType<IOException>(error.InnerException);
        Assert.Throws<InvalidOperationException>(() => router.HandoffEnd(0x21, request.Response, () => { }));
        request.Response.CompleteFragment(true);
        router.HandoffEnd(0x21, request.Response, () => { });
    }

    [Fact]
    public void IndependentlyRoutesResponsesAndGatesPostCommandInfo()
    {
        var router = Router();
        var i2c = Start(router, 0x21);
        var spi = Start(router, 0x41);
        router.HandoffEnd(0x21, i2c, () => { });
        router.HandoffEnd(0x41, spi, () => { });
        router.Dispatch(Frame(0x41));
        router.Dispatch(Frame(0x21));
        i2c.CompleteEndSubmission(true);
        spi.CompleteEndSubmission(true);
        Assert.True(router.TryTakeResult(0x21, i2c, true, out byte[]? first));
        Assert.Equal(Message, first);
        Assert.True(router.TryTakeResult(0x41, spi, false, out byte[]? second));
        Assert.Equal(Frame(0x41)[4..14], second);
        Assert.Throws<InvalidOperationException>(() => Start(router, 0x21));
        router.ConfirmInfo(0x21, () => { });
        _ = Start(router, 0x21);
    }

    [Fact]
    public void FailureOnOneChannelDoesNotInvalidateAnother()
    {
        var router = Router();
        var first = Start(router, 0x21);
        Assert.Throws<CompletionUnknownException>(() => router.Dispatch(Frame(0x21)));
        Assert.Throws<CompletionUnknownException>(() => first.TryGetResult(out _));
        router.Dispatch(Frame(0x21));
        var second = Start(router, 0x41);
        router.HandoffEnd(0x41, second, () => { });
        second.CompleteEndSubmission(true);
        router.Dispatch(Frame(0x41));
        Assert.True(router.TryTakeResult(0x41, second, false, out _));
    }

    [Fact]
    public void UnidentifiableInputFailsAllOutstandingRequests()
    {
        var router = Router();
        var first = Start(router, 0x21);
        var second = Start(router, 0x41);
        Assert.Throws<CompletionUnknownException>(() => router.Dispatch([0x7f]));
        Assert.Throws<CompletionUnknownException>(() => first.TryGetResult(out _));
        Assert.Throws<CompletionUnknownException>(() => second.TryGetResult(out _));
        Assert.Throws<InvalidOperationException>(() => Start(router, 0x21));
    }

    [Theory]
    [InlineData(0)]
    [InlineData(2)]
    [InlineData(8)]
    public void MismatchedResponseCannotBeAcceptedByAPermissiveParser(int offset)
    {
        var router = Router();
        var pending = Start(router, 0x21);
        router.HandoffEnd(0x21, pending, () => { });
        pending.CompleteEndSubmission(true);
        byte[] response = Message.ToArray();
        response[offset] ^= 1;
        var error = Assert.Throws<CompletionUnknownException>(() =>
            router.Dispatch(Assert.Single(Frames.Fragment(0x21, response, 64))));
        Assert.IsType<OpenHidBus.Protocol.OhbpFormatException>(error.InnerException);
        Assert.Throws<CompletionUnknownException>(() => pending.TryGetResult(out _));
    }

    [Fact]
    public void TimedOutRequestRetainsLateEvidenceButCannotBeReused()
    {
        var router = Router();
        var pending = Start(router, 0x21);
        router.HandoffEnd(0x21, pending, () => { });
        router.Abandon(0x21);
        router.Dispatch(Frame(0x21));
        pending.CompleteEndSubmission(true);
        Assert.True(pending.TryGetReconciledResult(out byte[]? result));
        Assert.Equal(Message, result);
        Assert.Throws<CompletionUnknownException>(() => pending.TryGetResult(out _));
        Assert.Throws<InvalidOperationException>(() => Start(router, 0x21));
    }

    [Fact]
    public void FailedInfoCheckKeepsTheChannelBlockedWithoutLosingTheResult()
    {
        var router = Router();
        var pending = Start(router, 0x21);
        router.HandoffEnd(0x21, pending, () => { });
        pending.CompleteEndSubmission(true);
        router.Dispatch(Frame(0x21));
        Assert.True(router.TryTakeResult(0x21, pending, true, out byte[]? result));
        Assert.Throws<IOException>(() => router.ConfirmInfo(0x21, () => throw new IOException("read failed")));
        Assert.Equal(Message, result);
        Assert.Throws<InvalidOperationException>(() => Start(router, 0x21));
        router.ConfirmInfo(0x21, () => { });
        _ = Start(router, 0x21);
    }

    [Theory]
    [InlineData(0x13)]
    [InlineData(0x14)]
    public void ExecutionErrorRequiresInfoBeforeAnotherRequest(byte status)
    {
        var router = Router();
        var pending = Start(router, 0x21);
        router.HandoffEnd(0x21, pending, () => { });
        pending.CompleteEndSubmission(true);
        byte[] response = Message.ToArray();
        response[3] = status;
        router.Dispatch(Assert.Single(Frames.Fragment(0x21, response, 64)));
        Assert.True(router.TryTakeResult(0x21, pending, false, out byte[]? result));
        Assert.Equal(status, result![3]);
        Assert.Throws<InvalidOperationException>(() => Start(router, 0x21));
        router.ConfirmInfo(0x21, () => { });
        _ = Start(router, 0x21);
    }

    [Fact]
    public void InternalStatusPreservesResultButBlocksReuseEvenAfterInfo()
    {
        var router = Router();
        var pending = Start(router, 0x21);
        router.HandoffEnd(0x21, pending, () => { });
        pending.CompleteEndSubmission(true);
        byte[] response = Message.ToArray();
        response[3] = 0x15;
        router.Dispatch(Assert.Single(Frames.Fragment(0x21, response, 64)));
        Assert.True(router.TryTakeResult(0x21, pending, false, out byte[]? result));
        Assert.Equal(0x15, result![3]);
        router.ConfirmInfo(0x21, () => { });
        Assert.Throws<InvalidOperationException>(() => Start(router, 0x21));
    }

    [Fact]
    public void InternalFailureRequiresSuccessfulResetAndInfoBeforeReuse()
    {
        var router = Router();
        var pending = Start(router, 0x21);
        router.HandoffEnd(0x21, pending, () => { });
        pending.CompleteEndSubmission(true);
        byte[] response = Message.ToArray();
        response[3] = 0x15;
        router.Dispatch(Assert.Single(Frames.Fragment(0x21, response, 64)));
        Assert.True(router.TryTakeResult(0x21, pending, false, out _));
        router.ConfirmInfo(0x21, () => { });

        PreparedChannelRequest<ControlResult> Reset() => router.Prepare(0x21, sequence =>
        {
            var request = ControlRequest.Reset(sequence, ChannelFamily.I2c);
            return new EncodedChannelRequest<ControlResult>(request.Encode(), bytes => request.ParseResponse(bytes));
        }, recoveryReset: true);

        var busy = Reset();
        router.HandoffEnd(0x21, busy.Response, () => { });
        busy.Response.CompleteEndSubmission(true);
        byte[] busyFrame = Assert.Single(busy.Frames).ToArray();
        busyFrame[7] = 8;
        router.Dispatch(busyFrame);
        Assert.True(router.TryTakeResult(0x21, busy.Response, false, out ControlResult? busyResult));
        Assert.Equal(8, busyResult!.Status);
        Assert.Throws<InvalidOperationException>(() => Start(router, 0x21));

        var reset = Reset();
        router.HandoffEnd(0x21, reset.Response, () => { });
        reset.Response.CompleteEndSubmission(true);
        router.Dispatch(Assert.Single(reset.Frames));
        Assert.True(router.TryTakeResult(0x21, reset.Response, false, out _));
        Assert.Throws<InvalidOperationException>(() => Start(router, 0x21));
        router.ConfirmInfo(0x21, () => { });
        _ = Start(router, 0x21);
    }

    [Fact]
    public void InfoRequirementUsesWireStatusEvenIfParserModifiesItsBuffer()
    {
        var router = Router();
        var request = router.Prepare(0x21, sequence =>
        {
            byte[] message = Message.ToArray();
            System.Buffers.Binary.BinaryPrimitives.WriteUInt16LittleEndian(message, sequence);
            return new EncodedChannelRequest<byte[]>(message, response =>
            {
                response[3] = 0;
                return response;
            });
        });
        router.HandoffEnd(0x21, request.Response, () => { });
        request.Response.CompleteEndSubmission(true);
        byte[] response = Message.ToArray();
        response[3] = 0x13;
        router.Dispatch(Assert.Single(Frames.Fragment(0x21, response, 64)));
        Assert.True(router.TryTakeResult(0x21, request.Response, false, out _));
        Assert.Throws<InvalidOperationException>(() => Start(router, 0x21));
    }

    [Fact]
    public void ClockNotSetStopsOtherChannelsAndPreservesCurrentResult()
    {
        var router = Router();
        var first = Start(router, 0x21);
        var second = Start(router, 0x41);
        router.HandoffEnd(0x21, first, () => { });
        first.CompleteEndSubmission(true);
        byte[] response = Message.ToArray();
        response[3] = 0x0b;
        router.Dispatch(Assert.Single(Frames.Fragment(0x21, response, 64)));
        Assert.True(router.TryTakeResult(0x21, first, false, out byte[]? result));
        Assert.Equal(0x0b, result![3]);
        Assert.Throws<CompletionUnknownException>(() => second.TryGetResult(out _));
        Assert.Throws<InvalidOperationException>(() => Start(router, 0x21));
        Assert.Throws<InvalidOperationException>(() => Start(router, 0x41));
    }

    [Fact]
    public async Task InputFailureDuringInfoCheckCannotClearThePendingCheck()
    {
        var router = Router();
        var pending = Start(router, 0x21);
        router.HandoffEnd(0x21, pending, () => { });
        pending.CompleteEndSubmission(true);
        router.Dispatch(Frame(0x21));
        Assert.True(router.TryTakeResult(0x21, pending, true, out _));
        using var started = new ManualResetEventSlim();
        using var finish = new ManualResetEventSlim();
        Task verify = Task.Run(() => router.ConfirmInfo(0x21, () =>
        {
            started.Set();
            finish.Wait();
        }));
        try
        {
            Assert.True(started.Wait(TimeSpan.FromSeconds(5)));
            Assert.Throws<CompletionUnknownException>(() => router.Dispatch(Frame(0x21)));
        }
        finally { finish.Set(); }
        await Assert.ThrowsAsync<InvalidOperationException>(() => verify);
        Assert.Throws<InvalidOperationException>(() => Start(router, 0x21));
    }

    [Fact]
    public async Task OlderInfoCheckCannotSatisfyANewerCommand()
    {
        var router = Router();
        var first = PrepareClock(router);
        router.HandoffEnd(0x21, first.Response, () => { });
        first.Response.CompleteEndSubmission(true);
        router.Dispatch(Assert.Single(first.Frames));
        Assert.True(router.TryTakeResult(0x21, first.Response, false, out _));
        using var started = new ManualResetEventSlim();
        using var finish = new ManualResetEventSlim();
        Task stale = Task.Run(() => router.ConfirmInfo(0x21, () =>
        {
            started.Set();
            finish.Wait();
        }));
        try
        {
            Assert.True(started.Wait(TimeSpan.FromSeconds(5)));
            router.ConfirmInfo(0x21, () => { });
            var second = PrepareClock(router);
            router.HandoffEnd(0x21, second.Response, () => { });
            second.Response.CompleteEndSubmission(true);
            router.Dispatch(Assert.Single(second.Frames));
            Assert.True(router.TryTakeResult(0x21, second.Response, false, out _));
        }
        finally { finish.Set(); }
        await Assert.ThrowsAsync<InvalidOperationException>(() => stale);
        Assert.Throws<InvalidOperationException>(() => PrepareClock(router));
        router.ConfirmInfo(0x21, () => { });
        _ = PrepareClock(router);
    }
}
