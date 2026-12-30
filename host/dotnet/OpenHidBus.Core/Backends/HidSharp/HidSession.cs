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
        return HostSession.Open(new HidReportBackend(HidSharpReportDevice.Open(device)));
    }

    /// <summary>Open a HID interface while retaining an acquired cooperative guard.</summary>
    public static HostSession Open(HidDevice device, CooperativeOwnership ownership)
    {
        ArgumentNullException.ThrowIfNull(device);
        ArgumentNullException.ThrowIfNull(ownership);
        ownership.Attach();
        HidReportBackend backend;
        try { backend = new HidReportBackend(HidSharpReportDevice.Open(device)); }
        catch (Exception error)
        {
            try { ownership.Detach(); }
            catch (Exception cleanup) { throw new AggregateException("HID open and ownership cleanup failed", error, cleanup); }
            throw;
        }
        return HostSession.OpenAttached(backend, ownership);
    }

    /// <summary>Open one OHBP candidate by its HidSharp path or Linux hidraw path.</summary>
    public static HostSession Open(string devicePath)
    {
        ArgumentException.ThrowIfNullOrEmpty(devicePath);
        HidDevice[] matches = HidDiscovery.Candidates(devicePath).ToArray();
        if (matches.Length != 1) throw new IOException("Selected OHBP HID interface was not found");
        return Open(matches[0]);
    }

    /// <summary>Open one selected candidate with an acquired cooperative guard.</summary>
    public static HostSession Open(string devicePath, CooperativeOwnership ownership)
    {
        ArgumentException.ThrowIfNullOrEmpty(devicePath);
        ArgumentNullException.ThrowIfNull(ownership);
        HidDevice[] matches = HidDiscovery.Candidates(devicePath).ToArray();
        if (matches.Length != 1) throw new IOException("Selected OHBP HID interface was not found");
        return Open(matches[0], ownership);
    }

    /// <summary>
    /// After an accepted System Reset, re-discover the returning adapter and open
    /// a session on it. The prior path is preferred; a changed path is followed
    /// only when it is the sole candidate. The opened adapter must report the
    /// prior identity with a changed session ID and Ready status. The deadline
    /// is checked between attempts, so one bounded open may overrun it. Call
    /// <see cref="HostSession.EnableBusIoAfterSystemReset"/> to use channels.
    /// </summary>
    public static HostSession OpenAfterSystemReset(SystemResetOutcome outcome, string priorDevicePath, TimeSpan timeout) =>
        OpenAfterSystemReset(outcome, priorDevicePath, timeout,
            () => HidDiscovery.Candidates().Select(device => device.DevicePath).ToArray(), Open);

    internal static HostSession OpenAfterSystemReset(SystemResetOutcome outcome, string priorDevicePath,
        TimeSpan timeout, Func<IReadOnlyList<string>> candidates, Func<string, HostSession> open)
    {
        ArgumentNullException.ThrowIfNull(outcome);
        ArgumentException.ThrowIfNullOrEmpty(priorDevicePath);
        ArgumentOutOfRangeException.ThrowIfLessThanOrEqual(timeout, TimeSpan.Zero);
        if (!outcome.Accepted)
            throw new InvalidOperationException("System Reset acceptance is unknown; restart cannot be confirmed");
        var prior = outcome.PriorIdentity;
        long deadline = Environment.TickCount64 + (long)Math.Ceiling(timeout.TotalMilliseconds);
        Exception? last = null;
        while (true)
        {
            try
            {
                IReadOnlyList<string> paths = candidates();
                string path = paths.Contains(priorDevicePath) ? priorDevicePath
                    : paths.Count == 1 ? paths[0]
                    : throw new IOException(paths.Count == 0
                        ? "The adapter has not returned"
                        : "Several adapters are present; the returning adapter cannot be identified");
                HostSession session = open(path);
                try
                {
                    if (session.Identity with { SessionId = prior.SessionId } != prior)
                        throw new IOException("The returning adapter does not match the reset adapter");
                    if (session.Identity.SessionId == prior.SessionId)
                        throw new IOException("The returning adapter reported the prior session ID");
                    if (session.ReadSystemStatus() != SystemResetStatus.Ready)
                        throw new IOException("The returning adapter is not Ready");
                    return session;
                }
                catch
                {
                    session.Dispose();
                    throw;
                }
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException
                or OhbpFormatException or TimeoutException)
            {
                last = error;
            }
            long left = deadline - Environment.TickCount64;
            if (left <= 0) throw new TimeoutException("System Reset restart was not confirmed in time", last);
            Thread.Sleep(TimeSpan.FromMilliseconds(Math.Min(left, (long)RediscoveryPause.TotalMilliseconds)));
        }
    }
}
