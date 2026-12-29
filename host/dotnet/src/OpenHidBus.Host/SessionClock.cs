// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Diagnostics;
using System.Runtime.InteropServices;

namespace OpenHidBus.Host;

/// <summary>Clock used for channel total-wait limits and suspend observation.</summary>
internal interface ISessionClock
{
    /// <summary>A timestamp that advances through system suspend where supported.</summary>
    TimeSpan Now { get; }

    /// <summary>Increments each time a system suspend interval is observed.</summary>
    long SuspendEpoch { get; }
}

/// <summary>
/// On Linux, <c>CLOCK_BOOTTIME</c> includes suspend and <c>CLOCK_MONOTONIC</c>
/// does not, so growth in their difference identifies a resume. Elsewhere the
/// stopwatch is used and suspend is not observed; the total-wait limit then
/// follows the platform's stopwatch behavior.
/// </summary>
internal sealed class SystemSessionClock : ISessionClock
{
    private const int ClockMonotonic = 1;
    private const int ClockBoottime = 7;
    private static readonly TimeSpan SuspendThreshold = TimeSpan.FromMilliseconds(50);

    [StructLayout(LayoutKind.Sequential)]
    private struct TimeSpec
    {
        public nint Seconds;
        public nint Nanoseconds;
    }

    private readonly object _gate = new();
    private readonly bool _linux;
    private TimeSpan _offset;
    private long _epoch;

    internal static SystemSessionClock Instance { get; } = new();

    private SystemSessionClock()
    {
        _linux = OperatingSystem.IsLinux() && IntPtr.Size == 8 && TryRead(ClockBoottime, out _)
            && TryRead(ClockMonotonic, out _);
        if (_linux) _offset = Offset();
    }

    internal bool ObservesSuspend => _linux;

    public TimeSpan Now => _linux && TryRead(ClockBoottime, out var now) ? now : Stopwatch.GetElapsedTime(0);

    public long SuspendEpoch
    {
        get
        {
            if (!_linux) return 0;
            lock (_gate)
            {
                TimeSpan offset = Offset();
                if (offset - _offset >= SuspendThreshold)
                {
                    _offset = offset;
                    _epoch++;
                }
                return _epoch;
            }
        }
    }

    private static TimeSpan Offset()
    {
        TryRead(ClockMonotonic, out var monotonic);
        TryRead(ClockBoottime, out var boot);
        return boot - monotonic;
    }

    private static bool TryRead(int clock, out TimeSpan value)
    {
        value = TimeSpan.Zero;
        try
        {
            if (ClockGetTime(clock, out TimeSpec spec) != 0) return false;
            value = TimeSpan.FromTicks(spec.Seconds * TimeSpan.TicksPerSecond + spec.Nanoseconds / 100);
            return true;
        }
        catch (Exception error) when (error is DllNotFoundException or EntryPointNotFoundException)
        {
            return false;
        }
    }

    [DllImport("libc", EntryPoint = "clock_gettime", SetLastError = true)]
    private static extern int ClockGetTime(int clock, out TimeSpec spec);
}
