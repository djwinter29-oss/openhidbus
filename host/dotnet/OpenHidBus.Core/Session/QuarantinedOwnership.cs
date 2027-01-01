// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Host;

/// <summary>
/// Exclusive access to an existing fenced guard for read-only inspection or
/// caller-directed recovery. Acquisition does not clear the fence.
/// </summary>
public sealed class QuarantinedOwnership : IDisposable
{
    private readonly object _gate = new();
    private CooperativeOwnership? _ownership;

    private QuarantinedOwnership(CooperativeOwnership ownership) => _ownership = ownership;

    public static QuarantinedOwnership Acquire(string path) =>
        new(CooperativeOwnership.OpenQuarantined(path));

    /// <summary>
    /// Take ownership of a Feature reader and expose only management reads.
    /// The caller must acquire the guard before opening the reader.
    /// </summary>
    public ResetRecoverySession OpenInformation(IFeatureReportReader reader)
    {
        ArgumentNullException.ThrowIfNull(reader);
        lock (_gate)
        {
            if (_ownership is null)
            {
                var error = new ObjectDisposedException(nameof(QuarantinedOwnership));
                try { reader.Dispose(); }
                catch (Exception cleanup) { throw new AggregateException("Recovery inspection and cleanup failed", error, cleanup); }
                throw error;
            }
            CooperativeOwnership ownership = _ownership;
            CooperativeOwnership.HandoverReservation reservation;
            try { reservation = ownership.ReserveInspection(); }
            catch (Exception error)
            {
                try { reader.Dispose(); }
                catch (Exception cleanup) { throw new AggregateException("Recovery inspection and cleanup failed", error, cleanup); }
                throw;
            }
            using (reservation)
            {
                try { reservation.Attach(); }
                catch (Exception error)
                {
                    try { reader.Dispose(); }
                    catch (Exception cleanup) { throw new AggregateException("Recovery inspection and cleanup failed", error, cleanup); }
                    throw;
                }
                return new ResetRecoverySession(HostSession.OpenAttached(reader, ownership), ownership);
            }
        }
    }

    internal ResetRecoverySession OpenInformation(Func<IFeatureReportReader> open, long? deadline = null)
    {
        ArgumentNullException.ThrowIfNull(open);
        lock (_gate)
        {
            CooperativeOwnership ownership = _ownership
                ?? throw new ObjectDisposedException(nameof(QuarantinedOwnership));
            using var reservation = ownership.ReserveInspection();
            reservation.Attach();
            IFeatureReportReader reader;
            try { reader = open() ?? throw new InvalidOperationException("Recovery reader was not provided"); }
            catch (Exception error)
            {
                try { ownership.Detach(); }
                catch (Exception cleanup) { throw new AggregateException("Recovery open and ownership cleanup failed", error, cleanup); }
                throw;
            }
            var session = deadline is long end
                ? HostSession.OpenForRediscovery(reader, ownership, end)
                : HostSession.OpenAttached(reader, ownership);
            return new ResetRecoverySession(session, ownership);
        }
    }

    /// <summary>
    /// Transfer the still-fenced guard after inspection closes and the caller
    /// independently establishes the recovery boundaries and board continuity.
    /// </summary>
    public CooperativeOwnership Recover(ResetRecoveryAssurance assurance)
    {
        ArgumentNullException.ThrowIfNull(assurance);
        if (!assurance.BoardContinuity)
            throw new InvalidOperationException("Reset recovery requires confirmed board continuity");
        lock (_gate)
        {
            CooperativeOwnership ownership = _ownership
                ?? throw new ObjectDisposedException(nameof(QuarantinedOwnership));
            ownership.AuthorizeRecoveredOwnership(assurance.Boundaries);
            _ownership = null;
            return ownership;
        }
    }

    public void Dispose()
    {
        lock (_gate)
        {
            CooperativeOwnership? ownership = _ownership;
            _ownership = null;
            ownership?.Dispose();
        }
    }
}
