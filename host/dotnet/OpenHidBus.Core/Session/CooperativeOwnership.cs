// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Host;

/// <summary>Caller-established boundaries for creating, recovering, handing over or releasing a cooperative guard.</summary>
/// <param name="NoUnresolvedOperations">Earlier channel operations and their effects are resolved.</param>
/// <param name="NoUnresolvedReset">No System Reset is unresolved or can still arrive.</param>
/// <param name="ExternalSelectsSafe">External selects are safe and have no pending cleanup or rearm.</param>
/// <param name="NoPriorHostTrafficCanArrive">No earlier host-buffered Output can still reach the adapter.</param>
public sealed record CooperativeOwnershipAssurance(
    bool NoUnresolvedOperations,
    bool NoUnresolvedReset,
    bool ExternalSelectsSafe,
    bool NoPriorHostTrafficCanArrive);

/// <summary>
/// Optional lock and persistent quarantine for clients using the same stable,
/// caller-provisioned local lock file. This does not exclude other clients.
/// </summary>
/// <remarks>
/// The caller must acquire the guard before opening an interface, keep its
/// directory and file stable and trusted, and ensure all participating clients
/// use the same file for the same physical resource. Do not delete or replace
/// the file while it is in use. Path or identity matching does not establish
/// board continuity, old-traffic exclusion, or physical safety. File locking
/// and durable flush behavior depend on the operating system and filesystem.
/// </remarks>
public sealed class CooperativeOwnership : IDisposable
{
    private const byte Clean = (byte)'C';
    private const byte Fenced = (byte)'F';
    private readonly object _gate = new();
    private readonly FileStream _file;
    private int _attachments;
    private bool _attachedOnce;
    private bool _handoverAuthorized;
    private HandoverReservation? _handoverReservation;
    private bool _closing;
    private bool _closed;

    private CooperativeOwnership(FileStream file) => _file = file;

    /// <summary>
    /// Create a new guard after the caller establishes the initial safety boundary.
    /// Creation never clears a pre-existing guard.
    /// </summary>
    public static CooperativeOwnership Initialize(string path, CooperativeOwnershipAssurance assurance)
    {
        RequireAssurance(assurance);
        return Open(path, FileMode.CreateNew, allowFenced: true);
    }

    /// <summary>Acquire an existing guard that was explicitly released cleanly.</summary>
    public static CooperativeOwnership Acquire(string path) => Open(path, FileMode.Open, allowFenced: false);

    /// <summary>
    /// Acquire a fenced guard only after caller-directed recovery establishes
    /// every listed boundary. This method does not reset or access the adapter.
    /// </summary>
    public static CooperativeOwnership Recover(string path, CooperativeOwnershipAssurance assurance)
    {
        RequireAssurance(assurance);
        return Open(path, FileMode.Open, allowFenced: true);
    }

    internal static CooperativeOwnership OpenQuarantined(string path) =>
        Open(path, FileMode.Open, allowFenced: true, requireFenced: true);

    private static CooperativeOwnership Open(string path, FileMode mode, bool allowFenced,
        bool requireFenced = false)
    {
        ArgumentException.ThrowIfNullOrEmpty(path);
        if (!Path.IsPathFullyQualified(path))
            throw new ArgumentException("The cooperative lock path must be absolute", nameof(path));
        var file = new FileStream(path, mode, FileAccess.ReadWrite, FileShare.None, 1, FileOptions.WriteThrough);
        try
        {
            if (mode == FileMode.Open)
            {
                if (file.Length != 1)
                    throw new InvalidDataException("Cooperative guard state is invalid");
                int state = file.ReadByte();
                if (state != Clean && state != Fenced)
                    throw new InvalidDataException("Cooperative guard state is invalid");
                if (state == Fenced && !allowFenced)
                    throw new InvalidOperationException("Cooperative guard is quarantined; caller-directed recovery is required");
                if (state == Clean && requireFenced)
                    throw new InvalidOperationException("Cooperative guard is not quarantined");
            }
            WriteState(file, Fenced);
            return new CooperativeOwnership(file);
        }
        catch (Exception error)
        {
            try { file.Dispose(); }
            catch (Exception cleanup) { throw new AggregateException("Guard open and cleanup failed", error, cleanup); }
            throw;
        }
    }

    /// <summary>
    /// Release cleanly after all attached sessions have closed and the caller
    /// has independently established the safety boundaries. No evidence is
    /// inferred from disposal, a process exit, or a matching device identity.
    /// </summary>
    public void Release(CooperativeOwnershipAssurance assurance)
    {
        RequireAssurance(assurance);
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_closed || _closing, this);
            if (_attachments != 0 || _handoverReservation is not null)
                throw new InvalidOperationException("Attached sessions must close before cooperative ownership is released");
            WriteState(_file, Clean);
            _closed = true;
            _file.Dispose();
        }
    }

    /// <summary>
    /// Authorize one subsequent session while retaining the lock and persistent
    /// fence. The preceding session must have closed and the caller must
    /// independently establish every safety boundary.
    /// </summary>
    /// <remarks>
    /// This does not transfer channel sequence history or verify a returning
    /// adapter. The next session must independently select its history policy
    /// and meet its reset and board-safety requirements.
    /// </remarks>
    public void AuthorizeHandover(CooperativeOwnershipAssurance assurance)
    {
        RequireAssurance(assurance);
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_closed || _closing, this);
            if (!_attachedOnce || _attachments != 0 || _handoverReservation is not null)
                throw new InvalidOperationException("The preceding cooperative session must close before handover");
            if (_handoverAuthorized)
                throw new InvalidOperationException("A cooperative handover is already authorized");
            _handoverAuthorized = true;
        }
    }

    internal void Attach()
    {
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_closed || _closing, this);
            if (_handoverReservation is not null || (_attachedOnce && !_handoverAuthorized))
                throw new InvalidOperationException("Cooperative ownership requires an authorized handover for another session");
            _handoverAuthorized = false;
            _attachedOnce = true;
            _attachments++;
        }
    }

    internal void Detach()
    {
        lock (_gate)
        {
            if (_attachments != 1) throw new InvalidOperationException("No cooperative session is attached");
            _attachments--;
            if (_closing && _handoverReservation is null)
            {
                _closed = true;
                _file.Dispose();
            }
        }
    }

    /// <summary>Release the lock without clearing its persistent quarantine.</summary>
    public void Dispose()
    {
        lock (_gate)
        {
            if (_closed || _closing) return;
            _closing = true;
            if (_attachments == 0 && _handoverReservation is null)
            {
                _closed = true;
                _file.Dispose();
            }
        }
    }

    internal HandoverReservation ReserveHandover(CooperativeOwnershipAssurance assurance)
    {
        RequireAssurance(assurance);
        return ReserveRecovery();
    }

    internal HandoverReservation ReserveRecovery()
    {
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_closed || _closing, this);
            if (!_attachedOnce)
                throw new InvalidOperationException("The preceding cooperative session must close before handover");
            return ReserveInspectionCore();
        }
    }

    internal HandoverReservation ReserveInspection()
    {
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_closed || _closing, this);
            return ReserveInspectionCore();
        }
    }

    private HandoverReservation ReserveInspectionCore()
    {
        if (_attachments != 0 || _handoverReservation is not null || _handoverAuthorized)
            throw new InvalidOperationException("Another cooperative session or handover is active");
        _handoverReservation = new HandoverReservation(this);
        return _handoverReservation;
    }

    internal void AuthorizeRecoveredOwnership(CooperativeOwnershipAssurance assurance)
    {
        RequireAssurance(assurance);
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_closed || _closing, this);
            if (_attachments != 0 || _handoverReservation is not null || _handoverAuthorized)
                throw new InvalidOperationException("Recovery inspection must close before ownership is transferred");
            if (_attachedOnce) _handoverAuthorized = true;
        }
    }

    internal void ConfirmRecovery(CooperativeOwnershipAssurance assurance)
    {
        RequireAssurance(assurance);
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_closed || _closing, this);
            if (_attachments != 1 || _handoverReservation is not null)
                throw new InvalidOperationException("The recovery session is not attached");
        }
    }

    internal sealed class HandoverReservation(CooperativeOwnership owner) : IDisposable
    {
        internal CooperativeOwnership Owner => owner;

        internal void Attach()
        {
            lock (owner._gate)
            {
                ObjectDisposedException.ThrowIf(owner._closed || owner._closing, owner);
                if (!ReferenceEquals(owner._handoverReservation, this))
                    throw new ObjectDisposedException(nameof(HandoverReservation));
                if (owner._attachments != 0)
                    throw new InvalidOperationException("An earlier discovery session is still attached");
                owner._attachedOnce = true;
                owner._attachments++;
            }
        }

        public void Dispose()
        {
            lock (owner._gate)
            {
                if (!ReferenceEquals(owner._handoverReservation, this)) return;
                owner._handoverReservation = null;
                if (owner._closing && owner._attachments == 0)
                {
                    owner._closed = true;
                    owner._file.Dispose();
                }
            }
        }
    }

    private static void WriteState(FileStream file, byte state)
    {
        file.Position = 0;
        file.WriteByte(state);
        file.SetLength(1);
        file.Flush(flushToDisk: true);
    }

    private static void RequireAssurance(CooperativeOwnershipAssurance assurance)
    {
        ArgumentNullException.ThrowIfNull(assurance);
        if (!assurance.NoUnresolvedOperations || !assurance.NoUnresolvedReset
            || !assurance.ExternalSelectsSafe || !assurance.NoPriorHostTrafficCanArrive)
            throw new InvalidOperationException("Cooperative ownership requires all safety boundaries to be established");
    }
}
