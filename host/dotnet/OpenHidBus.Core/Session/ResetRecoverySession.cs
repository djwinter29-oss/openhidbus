// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol;

namespace OpenHidBus.Host;

/// <summary>Caller-established boundaries for completing reset recovery.</summary>
/// <param name="Boundaries">The operation, reset, select and old-traffic boundaries.</param>
/// <param name="BoardContinuity">The returning adapter is connected to the intended board.</param>
public sealed record ResetRecoveryAssurance(CooperativeOwnershipAssurance Boundaries, bool BoardContinuity);

/// <summary>
/// Read-only access to a returning adapter while cooperative ownership remains
/// fenced. Disposing this object does not clear the persistent fence.
/// </summary>
public sealed class ResetRecoverySession : IDisposable
{
    private readonly object _gate = new();
    private readonly CooperativeOwnership _ownership;
    private HostSession? _session;

    internal ResetRecoverySession(HostSession session, CooperativeOwnership ownership)
    {
        _session = session;
        _ownership = ownership;
    }

    /// <summary>Identity does not establish physical board continuity.</summary>
    public DeviceIdentity Identity => WithSession(session => session.Identity);

    public AdapterInformation ReadInformation() => WithSession(session => session.ReadInformation());

    public SystemResetStatus ReadSystemStatus() => WithSession(session => session.ReadSystemStatus());

    public I2cInfo ReadI2cInfo(int channel) => WithSession(session => session.ReadI2cInfo(channel));

    public SpiInfo ReadSpiInfo(int channel) => WithSession(session => session.ReadSpiInfo(channel));

    /// <summary>
    /// Return the guarded session only after the caller independently establishes
    /// all recovery boundaries and board continuity. Channel I/O remains disabled.
    /// </summary>
    public HostSession Complete(ResetRecoveryAssurance assurance)
    {
        ArgumentNullException.ThrowIfNull(assurance);
        if (!assurance.BoardContinuity)
            throw new InvalidOperationException("Reset recovery requires confirmed board continuity");
        lock (_gate)
        {
            HostSession session = _session ?? throw new ObjectDisposedException(nameof(ResetRecoverySession));
            _ownership.ConfirmRecovery(assurance.Boundaries);
            _session = null;
            return session;
        }
    }

    private T WithSession<T>(Func<HostSession, T> operation)
    {
        lock (_gate)
        {
            HostSession session = _session ?? throw new ObjectDisposedException(nameof(ResetRecoverySession));
            return operation(session);
        }
    }

    public void Dispose()
    {
        lock (_gate)
        {
            HostSession? session = _session;
            _session = null;
            session?.Dispose();
        }
    }

    internal void DisposeForRediscovery()
    {
        lock (_gate)
        {
            HostSession? session = _session;
            _session = null;
            session?.DisposeForRediscovery();
        }
    }
}
