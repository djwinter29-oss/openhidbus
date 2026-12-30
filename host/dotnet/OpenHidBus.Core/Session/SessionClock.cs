// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Diagnostics;
using System.ComponentModel;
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
/// does not. Windows compares system uptime including sleep with unbiased
/// interrupt time; macOS compares continuous Mach time with awake-only Mach
/// time. Elsewhere the stopwatch is used without suspend observation.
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

    [StructLayout(LayoutKind.Sequential)]
    private struct MachTimebase
    {
        public uint Numerator;
        public uint Denominator;
    }

    private readonly object _gate = new();
    private readonly Func<TimeSpan>? _bootTime;
    private readonly Func<TimeSpan>? _awakeTime;
    private TimeSpan _offset;
    private long _epoch;

    internal static SystemSessionClock Instance { get; } = new();

    private SystemSessionClock()
    {
        if (OperatingSystem.IsLinux() && IntPtr.Size == 8 && TryRead(ClockBoottime, out _)
            && TryRead(ClockMonotonic, out _))
        {
            _bootTime = () => ReadLinux(ClockBoottime);
            _awakeTime = () => ReadLinux(ClockMonotonic);
        }
        else if (OperatingSystem.IsWindows())
        {
            _bootTime = WindowsBootTime;
            _awakeTime = WindowsAwakeTime;
        }
        else if (OperatingSystem.IsMacOS())
        {
            if (MachTimebaseInfo(out MachTimebase timebase) != 0
                || timebase.Numerator == 0 || timebase.Denominator == 0)
                throw new IOException("Unable to read the macOS Mach timebase");
            _bootTime = () => ConvertMachTime(MachContinuousTime(), timebase.Numerator, timebase.Denominator);
            _awakeTime = () => ConvertMachTime(MachAbsoluteTime(), timebase.Numerator, timebase.Denominator);
        }
        if (_bootTime is not null) _offset = Offset();
    }

    internal SystemSessionClock(Func<TimeSpan> bootTime, Func<TimeSpan> awakeTime)
    {
        _bootTime = bootTime ?? throw new ArgumentNullException(nameof(bootTime));
        _awakeTime = awakeTime ?? throw new ArgumentNullException(nameof(awakeTime));
        _offset = Offset();
    }

    internal bool ObservesSuspend => _bootTime is not null;

    public TimeSpan Now => _bootTime?.Invoke() ?? Stopwatch.GetElapsedTime(0);

    public long SuspendEpoch
    {
        get
        {
            if (_bootTime is null) return 0;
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

    private TimeSpan Offset() => _bootTime!() - _awakeTime!();

    private static TimeSpan ReadLinux(int clock) => TryRead(clock, out var value)
        ? value : throw new IOException("Unable to read the Linux session clock");

    private static TimeSpan WindowsBootTime() =>
        TimeSpan.FromTicks(checked((long)GetTickCount64() * TimeSpan.TicksPerMillisecond));

    private static TimeSpan WindowsAwakeTime()
    {
        if (!QueryUnbiasedInterruptTime(out ulong ticks))
            throw new IOException("Unable to read Windows unbiased interrupt time",
                new Win32Exception(Marshal.GetLastPInvokeError()));
        return TimeSpan.FromTicks(checked((long)ticks));
    }

    internal static TimeSpan ConvertMachTime(ulong ticks, uint numerator, uint denominator) =>
        TimeSpan.FromTicks(checked((long)((UInt128)ticks * numerator / denominator / 100)));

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

    [DllImport("kernel32.dll")]
    private static extern ulong GetTickCount64();

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool QueryUnbiasedInterruptTime(out ulong unbiasedTime);

    [DllImport("/usr/lib/libSystem.B.dylib", EntryPoint = "mach_timebase_info")]
    private static extern int MachTimebaseInfo(out MachTimebase info);

    [DllImport("/usr/lib/libSystem.B.dylib", EntryPoint = "mach_continuous_time")]
    private static extern ulong MachContinuousTime();

    [DllImport("/usr/lib/libSystem.B.dylib", EntryPoint = "mach_absolute_time")]
    private static extern ulong MachAbsoluteTime();
}
