// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol;

namespace OpenHidBus.Host;

/// <summary>Attribution of a committed peer response to the current exchange.</summary>
public enum SpiResponseAttribution { Established, Unverified }

/// <summary>The exchange outcome passed to an external-select owner.</summary>
public abstract record SpiExternalSelectOutcome
{
    private SpiExternalSelectOutcome() { }

    /// <summary>Delivery and ordering evidence exclude execution of this exchange.</summary>
    public sealed record NotExecuted(Exception Error) : SpiExternalSelectOutcome;

    /// <summary>A committed peer result, which may not be attributable to this exchange.</summary>
    public sealed record PeerResult(TransferResult Result, SpiResponseAttribution Attribution)
        : SpiExternalSelectOutcome
    {
        /// <summary>
        /// Whether the response itself establishes that this exchange stopped.
        /// INTERNAL and an unattributed response do not establish this.
        /// </summary>
        public bool EstablishesClocksStopped =>
            Attribution == SpiResponseAttribution.Established && Result.Status != (byte)OhbpStatus.Internal;
    }

    /// <summary>The request was outstanding and its completion is unknown.</summary>
    public sealed record CompletionUnknown(Exception Error) : SpiExternalSelectOutcome;
}

/// <summary>Selection context; payload bytes are deliberately not included.</summary>
public sealed record SpiExternalSelectExchange(SpiOperationRequest Request, int WriteLength, int ReadLength);

/// <summary>Board-specific assertions made after preparing an external selection.</summary>
public sealed record SpiExternalSelectPreparation(
    bool IntendedSelectionEstablished,
    bool OtherSelectionsInactive,
    bool SelectedThroughoutDataClocks,
    bool FirstEdgeRequirementSatisfied);

/// <summary>Independent board-specific physical and old-traffic evidence.</summary>
/// <param name="SelectionsInactiveAndDisarmed">All external selects are inactive and disarmed, with no pending rearm.</param>
/// <param name="EarlierWorkAndOutputExcluded">Earlier work and old host-buffered Output cannot produce clocks.</param>
public sealed record SpiExternalSelectSafetyEvidence(
    bool SelectionsInactiveAndDisarmed,
    bool EarlierWorkAndOutputExcluded)
{
    /// <summary>
    /// The board-specific safety measures remain effective through System
    /// Reset, including pin changes and delayed writes, even if notification
    /// fails or the session closes, until reset settlement is established.
    /// </summary>
    public bool SafeThroughoutSystemReset { get; init; }

    /// <summary>
    /// The reset has settled and no earlier reset write can still arrive.
    /// This must be independently established after reset handoff.
    /// </summary>
    public bool SystemResetSettledAndEarlierWritesExcluded { get; init; }
}

/// <summary>Events for which the owner must reassess the physical board.</summary>
public enum SpiExternalSelectNotification
{
    Abort,
    BeforeChannelReset,
    AfterChannelReset,
    BeforeSystemReset,
    AfterSystemReset,
    SessionClosed
}

/// <summary>Board-specific external select control and safety assessment.</summary>
/// <remarks>
/// Callbacks must not wait for operations on their owning session. A cleanup
/// callback must apply a board-specific safe procedure for unknown completion,
/// unattributed responses, and INTERNAL; it must not assume clocks have stopped.
/// </remarks>
public interface ISpiExternalSelectCoordinator
{
    ValueTask<SpiExternalSelectPreparation> PrepareExchangeAsync(
        SpiExternalSelectExchange exchange, CancellationToken cancellationToken);

    ValueTask<SpiExternalSelectSafetyEvidence> FinishExchangeAsync(
        SpiExternalSelectExchange exchange, SpiExternalSelectOutcome outcome, CancellationToken cancellationToken);

    ValueTask<SpiExternalSelectSafetyEvidence> NotifyAsync(
        SpiExternalSelectNotification notification, CancellationToken cancellationToken);
}

/// <summary>
/// Reusable board-specific owner. Retain the same instance across sessions and
/// handovers; opening a new session does not restore physical safety.
/// </summary>
public sealed class SpiExternalSelectOwner
{
    private static long _nextLockOrder;
    private static readonly object UnavailableHandoffGate = new();
    private readonly object _gate = new();
    private readonly long _lockOrder = Interlocked.Increment(ref _nextLockOrder);
    private readonly List<Task> _callbacks = [];
    private bool _callbackPending;
    private bool _reserved;
    private bool _safe;
    private long _generation;
    private int _pendingNotifications;
    private TaskCompletionSource? _reservationEnded;

    public SpiExternalSelectOwner(ISpiExternalSelectCoordinator coordinator)
    {
        Coordinator = coordinator ?? throw new ArgumentNullException(nameof(coordinator));
    }

    public ISpiExternalSelectCoordinator Coordinator { get; }

    /// <summary>True only after independent evidence establishes both safety boundaries.</summary>
    public bool IsSafe
    {
        get { lock (_gate) return _safe && !_callbackPending && !_reserved && _pendingNotifications == 0; }
    }

    /// <summary>
    /// Callback completions, including pending and failed callbacks. Results are
    /// retained by the owner even when a channel handle is closed.
    /// </summary>
    public IReadOnlyList<Task> CallbackCompletions
    {
        get { lock (_gate) return _callbacks.ToArray(); }
    }

    /// <summary>Provide independent, board-specific evidence; INFO and a new session are insufficient.</summary>
    public void ConfirmSafety(SpiExternalSelectSafetyEvidence evidence)
    {
        ArgumentNullException.ThrowIfNull(evidence);
        lock (_gate)
        {
            if (_callbackPending || _reserved || _pendingNotifications != 0)
                throw new InvalidOperationException("An external-select operation or callback is still pending");
            if (!evidence.SelectionsInactiveAndDisarmed || !evidence.EarlierWorkAndOutputExcluded)
                throw new InvalidOperationException("Both physical safety and old-traffic exclusion are required");
            _safe = true;
        }
    }

    internal Operation Reserve()
    {
        lock (_gate)
        {
            if (!_safe || _reserved || _callbackPending || _pendingNotifications != 0)
                throw new InvalidOperationException("External-select owner is unsafe or busy");
            _reserved = true;
            _reservationEnded = new(TaskCreationOptions.RunContinuationsAsynchronously);
            return new Operation(this, _generation);
        }
    }

    internal LifecycleAssessment BeginLifecycleAssessment(HostSession session)
    {
        ArgumentNullException.ThrowIfNull(session);
        SpiExternalSelectCallbackScope.ThrowIfReentrant(session);
        lock (_gate)
        {
            if (_reserved || _callbackPending || _pendingNotifications != 0)
                throw new InvalidOperationException("External-select owner is busy");
            _reserved = true;
            _reservationEnded = new(TaskCreationOptions.RunContinuationsAsynchronously);
            return new LifecycleAssessment(this, session, new Operation(this, _generation));
        }
    }

    internal sealed class LifecycleAssessment(
        SpiExternalSelectOwner owner, HostSession session, Operation operation) : IDisposable
    {
        private readonly object _gate = new();
        private Task? _active;
        private bool _disposed;

        internal void MarkUncertain() => operation.MarkUncertain();
        internal bool IsSafe => operation.IsSafe;
        internal SpiExternalSelectOwner Owner => owner;
        internal bool IsDisposed { get { lock (_gate) return _disposed; } }
        internal long Generation
        {
            get { lock (owner._gate) return owner._generation; }
        }

        internal Task<SpiExternalSelectSafetyEvidence> NotifyAsync(SpiExternalSelectNotification notification)
        {
            lock (_gate)
            {
                ObjectDisposedException.ThrowIf(_disposed, this);
                if (_active is { IsCompleted: false })
                    throw new InvalidOperationException("An owner assessment is still pending");
                operation.MarkUncertain();
                Task<SpiExternalSelectSafetyEvidence> callback = owner.InvokeAsync(session, () =>
                    owner.Coordinator.NotifyAsync(notification, CancellationToken.None));
                Task<SpiExternalSelectSafetyEvidence> result = CompleteAsync(callback);
                _active = result;
                return result;
            }
        }

        private async Task<SpiExternalSelectSafetyEvidence> CompleteAsync(
            Task<SpiExternalSelectSafetyEvidence> callback)
        {
            SpiExternalSelectSafetyEvidence evidence = await callback.ConfigureAwait(false);
            operation.Confirm(evidence);
            return evidence;
        }

        public void Dispose()
        {
            lock (_gate)
            {
                if (_disposed) return;
                _disposed = true;
                if (_active is not { IsCompleted: false })
                {
                    operation.Dispose();
                    return;
                }
                owner.Retain(ReleaseAsync(_active));
            }
        }

        private async Task ReleaseAsync(Task active)
        {
            try { await active.ConfigureAwait(false); }
            catch { /* The callback completion retains the failure. */ }
            finally { operation.Dispose(); }
        }
    }

    internal static void WithSystemResetHandoff(
        IReadOnlyList<LifecycleAssessment> assessments, Action handoff)
    {
        LifecycleAssessment[] ordered = assessments.OrderBy(assessment => assessment.Owner._lockOrder).ToArray();
        void Enter(int index)
        {
            if (index < ordered.Length)
            {
                lock (ordered[index].Owner._gate) Enter(index + 1);
                return;
            }
            if (ordered.Any(assessment => !assessment.IsSafe))
                throw new InvalidOperationException("SPI owner safety changed before System Reset handoff");
            foreach (LifecycleAssessment assessment in ordered) assessment.MarkUncertain();
            handoff();
        }
        lock (UnavailableHandoffGate) Enter(0);
    }

    internal static void WithUnavailableHandoff(Action invalidate)
    {
        lock (UnavailableHandoffGate) invalidate();
    }

    internal sealed class Operation : IDisposable
    {
        private readonly SpiExternalSelectOwner _owner;
        private readonly long _generation;
        private int _disposed;

        internal Operation(SpiExternalSelectOwner owner, long generation)
        {
            _owner = owner;
            _generation = generation;
        }

        internal void MarkUncertain()
        {
            lock (_owner._gate) _owner._safe = false;
        }

        internal bool IsSafe
        {
            get
            {
                lock (_owner._gate)
                    return Volatile.Read(ref _disposed) == 0 && _owner._safe
                        && _owner._generation == _generation && !_owner._callbackPending;
            }
        }

        internal void Confirm(SpiExternalSelectSafetyEvidence evidence)
        {
            ArgumentNullException.ThrowIfNull(evidence);
            lock (_owner._gate)
                _owner._safe = Volatile.Read(ref _disposed) == 0 && _owner._generation == _generation
                    && evidence.SelectionsInactiveAndDisarmed && evidence.EarlierWorkAndOutputExcluded;
        }

        public void Dispose()
        {
            if (Interlocked.Exchange(ref _disposed, 1) != 0) return;
            lock (_owner._gate)
            {
                _owner._reserved = false;
                _owner._reservationEnded?.TrySetResult();
                _owner._reservationEnded = null;
            }
        }
    }

    internal void Retain(Task completion)
    {
        lock (_gate) _callbacks.Add(completion);
    }

    internal void QueueSessionUnavailable(HostSession session)
    {
        lock (_gate)
        {
            _safe = false;
            _generation++;
            _pendingNotifications++;
            Task reserved = _reservationEnded?.Task ?? Task.CompletedTask;
            Task[] earlier = _callbacks.ToArray();
            Task notification = Task.Run(async () =>
            {
                try
                {
                    await reserved.ConfigureAwait(false);
                    foreach (Task callback in earlier)
                    {
                        try { await callback.ConfigureAwait(false); }
                        catch { /* The original completion remains available to the caller. */ }
                    }
                    await NotifyAsync(session, SpiExternalSelectNotification.SessionClosed).ConfigureAwait(false);
                }
                finally
                {
                    lock (_gate) _pendingNotifications--;
                }
            });
            _callbacks.Add(notification);
        }
    }

    internal Task<T> InvokeAsync<T>(HostSession session, Func<ValueTask<T>> callback)
    {
        lock (_gate)
        {
            if (!_reserved || _callbackPending)
                throw new InvalidOperationException("External-select owner is not reserved or has a pending callback");
            _callbackPending = true;
            Task<T> task = Task.Run(async () =>
            {
                try
                {
                    session.WaitForExternalSelectCallbackDispatch();
                    using IDisposable scope = SpiExternalSelectCallbackScope.Enter(session);
                    return await callback().ConfigureAwait(false);
                }
                finally
                {
                    lock (_gate) _callbackPending = false;
                }
            });
            _callbacks.Add(task);
            return task;
        }
    }
    // Called only after the session has fenced Output and external-select handoffs.
    // A failed or unfinished assessment leaves the board quarantined.
    internal Task<SpiExternalSelectSafetyEvidence> NotifyAsync(
        HostSession session, SpiExternalSelectNotification notification)
    {
        ArgumentNullException.ThrowIfNull(session);
        lock (_gate)
        {
            if (_callbackPending || _reserved)
                throw new InvalidOperationException("An external-select operation or callback is still pending");
            _safe = false;
            _callbackPending = true;
            long generation = _generation;
            Task<SpiExternalSelectSafetyEvidence> task = Task.Run(async () =>
            {
                try
                {
                    session.WaitForExternalSelectCallbackDispatch();
                    using IDisposable scope = SpiExternalSelectCallbackScope.Enter(session);
                    SpiExternalSelectSafetyEvidence evidence =
                        await Coordinator.NotifyAsync(notification, CancellationToken.None).ConfigureAwait(false)
                        ?? throw new InvalidOperationException("Owner returned no safety evidence");
                    lock (_gate)
                        _safe = generation == _generation && evidence.SelectionsInactiveAndDisarmed
                            && evidence.EarlierWorkAndOutputExcluded;
                    return evidence;
                }
                finally
                {
                    lock (_gate) _callbackPending = false;
                }
            });
            _callbacks.Add(task);
            return task;
        }
    }
}

/// <summary>Tracks coordinator callback execution without holding a session lock.</summary>
internal static class SpiExternalSelectCallbackScope
{
    private static readonly AsyncLocal<Frame?> Current = new();

    internal static IDisposable Enter(HostSession session)
    {
        ArgumentNullException.ThrowIfNull(session);
        var frame = new Frame(session, Current.Value);
        Current.Value = frame;
        return frame;
    }

    internal static void ThrowIfReentrant(HostSession session)
    {
        for (Frame? frame = Current.Value; frame is not null; frame = frame.Parent)
            if (Volatile.Read(ref frame.Active) && ReferenceEquals(frame.Session, session))
                throw new InvalidOperationException("An external-select callback cannot re-enter its owning session");
    }

    private sealed class Frame(HostSession session, Frame? parent) : IDisposable
    {
        internal readonly HostSession Session = session;
        internal readonly Frame? Parent = parent;
        internal bool Active = true;

        public void Dispose()
        {
            Volatile.Write(ref Active, false);
            if (ReferenceEquals(Current.Value, this)) Current.Value = Parent;
        }
    }
}
