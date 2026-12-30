// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Host;

/// <summary>Caller-established boundaries for creating, recovering or releasing a cooperative guard.</summary>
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

    private static CooperativeOwnership Open(string path, FileMode mode, bool allowFenced)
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
            if (_attachments != 0)
                throw new InvalidOperationException("Attached sessions must close before cooperative ownership is released");
            WriteState(_file, Clean);
            _closed = true;
            _file.Dispose();
        }
    }

    internal void Attach()
    {
        lock (_gate)
        {
            ObjectDisposedException.ThrowIf(_closed || _closing, this);
            if (_attachedOnce)
                throw new InvalidOperationException("Cooperative ownership cannot be reused for another session");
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
            if (_closing)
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
            if (_attachments == 0)
            {
                _closed = true;
                _file.Dispose();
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
