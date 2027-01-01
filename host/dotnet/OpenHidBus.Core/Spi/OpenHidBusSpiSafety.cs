// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol;

namespace OpenHidBus.Host;

/// <summary>
/// Caller-supplied assertions that adapter identity alone cannot establish
/// when recovering an uncertain physical SPI bus.
/// </summary>
/// <param name="SamePhysicalBoard">
/// The returning session is attached to the same physical board whose SPI
/// state was quarantined, based on board-specific continuity evidence.
/// </param>
/// <param name="NoPriorHostTrafficCanArrive">
/// No buffered or late Output from an older host session can still reach the board.
/// </param>
/// <param name="PhysicalSpiSafetyRestored">
/// The caller has established that the physical SPI bus and chip-select wiring
/// are safe for operations to resume.
/// </param>
public sealed record OpenHidBusSpiRecoveryAssurance(
    bool SamePhysicalBoard,
    bool NoPriorHostTrafficCanArrive,
    bool PhysicalSpiSafetyRestored);

/// <summary>
/// Reusable board-safety assertion for System.Device SPI adapters. Retain the
/// same instance across sessions so physical uncertainty cannot be forgotten.
/// </summary>
public sealed class OpenHidBusSpiSafety
{
    private static long _nextLockOrder;
    private readonly object _gate = new();
    private readonly SemaphoreSlim _operationGate = new(1, 1);
    private readonly long _lockOrder = Interlocked.Increment(ref _nextLockOrder);
    private DeviceIdentity? _quarantinedSession;
    private bool _ambiguousSession;
    private HostSession? _recoverySession;
    private long _generation;

    /// <summary>
    /// Declares the trusted board-wide polarity mask and that no external
    /// chip-select drivers are present.
    /// </summary>
    public OpenHidBusSpiSafety(byte trustedBoardPolarityMask, bool noExternalSelects)
    {
        if (!noExternalSelects)
            throw new NotSupportedException("System.Device SPI requires an explicit no-external-selects assertion");
        TrustedBoardPolarityMask = trustedBoardPolarityMask;
    }

    public byte TrustedBoardPolarityMask { get; }
    public bool NoExternalSelects => true;
    internal long LockOrder => _lockOrder;

    /// <summary>Whether this board assertion is quarantined after uncertain physical SPI work.</summary>
    public bool IsQuarantined
    {
        get { lock (_gate) return _quarantinedSession is not null || _ambiguousSession; }
    }

    /// <summary>
    /// Clear a quarantine only after caller-directed System Reset, observed
    /// removal of the old interface, bus history verified using that same reset
    /// outcome, and explicit caller assurances for physical-board continuity,
    /// absence of late old-host traffic, and restored physical SPI safety.
    /// The returning stream must be healthy and have no request in progress.
    /// After recovery this assertion accepts only that returning session.
    /// The assurances are not inferred from matching adapter identity or session history.
    /// </summary>
    /// <param name="outcome">Accepted System Reset evidence with observed interface removal.</param>
    /// <param name="returningSession">Verified bus session opened after the reset.</param>
    /// <param name="assurance">
    /// Caller attestations that the same physical board returned, no prior host-buffered
    /// Output can still arrive, and physical SPI safety has been restored.
    /// </param>
    public void ConfirmSafeRecovery(SystemResetOutcome outcome, HostSession returningSession,
        OpenHidBusSpiRecoveryAssurance assurance)
    {
        ArgumentNullException.ThrowIfNull(outcome);
        ArgumentNullException.ThrowIfNull(returningSession);
        SpiExternalSelectCallbackScope.ThrowIfReentrant(returningSession);
        ArgumentNullException.ThrowIfNull(assurance);
        if (!outcome.Accepted || !outcome.DisconnectObserved)
            throw new InvalidOperationException("Safe SPI recovery requires an accepted reset and observed old-interface removal");
        if (!assurance.SamePhysicalBoard || !assurance.NoPriorHostTrafficCanArrive
            || !assurance.PhysicalSpiSafetyRestored)
            throw new InvalidOperationException(
                "Safe SPI recovery requires caller assurances for board continuity, old-traffic exclusion, and physical SPI safety");

        _operationGate.Wait();
        try
        {
            returningSession.WithVerifiedResetHistory(outcome, () =>
            {
                lock (_gate)
                {
                    if (_ambiguousSession || _quarantinedSession is not DeviceIdentity prior)
                        throw new InvalidOperationException("No uniquely attributable SPI quarantine can be recovered");
                    if (outcome.PriorIdentity != prior)
                        throw new InvalidOperationException("Reset evidence does not match the quarantined adapter session");
                    DeviceIdentity current = returningSession.Identity;
                    if (current.SessionId == prior.SessionId || current with { SessionId = prior.SessionId } != prior)
                        throw new InvalidOperationException("Returning adapter identity does not confirm the quarantined reset");
                    _quarantinedSession = null;
                    _recoverySession = returningSession;
                    _generation++;
                }
            });
        }
        finally { _operationGate.Release(); }
    }

    internal void EnsureAvailable()
    {
        lock (_gate)
            if (_quarantinedSession is not null || _ambiguousSession)
                throw new InvalidOperationException(
                    "SPI safety assertion is quarantined; caller-directed safe recovery is required");
    }

    internal OperationLease EnterOperation(HostSession session)
    {
        SpiExternalSelectCallbackScope.ThrowIfReentrant(session);
        _operationGate.Wait();
        try
        {
            long generation = GetAvailableGeneration(null, session);
            return new OperationLease(_operationGate, generation);
        }
        catch
        {
            _operationGate.Release();
            throw;
        }
    }

    internal async ValueTask<OperationLease> EnterOperationAsync(
        CancellationToken cancellationToken, long expectedGeneration)
    {
        await _operationGate.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            long generation = GetAvailableGeneration(expectedGeneration, session: null);
            return new OperationLease(_operationGate, generation);
        }
        catch
        {
            _operationGate.Release();
            throw;
        }
    }

    private long GetAvailableGeneration(long? expectedGeneration, HostSession? session)
    {
        lock (_gate)
        {
            if (_quarantinedSession is not null || _ambiguousSession)
                throw new InvalidOperationException(
                    "SPI safety assertion is quarantined; caller-directed safe recovery is required");
            if (expectedGeneration is long expected && expected != _generation)
                throw new InvalidOperationException(
                    "SPI adapter belongs to an earlier safety generation and must be reopened after recovery");
            if (_generation != 0 && session is not null && !ReferenceEquals(_recoverySession, session))
                throw new InvalidOperationException(
                    "SPI session predates the confirmed safe recovery and cannot use this safety assertion");
            return _generation;
        }
    }

    internal void MarkUncertain(DeviceIdentity identity)
    {
        lock (_gate)
        {
            if (_quarantinedSession is null && !_ambiguousSession)
            {
                _quarantinedSession = identity;
            }
            else if (_quarantinedSession != identity)
            {
                _ambiguousSession = true;
            }
        }
    }

    internal sealed class OperationLease(SemaphoreSlim operationGate, long generation) : IDisposable
    {
        private SemaphoreSlim? _operationGate = operationGate;
        internal long Generation { get; } = generation;

        public void Dispose() => Interlocked.Exchange(ref _operationGate, null)?.Release();
    }
}
