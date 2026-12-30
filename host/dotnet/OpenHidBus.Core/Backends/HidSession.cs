// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using HidSharp;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.HidSharp;

/// <summary>Open OHBP host sessions over platform HID reports (Linux x64/arm64 hidraw).</summary>
public static class HidSession
{
    private static readonly TimeSpan RediscoveryPause = TimeSpan.FromMilliseconds(50);

    /// <summary>
    /// Open a session on one HID interface. Channel I/O stays disabled until the
    /// caller enables it on the returned session. Takes no USB-level action.
    /// </summary>
    public static HostSession Open(HidDevice device)
    {
        ArgumentNullException.ThrowIfNull(device);
        return HidDiscovery.RunOpen(deadline => OpenWithinDeadline(device, null, deadline),
            session => session.DisposeForRediscovery());
    }

    /// <summary>Open a HID interface while retaining an acquired cooperative guard.</summary>
    public static HostSession Open(HidDevice device, CooperativeOwnership ownership)
    {
        ArgumentNullException.ThrowIfNull(device);
        ArgumentNullException.ThrowIfNull(ownership);
        return HidDiscovery.RunOpen(deadline => OpenWithinDeadline(device, ownership, deadline),
            session => session.DisposeForRediscovery());
    }

    private static HostSession OpenWithinDeadline(HidDevice device, CooperativeOwnership? ownership, long deadline)
    {
        void Check() => HidDiscovery.CheckDeadline(deadline);
        Check();
        ownership?.Attach();
        HidReportBackend backend;
        try { backend = new HidReportBackend(HidSharpReportDevice.Open(device, Check)); }
        catch (Exception error)
        {
            try { ownership?.Detach(); }
            catch (Exception cleanup) { throw new AggregateException("HID open and ownership cleanup failed", error, cleanup); }
            throw;
        }
        return HostSession.OpenForRediscovery(backend, ownership, deadline);
    }

    /// <summary>Select and open one interface under one discovery deadline.</summary>
    public static OpenedHidSession OpenSelected(string? devicePath = null, bool includeSystemPath = false) =>
        OpenSelected(devicePath, includeSystemPath, null);

    private static OpenedHidSession OpenSelected(string? devicePath, bool includeSystemPath,
        CooperativeOwnership? ownership) =>
        HidDiscovery.RunOpen(deadline =>
        {
            var device = HidDiscovery.Select(devicePath, deadline);
            string path = device.DevicePath;
            HidDiscovery.CheckDeadline(deadline);
            HidDiscovery.ValidatePath(path);
            string? systemPath = includeSystemPath ? device.GetFileSystemName() : null;
            HidDiscovery.CheckDeadline(deadline);
            var session = OpenWithinDeadline(device, ownership, deadline);
            return new OpenedHidSession(session, path, systemPath);
        }, result => result.Session.DisposeForRediscovery());

    /// <summary>Open one OHBP candidate by its HidSharp path or Linux hidraw path.</summary>
    public static HostSession Open(string devicePath)
    {
        ArgumentException.ThrowIfNullOrEmpty(devicePath);
        return OpenSelected(devicePath).Session;
    }

    /// <summary>Open one selected candidate with an acquired cooperative guard.</summary>
    public static HostSession Open(string devicePath, CooperativeOwnership ownership)
    {
        ArgumentException.ThrowIfNullOrEmpty(devicePath);
        ArgumentNullException.ThrowIfNull(ownership);
        return OpenSelected(devicePath, false, ownership).Session;
    }

    /// <summary>
    /// After an accepted System Reset, re-discover the returning adapter and open
    /// a session on it. The prior path is preferred; a changed path is followed
    /// only when it is the sole candidate. The opened adapter must report the
    /// prior identity with a changed session ID and Ready status. The deadline
    /// is enforced independently of discovery and open; a late worker and
    /// its guarded resources are retained. Call
    /// <see cref="HostSession.EnableBusIoAfterSystemReset"/> to use channels.
    /// </summary>
    public static HostSession OpenAfterSystemReset(SystemResetOutcome outcome, string priorDevicePath, TimeSpan timeout) =>
        OpenAfterSystemReset(outcome, priorDevicePath, timeout, out _);

    /// <summary>Rediscover after reset and return the selected returning HID path.</summary>
    public static HostSession OpenAfterSystemReset(SystemResetOutcome outcome, string priorDevicePath,
        TimeSpan timeout, out string returningDevicePath)
    {
        ValidateResetSearch(outcome, priorDevicePath, timeout);
        string? selected = null;
        HostSession session = ResetRediscoveryOperation.Run(timeout,
            (deadline, reportFailure) => SearchAfterSystemReset(outcome, priorDevicePath, deadline,
                FindResetCandidates, OpenForReset, reportFailure, path => selected = path), null);
        if (selected is null)
        {
            session.Dispose();
            throw new InvalidOperationException("Returning HID path is unavailable");
        }
        returningDevicePath = selected;
        return session;
    }

    /// <summary>
    /// Rediscover after reset while retaining an acquired cooperative guard.
    /// The caller must independently establish every handover assurance before
    /// invoking this method. No channel I/O is enabled by rediscovery.
    /// </summary>
    public static HostSession OpenAfterSystemReset(SystemResetOutcome outcome, string priorDevicePath,
        TimeSpan timeout, CooperativeOwnership ownership, CooperativeOwnershipAssurance assurance) =>
        OpenAfterSystemResetCore(outcome, priorDevicePath, timeout, ownership, assurance,
            FindResetCandidates,
            OpenForHandover);

    /// <summary>
    /// Rediscover after an accepted reset under a retained cooperative fence.
    /// Only read-only management is exposed until the caller establishes the
    /// recovery boundaries and completes the returned recovery session.
    /// </summary>
    public static ResetRecoverySession BeginResetRecovery(SystemResetOutcome outcome, string priorDevicePath,
        TimeSpan timeout, CooperativeOwnership ownership) =>
        BeginResetRecoveryCore(outcome, priorDevicePath, timeout, ownership,
            FindResetCandidates,
            OpenForHandover);

    internal static ResetRecoverySession BeginResetRecovery(SystemResetOutcome outcome, string priorDevicePath,
        TimeSpan timeout, CooperativeOwnership ownership, Func<IReadOnlyList<string>> candidates,
        Func<string, CooperativeOwnership.HandoverReservation, HostSession> open)
    {
        ArgumentNullException.ThrowIfNull(candidates);
        ArgumentNullException.ThrowIfNull(open);
        return BeginResetRecoveryCore(outcome, priorDevicePath, timeout, ownership,
            _ => candidates(), (path, reservation, _) => open(path, reservation));
    }

    private static ResetRecoverySession BeginResetRecoveryCore(SystemResetOutcome outcome, string priorDevicePath,
        TimeSpan timeout, CooperativeOwnership ownership, Func<long, IReadOnlyList<string>> candidates,
        Func<string, CooperativeOwnership.HandoverReservation, long, HostSession> open)
    {
        ValidateResetSearch(outcome, priorDevicePath, timeout);
        ArgumentNullException.ThrowIfNull(ownership);
        ArgumentNullException.ThrowIfNull(candidates);
        ArgumentNullException.ThrowIfNull(open);
        var reservation = ownership.ReserveRecovery();
        HostSession session = ResetRediscoveryOperation.Run(timeout,
            (deadline, reportFailure) => SearchAfterSystemReset(outcome, priorDevicePath, deadline, candidates,
                (path, end) => open(path, reservation, end), reportFailure), reservation);
        return new ResetRecoverySession(session, ownership);
    }

    internal static HostSession OpenAfterSystemReset(SystemResetOutcome outcome, string priorDevicePath,
        TimeSpan timeout, CooperativeOwnership ownership, CooperativeOwnershipAssurance assurance,
        Func<IReadOnlyList<string>> candidates,
        Func<string, CooperativeOwnership.HandoverReservation, HostSession> open)
    {
        ArgumentNullException.ThrowIfNull(candidates);
        ArgumentNullException.ThrowIfNull(open);
        return OpenAfterSystemResetCore(outcome, priorDevicePath, timeout, ownership, assurance,
            _ => candidates(), (path, reservation, _) => open(path, reservation));
    }

    private static HostSession OpenAfterSystemResetCore(SystemResetOutcome outcome, string priorDevicePath,
        TimeSpan timeout, CooperativeOwnership ownership, CooperativeOwnershipAssurance assurance,
        Func<long, IReadOnlyList<string>> candidates,
        Func<string, CooperativeOwnership.HandoverReservation, long, HostSession> open)
    {
        ValidateResetSearch(outcome, priorDevicePath, timeout);
        ArgumentNullException.ThrowIfNull(ownership);
        ArgumentNullException.ThrowIfNull(candidates);
        ArgumentNullException.ThrowIfNull(open);
        var reservation = ownership.ReserveHandover(assurance);
        return ResetRediscoveryOperation.Run(timeout,
            (deadline, reportFailure) => SearchAfterSystemReset(outcome, priorDevicePath, deadline, candidates,
                (path, end) => open(path, reservation, end), reportFailure), reservation);
    }

    private static IReadOnlyList<string> FindResetCandidates(long deadline) =>
        HidDiscovery.CandidatesWithinDeadline(null, () => CheckResetDeadline(deadline))
            .Select(device =>
            {
                CheckResetDeadline(deadline);
                string path = device.DevicePath;
                CheckResetDeadline(deadline);
                return path;
            }).ToArray();

    private static HostSession OpenForReset(string path, long deadline) =>
        OpenForReset(path, deadline, null);

    private static HostSession OpenForHandover(string path, CooperativeOwnership.HandoverReservation reservation,
        long deadline) => OpenForReset(path, deadline, reservation);

    private static HostSession OpenForReset(string path, long deadline,
        CooperativeOwnership.HandoverReservation? reservation)
    {
        void CheckDeadline() => CheckResetDeadline(deadline);
        HidDevice[] matches = HidDiscovery.CandidatesWithinDeadline(path, CheckDeadline).ToArray();
        CheckDeadline();
        if (matches.Length != 1) throw new IOException("Selected OHBP HID interface was not found");
        reservation?.Attach();
        HidReportBackend backend;
        try { backend = new HidReportBackend(HidSharpReportDevice.Open(matches[0], CheckDeadline)); }
        catch (Exception error)
        {
            try { reservation?.Owner.Detach(); }
            catch (Exception cleanup) { throw new AggregateException("HID open and ownership cleanup failed", error, cleanup); }
            throw;
        }
        return HostSession.OpenForRediscovery(backend, reservation?.Owner, deadline);
    }

    internal static HostSession OpenAfterSystemReset(SystemResetOutcome outcome, string priorDevicePath,
        TimeSpan timeout, Func<IReadOnlyList<string>> candidates, Func<string, HostSession> open)
    {
        ValidateResetSearch(outcome, priorDevicePath, timeout);
        ArgumentNullException.ThrowIfNull(candidates);
        ArgumentNullException.ThrowIfNull(open);
        return ResetRediscoveryOperation.Run(timeout,
            (deadline, reportFailure) => SearchAfterSystemReset(outcome, priorDevicePath, deadline,
                _ => candidates(), (path, _) => open(path), reportFailure), null);
    }

    private static HostSession SearchAfterSystemReset(SystemResetOutcome outcome, string priorDevicePath,
        long deadline, Func<long, IReadOnlyList<string>> candidates, Func<string, long, HostSession> open,
        Action<Exception> reportFailure, Action<string>? selectedPath = null)
    {
        var prior = outcome.PriorIdentity;
        Exception? last = null;
        void CheckDeadline() => CheckResetDeadline(deadline);
        while (true)
        {
            if (Environment.TickCount64 >= deadline)
                throw new TimeoutException("System Reset restart was not confirmed in time", last);
            try
            {
                IReadOnlyList<string> paths = candidates(deadline);
                CheckDeadline();
                string path = paths.Contains(priorDevicePath) ? priorDevicePath
                    : paths.Count == 1 ? paths[0]
                    : throw new IOException(paths.Count == 0
                        ? "The adapter has not returned"
                        : "Several adapters are present; the returning adapter cannot be identified");
                HostSession session = open(path, deadline);
                try
                {
                    CheckDeadline();
                    if (session.Identity with { SessionId = prior.SessionId } != prior)
                        throw new IOException("The returning adapter does not match the reset adapter");
                    if (session.Identity.SessionId == prior.SessionId)
                        throw new IOException("The returning adapter reported the prior session ID");
                    if (session.ReadSystemStatusForRediscovery(deadline) != SystemResetStatus.Ready)
                        throw new IOException("The returning adapter is not Ready");
                    CheckDeadline();
                    selectedPath?.Invoke(path);
                    return session;
                }
                catch (Exception error)
                {
                    try { session.DisposeForRediscovery(); }
                    catch (Exception cleanup)
                    {
                        throw new AggregateException("Reset rediscovery and session cleanup failed", error, cleanup);
                    }
                    throw;
                }
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException
                or OhbpFormatException or TimeoutException)
            {
                last = error;
                reportFailure(error);
            }
            long left = deadline - Environment.TickCount64;
            if (left <= 0) throw new TimeoutException("System Reset restart was not confirmed in time", last);
            Thread.Sleep(TimeSpan.FromMilliseconds(Math.Min(left, (long)RediscoveryPause.TotalMilliseconds)));
        }
    }

    private static void CheckResetDeadline(long deadline)
    {
        if (Environment.TickCount64 >= deadline)
            throw new TimeoutException("System Reset restart was not confirmed in time");
    }

    private static void ValidateResetSearch(SystemResetOutcome outcome, string priorDevicePath, TimeSpan timeout)
    {
        ArgumentNullException.ThrowIfNull(outcome);
        ArgumentException.ThrowIfNullOrEmpty(priorDevicePath);
        ArgumentOutOfRangeException.ThrowIfLessThanOrEqual(timeout, TimeSpan.Zero);
        if (!outcome.Accepted)
            throw new InvalidOperationException("System Reset acceptance is unknown; restart cannot be confirmed");
    }
}
