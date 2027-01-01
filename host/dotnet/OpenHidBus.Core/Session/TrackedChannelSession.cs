// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Threading.Channels;

namespace OpenHidBus.Host;

/// <summary>Backend contract for the internal tracked channel stream.</summary>
/// <remarks>
/// Input callbacks must be delivered in arrival order. When
/// <see cref="SupportsFragmentedOutput"/> is true they must also be ordered
/// with actual submission initiation. A successful
/// submission task proves that the report arrived exactly once in order and
/// cannot arrive again. For END it must also report whether the current or a
/// stale END could have completed the request before an already observed
/// response; if no response was observed by completion, that value must be
/// true for any later response. A fault or timeout makes no delivery claim. Starting a submission
/// must not block. The backend must continuously deliver Input and report
/// disconnects or proven loss through the failure callback.
/// </remarks>
internal interface IChannelStreamBackend : IDisposable
{
    bool SupportsOutputInputInitiationOrdering { get; }
    bool SupportsFragmentedOutput { get; }
    void Start(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure);
    Task<OutputDelivery> SubmitOutput(ReadOnlyMemory<byte> report);
}

internal sealed record TrackedChannelResult<T>(T Result, Exception? InfoError);

/// <summary>
/// Conservative single-request dispatcher for backends that satisfy
/// <see cref="IChannelStreamBackend"/>.
/// </summary>
internal sealed class TrackedChannelSession : IDisposable
{
    private static readonly TimeSpan WaitSlice = TimeSpan.FromMilliseconds(250);

    /// <summary>
    /// Fixed per-frame delivery allowance. HID backends cannot observe endpoint
    /// polling intervals, so this exceeds the protocol's 1 ms maximum to cover
    /// OS buffering and scheduling.
    /// </summary>
    private static readonly TimeSpan FrameAllowance = TimeSpan.FromMilliseconds(10);

    private readonly IChannelStreamBackend _backend;
    private readonly ISessionClock _clock;
    private readonly Action? _onUnavailable;
    private long _validatedEpoch;
    private readonly ChannelInputRouter _router;
    private readonly SemaphoreSlim _admission = new(1, 1);
    private readonly object _lifetimeGate = new();
    private readonly List<Task> _lateWrites = [];
    private readonly Dictionary<byte, I2cChannelCore> _i2cChannels = [];
    private readonly Dictionary<byte, SpiChannelCore> _spiChannels = [];
    private int _externalSelects;
    private bool _resetAssessing;
    private bool _quarantined;
    private bool _closed;
    private HostSession? _information;
    private readonly Channel<bool> _input = Channel.CreateBounded<bool>(new BoundedChannelOptions(1)
    {
        FullMode = BoundedChannelFullMode.DropWrite,
        SingleReader = true
    });
    private readonly TaskCompletionSource<CompletionUnknownException> _failure =
        new(TaskCreationOptions.RunContinuationsAsynchronously);

    internal TrackedChannelSession(IChannelStreamBackend backend,
        IEnumerable<(byte ReportId, int MaxMessageSize)> channels,
        IReadOnlyDictionary<byte, ushort> lastSequences, IEnumerable<byte>? unavailableReports = null,
        ISessionClock? clock = null, Action? onUnavailable = null)
    {
        ArgumentNullException.ThrowIfNull(backend);
        _backend = backend;
        _clock = clock ?? SystemSessionClock.Instance;
        _onUnavailable = onUnavailable;
        _validatedEpoch = _clock.SuspendEpoch;
        _router = new ChannelInputRouter(channels, lastSequences, unavailableReports);
        try
        {
            _backend.Start(Receive, Fail);
        }
        catch (Exception error)
        {
            try { _backend.Dispose(); }
            catch (Exception cleanup) { throw new AggregateException("Backend start and cleanup failed", error, cleanup); }
            throw;
        }
    }

    internal I2cChannelCore I2c(HostSession information, int channel, bool trustedHistory,
        TimeSpan deliveryAllowance)
    {
        EnsureOpen();
        ArgumentNullException.ThrowIfNull(information);
        if (deliveryAllowance < TimeSpan.Zero
            || deliveryAllowance > TimeSpan.FromDays(1))
            throw new ArgumentOutOfRangeException(nameof(deliveryAllowance));
        byte reportId = information.Identity.I2cDataReportId(channel);
        _ = _router.InfoCheckRequired(reportId);
        BindInformation(information);
        lock (_i2cChannels)
        {
            if (_i2cChannels.TryGetValue(reportId, out var existing))
            {
                existing.CheckOwner(information, trustedHistory, deliveryAllowance);
                return existing;
            }
            var created = new I2cChannelCore(this, information, channel, trustedHistory, deliveryAllowance);
            _i2cChannels.Add(reportId, created);
            return created;
        }
    }

    internal void ConfirmInfo(byte reportId, Action verify) => _router.ConfirmInfo(reportId, verify);

    internal TimeSpan ResponseAllowance(int maximumMessageSize, TimeSpan additionalAllowance)
    {
        if (maximumMessageSize is < 14 or > 1022)
            throw new ArgumentOutOfRangeException(nameof(maximumMessageSize));
        if (additionalAllowance < TimeSpan.Zero || additionalAllowance > TimeSpan.FromDays(1))
            throw new ArgumentOutOfRangeException(nameof(additionalAllowance));
        long frames = (maximumMessageSize + 59) / 60;
        return TimeSpan.FromTicks(FrameAllowance.Ticks * frames * 2)
            + TimeSpan.FromMilliseconds(100) + additionalAllowance;
    }

    internal SpiChannelCore Spi(HostSession information, int channel, bool trustedHistory,
        TimeSpan deliveryAllowance, byte boardPolarityMask, bool noExternalSelects,
        SpiExternalSelectOwner? externalOwner = null)
    {
        EnsureOpen();
        ArgumentNullException.ThrowIfNull(information);
        if (deliveryAllowance < TimeSpan.Zero || deliveryAllowance > TimeSpan.FromDays(1))
            throw new ArgumentOutOfRangeException(nameof(deliveryAllowance));
        if (!noExternalSelects && externalOwner is null)
            throw new InvalidOperationException("An external-select owner must be registered before opening the channel");
        byte reportId = information.Identity.SpiDataReportId(channel);
        _ = _router.InfoCheckRequired(reportId);
        BindInformation(information);
        lock (_spiChannels)
        {
            if (_spiChannels.TryGetValue(reportId, out var existing))
            {
                existing.CheckOwner(information, trustedHistory, deliveryAllowance, boardPolarityMask, noExternalSelects);
                return existing;
            }
            var created = new SpiChannelCore(this, information, channel, trustedHistory,
                deliveryAllowance, boardPolarityMask, noExternalSelects, externalOwner);
            _spiChannels.Add(reportId, created);
            return created;
        }
    }

    /// <summary>
    /// Use the total-wait limit alone, measured with a suspend-inclusive clock
    /// where the platform provides one. After an observed resume, Output not
    /// yet handed off is held until fresh Identity, INFO and status confirm the
    /// session; budgets keep running. INFO callbacks use the bounded
    /// management path, not the channel wait limit.
    /// </summary>
    internal async Task<TrackedChannelResult<T>> ExchangeAsync<T>(byte reportId,
        Func<ushort, EncodedChannelRequest<T>> createRequest, TimeSpan totalWait,
        Action<T> verifyInfo, Action readInfoAfterFailure, bool recoveryReset = false)
    {
        ArgumentNullException.ThrowIfNull(createRequest);
        ArgumentNullException.ThrowIfNull(verifyInfo);
        ArgumentNullException.ThrowIfNull(readInfoAfterFailure);
        if (totalWait <= TimeSpan.Zero || totalWait > TimeSpan.FromMilliseconds(uint.MaxValue - 1))
            throw new ArgumentOutOfRangeException(nameof(totalWait));
        await _admission.WaitAsync().ConfigureAwait(false);
        try
        {
            lock (_lifetimeGate) ObjectDisposedException.ThrowIf(_closed, this);
            if (_failure.Task.IsCompleted) throw await _failure.Task.ConfigureAwait(false);
            if (_quarantined)
                throw new InvalidOperationException("Earlier channel traffic is unresolved; session reuse is blocked");
            if (!_backend.SupportsOutputInputInitiationOrdering)
                throw new NotSupportedException(
                    "Backend cannot order Input with Output submission initiation; no channel Output was sent");
            RevalidateIfResumed();
            _information?.RevalidateUsbMetadata();
            TimeSpan started = _clock.Now;
            var request = _router.Prepare(reportId, createRequest, recoveryReset,
                _backend.SupportsFragmentedOutput);
            TimeSpan Left() => Remaining(totalWait, started);
            void GuardDeadline() => _ = Left();
            Exception? cause = null;
            Task<OutputDelivery>? unresolvedWrite = null;
            bool submissionStarted = false;
            bool unresolvedEnd = false;
            try
            {
                for (int index = 0; index < request.Frames.Count; index++)
                {
                    Task<OutputDelivery>? submission = null;
                    int frameIndex = index;
                    RevalidateIfResumed();
                    _information?.RevalidateUsbMetadata();
                    long epoch = Volatile.Read(ref _validatedEpoch);
                    void Begin()
                    {
                        GuardDeadline();
                        if (_clock.SuspendEpoch != epoch)
                            throw new InvalidOperationException("Resume observed before Output handoff; revalidation is required");
                        submissionStarted = true;
                        submission = _backend.SubmitOutput(request.Frames[frameIndex])
                            ?? throw new InvalidOperationException("Backend returned no submission task");
                    }
                    lock (_lifetimeGate)
                    {
                        ObjectDisposedException.ThrowIf(_closed, this);
                        if (index == request.Frames.Count - 1)
                            _router.HandoffEnd(reportId, request.Response, Begin);
                        else
                            _router.HandoffFragment(reportId, request.Response, Begin);
                    }

                    Task<OutputDelivery> write = submission!;
                    unresolvedWrite = write;
                    unresolvedEnd = index == request.Frames.Count - 1;
                    ObserveFault(write);
                    await AwaitOrFailure(write, Left).ConfigureAwait(false);
                    OutputDelivery delivery = await write.ConfigureAwait(false);
                    submissionStarted = false;
                    if (index == request.Frames.Count - 1)
                        request.Response.CompleteEndSubmission(delivery.CouldHaveCompletedBeforeResponse);
                    else
                        request.Response.CompleteFragment(true);
                    unresolvedWrite = null;
                }

                while (true)
                {
                    if (_router.TryTakeResult(reportId, request.Response, false, out T? result, GuardDeadline))
                    {
                        Exception? infoError = null;
                        if (_router.InfoCheckRequired(reportId))
                        {
                            try { _router.ConfirmInfo(reportId, () => verifyInfo(result!)); }
                            catch (Exception error) { infoError = error; }
                        }
                        return new TrackedChannelResult<T>(result!, infoError);
                    }
                    using var readCancellation = new CancellationTokenSource();
                    try
                    {
                        await AwaitOrFailure(_input.Reader.ReadAsync(readCancellation.Token).AsTask(),
                            Left).ConfigureAwait(false);
                    }
                    finally { readCancellation.Cancel(); }
                }
            }
            catch (Exception error)
            {
                cause = error;
            }

            bool isolated = !submissionStarted && !_failure.Task.IsCompleted && _router.IsFailed(reportId);
            if (!isolated && !_failure.Task.IsCompleted && cause is not TimeoutException)
            {
                try { await AwaitOrFailure(Task.Delay(Left()), Left).ConfigureAwait(false); }
                catch (Exception error)
                {
                    cause = new AggregateException(cause!, error);
                }
            }
            if (!isolated)
                lock (_lifetimeGate)
                {
                    if (!_quarantined)
                    {
                        _onUnavailable?.Invoke();
                        _quarantined = true;
                    }
                }
            bool retained = _router.TryAbandon(reportId, request.Response);
            if (retained && unresolvedWrite is not null)
                RetainLateWrite(unresolvedWrite, request.Response, unresolvedEnd);
            try { readInfoAfterFailure(); }
            catch (Exception infoError) { cause = new AggregateException(cause!, infoError); }
            throw new CompletionUnknownException("Channel request failed; completion is unknown", cause);
        }
        finally { _admission.Release(); }
    }

    private async Task AwaitOrFailure(Task operation, Func<TimeSpan> remaining)
    {
        while (true)
        {
            TimeSpan slice = remaining();
            if (slice > WaitSlice) slice = WaitSlice;
            Task completed = await Task.WhenAny(operation, _failure.Task, Task.Delay(slice)).ConfigureAwait(false);
            if (completed == _failure.Task) throw await _failure.Task.ConfigureAwait(false);
            if (completed == operation)
            {
                await operation.ConfigureAwait(false);
                return;
            }
        }
    }

    private TimeSpan Remaining(TimeSpan limit, TimeSpan started)
    {
        TimeSpan remaining = limit - (_clock.Now - started);
        if (remaining <= TimeSpan.Zero) throw new TimeoutException("Channel total-wait limit expired");
        return remaining;
    }

    /// <summary>Hold Output after an observed resume until the session is revalidated.</summary>
    private void RevalidateIfResumed()
    {
        while (true)
        {
            long epoch = _clock.SuspendEpoch;
            if (epoch == Volatile.Read(ref _validatedEpoch)) return;
            HostSession information;
            lock (_lifetimeGate)
                information = _information ?? throw new InvalidOperationException("Channel stream is not bound");
            information.RevalidateAfterResume();
            Volatile.Write(ref _validatedEpoch, epoch);
        }
    }

    /// <summary>
    /// Record an external-select handoff before preparation starts. Keep the
    /// lease through cleanup; invoke coordinator callbacks outside this method.
    /// </summary>
    internal IDisposable BeginExternalSelect()
    {
        lock (_lifetimeGate)
        {
            ObjectDisposedException.ThrowIf(_closed, this);
            if (_resetAssessing || _quarantined || _failure.Task.IsCompleted)
                throw new InvalidOperationException("Channel stream is unavailable; external selection is refused");
            var lease = new ExternalSelectLease(this);
            _externalSelects++;
            return lease;
        }
    }

    private sealed class ExternalSelectLease(TrackedChannelSession session) : IDisposable
    {
        private bool _disposed;

        public void Dispose()
        {
            lock (session._lifetimeGate)
            {
                if (_disposed) return;
                _disposed = true;
                session._externalSelects--;
            }
        }
    }

    /// <summary>
    /// Establish the reset barrier: reject the reset while a request or
    /// external-select handoff is outstanding; otherwise keep admission closed
    /// and fence every channel.
    /// </summary>
    internal void BeginResetBarrier()
    {
        using var barrier = BeginResetAssessment();
        barrier.Commit();
    }

    internal ResetAssessment BeginResetAssessment()
    {
        lock (_lifetimeGate)
        {
            ObjectDisposedException.ThrowIf(_closed, this);
            if (!_admission.Wait(0))
                throw new InvalidOperationException("A channel request is in progress; reset is refused");
            if (_externalSelects != 0)
            {
                _admission.Release();
                throw new InvalidOperationException("An external-select handoff is outstanding; reset is refused");
            }
            _resetAssessing = true;
            return new ResetAssessment(this, _failure.Task.IsCompleted, _quarantined);
        }
    }

    internal sealed class ResetAssessment(
        TrackedChannelSession session, bool failedAtStart, bool quarantinedAtStart) : IDisposable
    {
        private bool _disposed;
        private bool _committed;

        internal void Commit() => Commit(commit => commit());

        internal void Commit(Action<Action> handoff)
        {
            lock (session._lifetimeGate)
            {
                ObjectDisposedException.ThrowIf(_disposed, this);
                ObjectDisposedException.ThrowIf(session._closed, session);
                if (_committed) throw new InvalidOperationException("Reset barrier is already committed");
                if ((!failedAtStart && session._failure.Task.IsCompleted)
                    || (!quarantinedAtStart && session._quarantined))
                    throw new InvalidOperationException("Channel state changed during reset safety assessment");
                handoff(() =>
                {
                    session.Fail(new CompletionUnknownException("Adapter reset requested; channel Output is fenced"),
                        notifyUnavailable: false);
                    _committed = true;
                });
            }
        }

        public void Dispose()
        {
            lock (session._lifetimeGate)
            {
                if (_disposed) return;
                _disposed = true;
                if (!_committed)
                {
                    session._resetAssessing = false;
                    session._admission.Release();
                }
            }
        }
    }

    private static void ObserveFault(Task task) =>
        _ = task.ContinueWith(completed => _ = completed.Exception,
            CancellationToken.None, TaskContinuationOptions.OnlyOnFaulted | TaskContinuationOptions.ExecuteSynchronously,
            TaskScheduler.Default);

    private void RetainLateWrite<T>(Task<OutputDelivery> write, PendingChannelResponse<T> pending, bool end)
    {
        async Task Reconcile()
        {
            OutputDelivery delivery = await write.ConfigureAwait(false);
            if (end) pending.CompleteEndSubmission(delivery.CouldHaveCompletedBeforeResponse);
            else pending.CompleteFragment(true);
        }

        Task reconciliation = Reconcile();
        _lateWrites.Add(reconciliation);
        ObserveFault(reconciliation);
    }

    private void Receive(ReadOnlyMemory<byte> report)
    {
        try { _router.DispatchForSession(report.Span); }
        catch (CompletionUnknownException error) { Fail(error); }
        catch (InvalidOperationException error) { Fail(error); }
        _input.Writer.TryWrite(true);
    }

    private void Fail(Exception cause) => Fail(cause, notifyUnavailable: true);

    private void Fail(Exception cause, bool notifyUnavailable)
    {
        lock (_lifetimeGate)
        {
            var error = cause as CompletionUnknownException
                ?? new CompletionUnknownException("Channel backend failed; completion is unknown", cause);
            if (notifyUnavailable) _onUnavailable?.Invoke();
            _router.FailAll(error);
            _failure.TrySetResult(error);
            _input.Writer.TryWrite(true);
        }
    }

    internal void WithHealthyAdmission(Action action)
    {
        if (!_admission.Wait(0))
            throw new InvalidOperationException("A channel request is in progress; SPI recovery is refused");
        try
        {
            lock (_lifetimeGate)
            {
                if (_closed || _quarantined || _failure.Task.IsCompleted)
                    throw new InvalidOperationException("Channel stream is unavailable; SPI recovery is refused");
                action();
            }
        }
        finally { _admission.Release(); }
    }

    internal void EnsureOpen()
    {
        lock (_lifetimeGate) ObjectDisposedException.ThrowIf(_closed, this);
    }

    private void BindInformation(HostSession information)
    {
        lock (_lifetimeGate)
        {
            ObjectDisposedException.ThrowIf(_closed, this);
            if (_information is not null)
            {
                if (!ReferenceEquals(_information, information))
                    throw new InvalidOperationException("Channel stream is bound to another host session");
                return;
            }
            information.Unavailable += Fail;
            try { information.EnsureAvailable(); }
            catch
            {
                information.Unavailable -= Fail;
                throw;
            }
            _information = information;
        }
    }

    public void Dispose()
    {
        lock (_lifetimeGate)
        {
            if (_closed) return;
            _closed = true;
            Fail(new ObjectDisposedException(nameof(TrackedChannelSession)));
            if (_information is not null) _information.Unavailable -= Fail;
        }
        _backend.Dispose();
    }
}
