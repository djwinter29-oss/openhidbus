// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Diagnostics;
using System.Threading.Channels;

namespace OpenHidBus.Host;

/// <summary>Backend contract for the internal tracked channel stream.</summary>
/// <remarks>
/// Input callbacks must be ordered with actual submission initiation. A successful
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
    TimeSpan MaximumEndpointPollInterval { get; }
    void Start(Action<ReadOnlyMemory<byte>> input, Action<Exception> failure);
    Task<OutputDelivery> SubmitOutput(ReadOnlyMemory<byte> report);
}

internal sealed record TrackedChannelResult<T>(T Result, Exception? InfoError);

/// <summary>
/// Conservative single-request dispatcher for backends that satisfy
/// <see cref="IChannelStreamBackend"/>. It is not connected to HidSharp.
/// </summary>
internal sealed class TrackedChannelSession : IDisposable
{
    private readonly IChannelStreamBackend _backend;
    private readonly ChannelInputRouter _router;
    private readonly TimeSpan _pollInterval;
    private readonly SemaphoreSlim _admission = new(1, 1);
    private readonly object _lifetimeGate = new();
    private readonly List<Task> _lateWrites = [];
    private readonly Dictionary<byte, I2cChannelCore> _i2cChannels = [];
    private readonly Dictionary<byte, SpiChannelCore> _spiChannels = [];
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
        IReadOnlyDictionary<byte, ushort> lastSequences)
    {
        ArgumentNullException.ThrowIfNull(backend);
        _backend = backend;
        _router = new ChannelInputRouter(channels, lastSequences);
        try
        {
            _pollInterval = backend.MaximumEndpointPollInterval;
            if (_pollInterval <= TimeSpan.Zero || _pollInterval > TimeSpan.FromMilliseconds(1))
                throw new ArgumentOutOfRangeException(nameof(backend), "Invalid OHBP endpoint polling interval");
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

    internal void Invalidate(Exception error) => Fail(error);

    internal void ConfirmInfo(byte reportId, Action verify) => _router.ConfirmInfo(reportId, verify);

    internal TimeSpan ResponseAllowance(int maximumMessageSize, TimeSpan additionalAllowance)
    {
        if (maximumMessageSize is < 14 or > 1022)
            throw new ArgumentOutOfRangeException(nameof(maximumMessageSize));
        if (additionalAllowance < TimeSpan.Zero || additionalAllowance > TimeSpan.FromDays(1))
            throw new ArgumentOutOfRangeException(nameof(additionalAllowance));
        long frames = (maximumMessageSize + 59) / 60;
        return TimeSpan.FromTicks(_pollInterval.Ticks * frames * 2)
            + TimeSpan.FromMilliseconds(100) + additionalAllowance;
    }

    internal SpiChannelCore Spi(HostSession information, int channel, bool trustedHistory,
        TimeSpan deliveryAllowance, byte boardPolarityMask, bool noExternalSelects)
    {
        EnsureOpen();
        ArgumentNullException.ThrowIfNull(information);
        if (deliveryAllowance < TimeSpan.Zero || deliveryAllowance > TimeSpan.FromDays(1))
            throw new ArgumentOutOfRangeException(nameof(deliveryAllowance));
        if (!noExternalSelects)
            throw new NotSupportedException("External SPI select coordination is not implemented");
        byte reportId = information.Identity.SpiDataReportId(channel);
        _ = _router.InfoCheckRequired(reportId);
        BindInformation(information);
        lock (_spiChannels)
        {
            if (_spiChannels.TryGetValue(reportId, out var existing))
            {
                existing.CheckOwner(information, trustedHistory, deliveryAllowance, boardPolarityMask);
                return existing;
            }
            var created = new SpiChannelCore(this, information, channel, trustedHistory,
                deliveryAllowance, boardPolarityMask);
            _spiChannels.Add(reportId, created);
            return created;
        }
    }

    /// <summary>
    /// Use the total-wait limit alone. Stopwatch includes USB suspend while the
    /// computer is awake; whether it includes system sleep is platform-dependent.
    /// INFO callbacks are not bounded by the channel wait limit.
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
            var request = _router.Prepare(reportId, createRequest, recoveryReset);
            var started = Stopwatch.StartNew();
            Exception? cause = null;
            Task<OutputDelivery>? unresolvedWrite = null;
            bool unresolvedEnd = false;
            try
            {
                for (int index = 0; index < request.Frames.Count; index++)
                {
                    Task<OutputDelivery>? submission = null;
                    int frameIndex = index;
                    void Begin() => submission = _backend.SubmitOutput(request.Frames[frameIndex])
                        ?? throw new InvalidOperationException("Backend returned no submission task");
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
                    await AwaitOrFailure(write, Remaining(totalWait, started)).ConfigureAwait(false);
                    OutputDelivery delivery = await write.ConfigureAwait(false);
                    if (index == request.Frames.Count - 1)
                        request.Response.CompleteEndSubmission(delivery.CouldHaveCompletedBeforeResponse);
                    else
                        request.Response.CompleteFragment(true);
                    unresolvedWrite = null;
                }

                while (true)
                {
                    if (_router.TryTakeResult(reportId, request.Response, false, out T? result))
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
                            Remaining(totalWait, started)).ConfigureAwait(false);
                    }
                    finally { readCancellation.Cancel(); }
                }
            }
            catch (Exception error)
            {
                cause = error;
            }

            if (!_failure.Task.IsCompleted && cause is not TimeoutException)
            {
                try { await AwaitOrFailure(Task.Delay(Remaining(totalWait, started)),
                    Remaining(totalWait, started)).ConfigureAwait(false); }
                catch (Exception error) when (error is TimeoutException or CompletionUnknownException)
                {
                    cause = new AggregateException(cause!, error);
                }
            }
            _quarantined = true;
            bool retained = _router.TryAbandon(reportId, request.Response);
            if (retained && unresolvedWrite is not null)
                RetainLateWrite(unresolvedWrite, request.Response, unresolvedEnd);
            try { readInfoAfterFailure(); }
            catch (Exception infoError) { cause = new AggregateException(cause!, infoError); }
            throw new CompletionUnknownException("Channel request failed; completion is unknown", cause);
        }
        finally { _admission.Release(); }
    }

    private async Task AwaitOrFailure(Task operation, TimeSpan timeout)
    {
        Task completed = await Task.WhenAny(operation, _failure.Task)
            .WaitAsync(timeout).ConfigureAwait(false);
        if (completed == _failure.Task) throw await _failure.Task.ConfigureAwait(false);
        await operation.ConfigureAwait(false);
    }

    private static TimeSpan Remaining(TimeSpan limit, Stopwatch started)
    {
        TimeSpan remaining = limit - started.Elapsed;
        if (remaining <= TimeSpan.Zero) throw new TimeoutException("Channel total-wait limit expired");
        return remaining;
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
        try { _router.Dispatch(report.Span); }
        catch (CompletionUnknownException error) { Fail(error); }
        catch (InvalidOperationException error) { Fail(error); }
        _input.Writer.TryWrite(true);
    }

    private void Fail(Exception cause)
    {
        var error = cause as CompletionUnknownException
            ?? new CompletionUnknownException("Channel backend failed; completion is unknown", cause);
        _router.FailAll(error);
        _failure.TrySetResult(error);
        _input.Writer.TryWrite(true);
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
