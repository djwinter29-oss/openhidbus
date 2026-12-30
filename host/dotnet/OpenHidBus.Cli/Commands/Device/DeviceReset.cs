// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Globalization;
using System.Text.Json;
using OpenHidBus.HidSharp;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Cli;

internal static class DeviceReset
{
    private const string Usage = "Usage: ohbp device reset [--device PATH] [--timeout SECONDS] [-y]";
    private const string Warning = "WARNING: System Reset interrupts every I2C and SPI channel. " +
        "Continue only if no other program uses the adapter, no earlier reset can still arrive, " +
        "and a board-wide reset is safe.";

    internal static int Run(string[] args) => Run(args, Console.In, Console.Out, Console.Error, Open, Rediscover);

    internal static int Run(string[] args, TextReader input, TextWriter output, TextWriter error,
        Func<string?, (HostSession Session, string Path)> open,
        Func<SystemResetOutcome, string, TimeSpan, (HostSession Session, string Path)> rediscover)
    {
        if (Program.HelpRequested(args, "--device", "--timeout"))
        {
            output.WriteLine(Usage);
            output.WriteLine(Warning);
            output.WriteLine("-y confirms these assurances; --timeout defaults to 5 seconds.");
            return 0;
        }

        string? path = null;
        TimeSpan timeout = TimeSpan.FromSeconds(5);
        bool yes = false, deviceSeen = false, timeoutSeen = false;
        try
        {
            for (int i = 0; i < args.Length; i++)
            {
                switch (args[i])
                {
                    case "--device" when !deviceSeen && i + 1 < args.Length:
                        deviceSeen = true;
                        path = args[++i];
                        Program.ValidatePath(path);
                        break;
                    case "--timeout" when !timeoutSeen && i + 1 < args.Length:
                        timeoutSeen = true;
                        if (!double.TryParse(args[++i], NumberStyles.Float, CultureInfo.InvariantCulture, out double seconds)
                            || !double.IsFinite(seconds) || seconds <= 0 || seconds > int.MaxValue / 1000.0)
                            throw new ArgumentException("Timeout must be a positive number of seconds");
                        timeout = TimeSpan.FromSeconds(seconds);
                        if (timeout <= TimeSpan.Zero) throw new ArgumentException("Timeout is too small");
                        break;
                    case "-y" or "--yes" when !yes:
                        yes = true;
                        break;
                    default:
                        throw new ArgumentException($"Invalid or repeated reset option: {args[i]}");
                }
            }
        }
        catch (Exception failure) when (failure is ArgumentException or InvalidOperationException)
        {
            error.WriteLine($"ohbp: {failure.Message}");
            error.WriteLine(Usage);
            return 2;
        }

        if (!yes)
        {
            error.Write($"{Warning} Continue? [y/N] ");
            error.Flush();
            string? answer = input.ReadLine()?.Trim();
            if (!string.Equals(answer, "y", StringComparison.OrdinalIgnoreCase)
                && !string.Equals(answer, "yes", StringComparison.OrdinalIgnoreCase))
            {
                error.WriteLine("Aborted.");
                return 1;
            }
        }

        try
        {
            var opened = open(path);
            using var session = opened.Session;
            SystemResetOutcome outcome = session.RequestSystemReset(new SystemResetAuthorization(true, true), TimeSpan.Zero);
            if (!outcome.Accepted)
            {
                error.WriteLine($"ohbp: System Reset acceptance is unknown ({outcome.AcceptanceError?.Message}); " +
                    "the adapter may still reboot. Automatic recovery cannot confirm it; manual intervention is required. " +
                    "Do not repeat the command; check the adapter or reconnect it when safe for the board. Cleanup may still be pending.");
                error.Flush();
                WaitForCleanup(outcome.CleanupCompletion, error);
                return 1;
            }
            try
            {
                TimeSpan remaining = Remaining(timeout, outcome);
                outcome.CleanupCompletion.WaitAsync(remaining).GetAwaiter().GetResult();
                remaining = Remaining(timeout, outcome);
                var returned = rediscover(outcome, opened.Path, remaining);
                ushort sessionId = returned.Session.Identity.SessionId;
                output.WriteLine("System Reset complete; adapter is ready.");
                output.WriteLine($"adapter: {JsonSerializer.Serialize(returned.Path)}");
                output.WriteLine($"session_id: {sessionId}");
                output.Flush();
                try
                {
                    returned.Session.Dispose();
                }
                catch (Exception failure) when (failure is IOException or UnauthorizedAccessException
                    or InvalidOperationException or AggregateException or TimeoutException)
                {
                    error.WriteLine($"ohbp: reset was confirmed, but closing the returning adapter failed: {failure.Message}");
                    return 1;
                }
                return 0;
            }
            catch (Exception failure) when (failure is IOException or UnauthorizedAccessException
                or InvalidOperationException or ArgumentException or NotSupportedException
                or AggregateException or OhbpFormatException or TimeoutException)
            {
                error.WriteLine($"ohbp: System Reset was accepted but restart was not confirmed: {failure.Message}. " +
                    "Automatic recovery could not confirm restart; manual intervention is required. " +
                    "Do not repeat the reset; check the adapter or reconnect it when safe for the board. Cleanup may still be pending.");
                error.Flush();
                WaitForCleanup(outcome.CleanupCompletion, error);
                if (failure is ResetRediscoveryTimeoutException pending)
                    WaitForCleanup(pending.Completion, error);
                return 1;
            }
        }
        catch (Exception failure) when (failure is IOException or UnauthorizedAccessException
            or InvalidOperationException or ArgumentException or NotSupportedException
            or AggregateException or OhbpFormatException or TimeoutException)
        {
            error.WriteLine($"ohbp: {failure.Message}");
            return 1;
        }
    }

    private static void WaitForCleanup(Task completion, TextWriter error)
    {
        try { completion.GetAwaiter().GetResult(); }
        catch (Exception failure)
        {
            error.WriteLine($"ohbp: late reset recovery or cleanup ended: {failure.Message}");
            error.Flush();
        }
    }

    private static TimeSpan Remaining(TimeSpan timeout, SystemResetOutcome outcome)
    {
        TimeSpan remaining = timeout - outcome.ElapsedSinceWrite;
        return remaining > TimeSpan.Zero ? remaining
            : throw new TimeoutException("System Reset restart was not confirmed in time");
    }

    private static (HostSession Session, string Path) Open(string? path)
    {
        var candidates = HidDiscovery.Candidates(path);
        if (candidates.Count != 1)
            throw new InvalidOperationException(path is not null && candidates.Count == 0
                ? "Selected OHBP HID interface was not found"
                : "Select exactly one OHBP interface; use --device PATH when multiple candidates exist");
        var device = candidates[0];
        string selectedPath = device.DevicePath;
        Program.ValidatePath(selectedPath);
        return (HidSession.Open(device), selectedPath);
    }

    private static (HostSession Session, string Path) Rediscover(
        SystemResetOutcome outcome, string path, TimeSpan timeout)
    {
        HostSession session = HidSession.OpenAfterSystemReset(outcome, path, timeout, out string returningPath);
        return (session, returningPath);
    }
}
