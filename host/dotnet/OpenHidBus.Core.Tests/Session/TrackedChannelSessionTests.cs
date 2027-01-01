// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public class TrackedChannelSessionTests
{
    private sealed class FakeBackend : IChannelStreamBackend
    {
        private Action<ReadOnlyMemory<byte>>? _input;
        private Action<Exception>? _failure;
        internal readonly List<byte[]> Writes = [];
        internal Func<byte[], Task<OutputDelivery>> Submit = _ => Task.FromResult(new OutputDelivery(true));
        internal int DisposeCount;
        internal bool FailStart;
        internal bool FailDispose;
        public bool SupportsOutputInputInitiationOrdering { get; set; } = true;
        public bool SupportsFragmentedOutput { get; set; } = true;

        public void Start(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure)
        {
            if (FailStart) throw new IOException("start failed");
            _input = input;
            _failure = failure;
        }

        public Task<OutputDelivery> SubmitOutput(ReadOnlyMemory<byte> report)
        {
            byte[] copy = report.ToArray();
            Writes.Add(copy);
            return Submit(copy);
        }

        public void Dispose()
        {
            DisposeCount++;
            if (FailDispose) throw new IOException("dispose failed");
        }
        internal void Input(byte[] report) => _input!(report);
        internal void Disconnect() => _failure!(new IOException("disconnected"));
    }

    private static TrackedChannelSession Session(FakeBackend backend) =>
        new(backend, [(0x21, 100), (0x41, 100)],
            new Dictionary<byte, ushort> { [0x21] = 0, [0x41] = 0 });

    private sealed class FailingClock : ISessionClock
    {
        internal bool Fail;
        public TimeSpan Now => Fail ? throw new IOException("clock failed") : TimeSpan.Zero;
        public long SuspendEpoch => 0;
    }

    private static EncodedChannelRequest<byte[]> Request(ushort sequence, byte command = 0x20, int length = 10)
    {
        byte[] message = new byte[length];
        System.Buffers.Binary.BinaryPrimitives.WriteUInt16LittleEndian(message, sequence);
        message[2] = command;
        return new EncodedChannelRequest<byte[]>(message, response => response);
    }

    [Fact]
    public async Task ResponseBeforeWriteCompletionRemainsProvisional()
    {
        var backend = new FakeBackend();
        var completion = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
        backend.Submit = frame =>
        {
            backend.Input(frame);
            return completion.Task;
        };
        var session = Session(backend);
        Task<TrackedChannelResult<byte[]>> operation = session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromSeconds(2), _ => { }, () => { });
        Assert.False(operation.IsCompleted);
        completion.SetResult(new OutputDelivery(true));
        var result = await operation;
        Assert.Equal(0x20, result.Result[2]);
        Assert.Null(result.InfoError);
        Assert.Single(backend.Writes);
    }

    [Theory]
    [InlineData(14, 120)]
    [InlineData(61, 140)]
    [InlineData(1022, 460)]
    public void DeliveryAllowanceAccountsForAllMaximumOutputAndInputFrames(int maximum, int milliseconds)
    {
        using var session = Session(new FakeBackend());
        Assert.Equal(TimeSpan.FromMilliseconds(milliseconds),
            session.ResponseAllowance(maximum, TimeSpan.Zero));
        Assert.Equal(TimeSpan.FromMilliseconds(milliseconds + 7),
            session.ResponseAllowance(maximum, TimeSpan.FromMilliseconds(7)));
    }

    [Fact]
    public async Task EarlyInputStopsLaterFragmentsAndAttemptsInfo()
    {
        var backend = new FakeBackend();
        backend.Submit = frame =>
        {
            byte[] response = Request(1).Message;
            backend.Input(Assert.Single(Frames.Fragment(frame[0], response, 100)));
            return Task.FromResult(new OutputDelivery(true));
        };
        var session = Session(backend);
        bool infoAttempted = false;
        await Assert.ThrowsAsync<CompletionUnknownException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence, length: 61), TimeSpan.FromSeconds(2),
            _ => { }, () => infoAttempted = true));
        Assert.True(infoAttempted);
        Assert.Single(backend.Writes);
    }

    [Fact]
    public async Task BackendWithoutFragmentOrderingRefusesFragmentedRequestBeforeOutput()
    {
        var backend = new FakeBackend { SupportsFragmentedOutput = false };
        backend.Submit = frame =>
        {
            backend.Input(Assert.Single(Frames.Fragment(frame[0], Request(1).Message, 100)));
            return Task.FromResult(new OutputDelivery(true));
        };
        using var session = Session(backend);
        await Assert.ThrowsAsync<NotSupportedException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence, length: 61), TimeSpan.FromSeconds(2), _ => { }, () => { }));
        Assert.Empty(backend.Writes);
        var result = await session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromSeconds(2), _ => { }, () => { });
        Assert.Equal((ushort)1, System.Buffers.Binary.BinaryPrimitives.ReadUInt16LittleEndian(result.Result));
        Assert.Single(backend.Writes);
    }

    [Fact]
    public async Task BackendWithoutInputOutputOrderingRefusesBeforeReservingOrWriting()
    {
        var backend = new FakeBackend { SupportsOutputInputInitiationOrdering = false };
        backend.Submit = frame =>
        {
            backend.Input(frame);
            return Task.FromResult(new OutputDelivery(true));
        };
        using var session = Session(backend);

        await Assert.ThrowsAsync<NotSupportedException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromSeconds(2), _ => { }, () => { }));

        Assert.Empty(backend.Writes);
        backend.SupportsOutputInputInitiationOrdering = true;
        var result = await session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromSeconds(2), _ => { }, () => { });
        Assert.Equal((ushort)1, System.Buffers.Binary.BinaryPrimitives.ReadUInt16LittleEndian(result.Result));
        Assert.Single(backend.Writes);
    }

    [Fact]
    public async Task FragmentedRequestWaitsForEachWriteAndReconcilesEnd()
    {
        var backend = new FakeBackend();
        var firstWrite = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
        var endWrite = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
        var endStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        backend.Submit = frame =>
        {
            if (frame[2] == 0) return firstWrite.Task;
            backend.Input(Assert.Single(Frames.Fragment(frame[0], Request(1).Message, 100)));
            endStarted.SetResult();
            return endWrite.Task;
        };
        var session = Session(backend);
        var operation = session.ExchangeAsync(
            0x21, sequence => Request(sequence, length: 61), TimeSpan.FromSeconds(2), _ => { }, () => { });
        Assert.Single(backend.Writes);
        firstWrite.SetResult(new OutputDelivery(true));
        await endStarted.Task.WaitAsync(TimeSpan.FromSeconds(2));
        Assert.False(operation.IsCompleted);
        endWrite.SetResult(new OutputDelivery(true));
        Assert.Equal(0x20, (await operation).Result[2]);
        Assert.Equal(new byte[] { 1, 2 }, backend.Writes.Select(frame => frame[1]).ToArray());
    }

    [Fact]
    public async Task CommittedControlResultSurvivesFailedInfoCheck()
    {
        var backend = new FakeBackend();
        backend.Submit = frame =>
        {
            backend.Input(frame);
            return Task.FromResult(new OutputDelivery(true));
        };
        var session = Session(backend);
        var result = await session.ExchangeAsync(0x21, sequence =>
        {
            var request = ControlRequest.I2cClock(sequence, 100_000);
            return new EncodedChannelRequest<ControlResult>(request.Encode(), response => request.ParseResponse(response));
        }, TimeSpan.FromSeconds(2), _ => throw new IOException("INFO failed"), () => { });
        Assert.Equal(0, result.Result.Status);
        Assert.Equal(100_000u, result.Result.ClockHz);
        Assert.IsType<IOException>(result.InfoError);
        await Assert.ThrowsAsync<InvalidOperationException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromSeconds(2), _ => { }, () => { }));
    }

    [Fact]
    public async Task TimeoutQuarantinesTheSessionWhenEarlierTrafficMayStillArrive()
    {
        var backend = new FakeBackend();
        var session = Session(backend);
        int infoReads = 0;
        await Assert.ThrowsAsync<CompletionUnknownException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromMilliseconds(50), _ => { }, () => infoReads++));
        Assert.Equal(1, infoReads);
        await Assert.ThrowsAsync<InvalidOperationException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromSeconds(1), _ => { }, () => { }));
        await Assert.ThrowsAsync<InvalidOperationException>(() => session.ExchangeAsync(
            0x41, sequence => Request(sequence, 0x40), TimeSpan.FromSeconds(2), _ => { }, () => { }));
        Assert.Throws<InvalidOperationException>(() => session.BeginExternalSelect());
        Assert.Single(backend.Writes);
    }

    [Fact]
    public async Task ClockFailureAfterOutputQuarantinesTheSession()
    {
        var clock = new FailingClock();
        var backend = new FakeBackend();
        var pending = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
        backend.Submit = _ => { clock.Fail = true; return pending.Task; };
        using var session = new TrackedChannelSession(backend, [(0x21, 100)],
            new Dictionary<byte, ushort> { [0x21] = 0 }, clock: clock);
        var error = await Assert.ThrowsAsync<CompletionUnknownException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromSeconds(1), _ => { }, () => { }));
        Assert.Contains("clock failed", error.InnerException!.ToString());
        await Assert.ThrowsAsync<InvalidOperationException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromSeconds(1), _ => { }, () => { }));
        Assert.Single(backend.Writes);
        pending.SetResult(new OutputDelivery(true));
    }

    [Fact]
    public async Task ClockFailureBeforeRequestPreparationDoesNotReserveASequence()
    {
        var clock = new FailingClock { Fail = true };
        var backend = new FakeBackend();
        backend.Submit = frame =>
        {
            backend.Input(frame);
            return Task.FromResult(new OutputDelivery(true));
        };
        using var session = new TrackedChannelSession(backend, [(0x21, 100)],
            new Dictionary<byte, ushort> { [0x21] = 0 }, clock: clock);
        await Assert.ThrowsAsync<IOException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromSeconds(1), _ => { }, () => { }));
        Assert.Empty(backend.Writes);
        clock.Fail = false;
        var result = await session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromSeconds(1), _ => { }, () => { });
        Assert.Equal((ushort)1, System.Buffers.Binary.BinaryPrimitives.ReadUInt16LittleEndian(result.Result));
    }

    [Fact]
    public async Task DisconnectWakesAnOutstandingWriteAndPreservesInfoReadFailure()
    {
        var backend = new FakeBackend();
        var completion = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
        backend.Submit = _ => completion.Task;
        var session = Session(backend);
        var operation = session.ExchangeAsync(0x21, sequence => Request(sequence), TimeSpan.FromSeconds(2),
            _ => { }, () => throw new IOException("INFO failed"));
        backend.Disconnect();
        var error = await Assert.ThrowsAsync<CompletionUnknownException>(() => operation);
        var details = Assert.IsType<AggregateException>(error.InnerException);
        Assert.Contains(details.InnerExceptions, item => item is IOException { Message: "INFO failed" });
        Assert.Contains(details.InnerExceptions, item => item is CompletionUnknownException);
    }

    [Fact]
    public async Task UnresolvedFragmentNeverCausesAnEndOrReplacementWrite()
    {
        var backend = new FakeBackend();
        var completion = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
        backend.Submit = _ => completion.Task;
        var session = Session(backend);
        await Assert.ThrowsAsync<CompletionUnknownException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence, length: 61), TimeSpan.FromMilliseconds(50), _ => { }, () => { }));
        completion.SetResult(new OutputDelivery(true));
        await Assert.ThrowsAsync<InvalidOperationException>(() => session.ExchangeAsync(
            0x41, sequence => Request(sequence, 0x40), TimeSpan.FromSeconds(1), _ => { }, () => { }));
        Assert.Single(backend.Writes);
        Assert.Equal(1, backend.Writes[0][1]);
    }

    [Fact]
    public async Task UncertainEndIsNotReportedAsSuccessWhenAResponseArrives()
    {
        var backend = new FakeBackend();
        var completion = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
        backend.Submit = frame =>
        {
            backend.Input(frame);
            return completion.Task;
        };
        var session = Session(backend);
        await Assert.ThrowsAsync<CompletionUnknownException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromMilliseconds(50), _ => { }, () => { }));
        completion.SetResult(new OutputDelivery(true));
        await Assert.ThrowsAsync<InvalidOperationException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromSeconds(1), _ => { }, () => { }));
        Assert.Single(backend.Writes);
    }

    [Fact]
    public async Task ResponseCannotBeCommittedWhenDeliveryEvidenceExcludesAttribution()
    {
        var backend = new FakeBackend();
        backend.Submit = frame =>
        {
            backend.Input(frame);
            return Task.FromResult(new OutputDelivery(false));
        };
        var session = Session(backend);
        bool infoAttempted = false;
        var error = await Assert.ThrowsAsync<CompletionUnknownException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromMilliseconds(50), _ => { }, () => infoAttempted = true));
        Assert.True(infoAttempted);
        Assert.Contains(
            error.InnerException is AggregateException aggregate ? aggregate.InnerExceptions : [error.InnerException!],
            item => item is CompletionUnknownException);
        Assert.Single(backend.Writes);
    }

    [Fact]
    public async Task ClosingTheSessionWakesOutstandingRequestsAndRejectsNewOnes()
    {
        var backend = new FakeBackend();
        var completion = new TaskCompletionSource<OutputDelivery>(TaskCreationOptions.RunContinuationsAsynchronously);
        backend.Submit = _ => completion.Task;
        var session = Session(backend);
        var operation = session.ExchangeAsync(0x21, sequence => Request(sequence), TimeSpan.FromSeconds(2),
            _ => { }, () => { });
        session.Dispose();
        await Assert.ThrowsAsync<CompletionUnknownException>(() => operation);
        await Assert.ThrowsAsync<ObjectDisposedException>(() => session.ExchangeAsync(
            0x21, sequence => Request(sequence), TimeSpan.FromSeconds(1), _ => { }, () => { }));
        session.Dispose();
        Assert.Equal(1, backend.DisposeCount);
        Assert.Single(backend.Writes);
    }

    [Fact]
    public async Task ClosingDuringInfoCheckPreservesTheCommittedControlResult()
    {
        var backend = new FakeBackend();
        backend.Submit = frame =>
        {
            backend.Input(frame);
            return Task.FromResult(new OutputDelivery(true));
        };
        var session = Session(backend);
        using var started = new ManualResetEventSlim();
        using var finish = new ManualResetEventSlim();
        var operation = Task.Run(() => session.ExchangeAsync(0x21, sequence =>
        {
            var request = ControlRequest.I2cClock(sequence, 100_000);
            return new EncodedChannelRequest<ControlResult>(request.Encode(), response => request.ParseResponse(response));
        }, TimeSpan.FromSeconds(2), _ =>
        {
            started.Set();
            finish.Wait();
        }, () => { }));
        try
        {
            Assert.True(started.Wait(TimeSpan.FromSeconds(2)));
            session.Dispose();
        }
        finally { finish.Set(); }
        var result = await operation;
        Assert.Equal(0, result.Result.Status);
        Assert.IsType<InvalidOperationException>(result.InfoError);
    }

    [Fact]
    public void ResetBarrierWinningRejectsExternalSelectHandoffs()
    {
        var backend = new FakeBackend();
        using var session = Session(backend);

        session.BeginResetBarrier();

        Assert.Throws<InvalidOperationException>(() => session.BeginExternalSelect());
        Assert.Throws<InvalidOperationException>(() => session.BeginResetBarrier());
        Assert.Empty(backend.Writes);
    }

    [Fact]
    public async Task RefusedResetAssessmentReleasesBarrierWithoutFencing()
    {
        var backend = new FakeBackend();
        backend.Submit = frame =>
        {
            backend.Input(frame);
            return Task.FromResult(new OutputDelivery(true));
        };
        using var session = Session(backend);
        using (session.BeginResetAssessment())
        {
            Assert.Throws<InvalidOperationException>(() => session.BeginExternalSelect());
            Assert.Throws<InvalidOperationException>(() => session.BeginResetAssessment());
        }

        using (session.BeginExternalSelect()) { }
        var result = await session.ExchangeAsync(0x21, sequence => Request(sequence),
            TimeSpan.FromSeconds(2), _ => { }, () => { }).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal(0x20, result.Result[2]);
    }

    [Fact]
    public void ResetAssessmentDoesNotCommitAfterNewStreamFailure()
    {
        var backend = new FakeBackend();
        using var session = Session(backend);
        using var barrier = session.BeginResetAssessment();

        backend.Disconnect();

        Assert.Throws<InvalidOperationException>(barrier.Commit);
        barrier.Dispose();
        using var later = session.BeginResetAssessment();
        later.Commit();
    }

    [Fact]
    public async Task ExternalSelectWinningRefusesResetWithoutFencingOrHoldingAdmission()
    {
        var backend = new FakeBackend();
        backend.Submit = frame =>
        {
            backend.Input(frame);
            return Task.FromResult(new OutputDelivery(true));
        };
        using var session = Session(backend);
        using var lease = session.BeginExternalSelect();

        Assert.Throws<InvalidOperationException>(() => session.BeginResetBarrier());

        var result = await session.ExchangeAsync(0x21, sequence => Request(sequence),
            TimeSpan.FromSeconds(2), _ => { }, () => { }).WaitAsync(TimeSpan.FromSeconds(3));
        Assert.Equal(0x20, result.Result[2]);
        Assert.Null(result.InfoError);
        Assert.Single(backend.Writes);
        using (session.BeginExternalSelect()) { }
        Assert.Throws<InvalidOperationException>(() => session.BeginResetBarrier());

        lease.Dispose();
        session.BeginResetBarrier();
        Assert.Throws<InvalidOperationException>(() => session.BeginExternalSelect());
    }

    [Fact]
    public void ResetRequiresEveryExternalSelectLeaseToBeReleasedIdempotently()
    {
        using var session = Session(new FakeBackend());
        using var first = session.BeginExternalSelect();
        using var second = session.BeginExternalSelect();
        Assert.Throws<InvalidOperationException>(() => session.BeginResetBarrier());

        Parallel.For(0, 8, _ => first.Dispose());
        Assert.Throws<InvalidOperationException>(() => session.BeginResetBarrier());

        second.Dispose();
        second.Dispose();
        session.BeginResetBarrier();
        Assert.Throws<InvalidOperationException>(() => session.BeginExternalSelect());
    }

    [Fact]
    public void ExternalSelectLeasesCanBeReleasedAfterSessionClose()
    {
        var backend = new FakeBackend();
        using var session = Session(backend);
        using var first = session.BeginExternalSelect();
        using var second = session.BeginExternalSelect();

        session.Dispose();

        Parallel.For(0, 8, _ => first.Dispose());
        second.Dispose();
        second.Dispose();
        Assert.Throws<ObjectDisposedException>(() => session.BeginExternalSelect());
        Assert.Throws<ObjectDisposedException>(() => session.BeginResetBarrier());
        Assert.Equal(1, backend.DisposeCount);
    }

    [Fact]
    public void FailedStreamRejectsExternalSelectHandoffs()
    {
        var backend = new FakeBackend();
        using var session = Session(backend);
        backend.Disconnect();

        Assert.Throws<InvalidOperationException>(() => session.BeginExternalSelect());
    }

    [Fact]
    public async Task ConcurrentResetAndExternalSelectCannotBothWin()
    {
        for (int attempt = 0; attempt < 32; attempt++)
        {
            using var session = Session(new FakeBackend());
            using var start = new SemaphoreSlim(0, 2);
            IDisposable? lease = null;
            var selection = Task.Run(async () =>
            {
                await start.WaitAsync();
                return Record.Exception(() => lease = session.BeginExternalSelect());
            });
            var reset = Task.Run(async () =>
            {
                await start.WaitAsync();
                return Record.Exception(() => session.BeginResetBarrier());
            });
            start.Release(2);
            var outcomes = await Task.WhenAll(selection, reset).WaitAsync(TimeSpan.FromSeconds(3));
            using (lease)
            {
                if (outcomes[0] is null)
                {
                    Assert.NotNull(lease);
                    Assert.IsType<InvalidOperationException>(outcomes[1]);
                }
                else
                {
                    Assert.IsType<InvalidOperationException>(outcomes[0]);
                    Assert.Null(outcomes[1]);
                    Assert.Null(lease);
                }
            }
        }
    }

    [Fact]
    public void FailedBackendStartPreservesCleanupFailure()
    {
        var backend = new FakeBackend { FailStart = true, FailDispose = true };
        var error = Assert.Throws<AggregateException>(() => Session(backend));
        Assert.Equal(new[] { "start failed", "dispose failed" },
            error.InnerExceptions.Select(item => item.Message).ToArray());
        Assert.Equal(1, backend.DisposeCount);
    }
}
