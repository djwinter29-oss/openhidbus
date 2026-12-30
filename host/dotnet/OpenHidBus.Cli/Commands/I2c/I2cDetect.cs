// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Globalization;
using HidSharp;
using OpenHidBus.HidSharp;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Cli;

internal sealed record ScanOptions(int Channel, string? Device, uint? Rate, bool Yes,
    bool ReadProbe, int Start, int End, string? Config = null, bool ConfirmBoard = false,
    IReadOnlyList<int>? NoExternalSelects = null);

internal static class I2cDetect
{
    private const string Usage = "Usage: ohbp i2cdetect [--device PATH] [--config FILE] [--confirm-board] " +
        "[--no-external-selects CHANNEL]... [--i2c-rate-hz HZ] [-y] " +
        "[--probe-mode write|read] [--start-address ADDRESS] [--end-address ADDRESS] I2CBUS";

    internal static int Run(string[] args)
    {
        if (Program.HelpRequested(args, "--device", "--config", "--no-external-selects",
            "--i2c-rate-hz", "--probe-mode", "--start-address", "--end-address"))
        {
            Console.WriteLine(Usage);
            return 0;
        }
        ScanOptions options;
        BoardConfiguration? config;
        try
        {
            options = Parse(args);
            config = options.Config is null ? null : BoardConfiguration.Load(options.Config);
            if (config?.Device is not null && options.Device is not null && config.Device != options.Device)
                throw new ArgumentException("Command and configuration device paths conflict");
            if (config?.Device is not null) Program.ValidatePath(config.Device);
            if (config is not null)
                options = options with { Rate = config.I2cRate(options.Channel, options.Rate, options.ConfirmBoard) };
        }
        catch (Exception error) when (error is ArgumentException or InvalidOperationException)
        {
            Console.Error.WriteLine($"ohbp: {error.Message}");
            Console.Error.WriteLine(Usage);
            return 2;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            Console.Error.WriteLine($"ohbp: cannot read configuration: {error.Message}");
            return 1;
        }
        if (!options.Yes)
        {
            Console.Error.Write("WARNING: scanning sends one address probe to each selected I2C address; " +
                "targets may react, and ACK does not identify a device.");
            if (options.ReadProbe)
                Console.Error.Write(" Read-direction probes can leave a target holding SDA low.");
            Console.Error.Write(" Continue? [y/N] ");
            Console.Error.Flush();
            string? answer = Console.ReadLine();
            if (!string.Equals(answer?.Trim(), "y", StringComparison.OrdinalIgnoreCase)
                && !string.Equals(answer?.Trim(), "yes", StringComparison.OrdinalIgnoreCase))
            {
                Console.Error.WriteLine("Aborted.");
                return 1;
            }
        }
        try
        {
            if (options.Device is not null) Program.ValidatePath(options.Device);
            var candidates = HidDiscovery.Candidates(options.Device);
            if (candidates.Count != 1)
                throw new InvalidOperationException(options.Device is not null && candidates.Count == 0
                    ? "Selected OHBP HID interface was not found"
                    : "Select exactly one OHBP interface; use --device PATH when multiple candidates exist");
            HidDevice device = candidates[0];
            Program.ValidatePath(device.DevicePath);
            using var session = HidSession.Open(device);
            int[] declarations = options.NoExternalSelects?.ToArray() ?? [];
            if (declarations.Any(channel => channel >= session.Identity.SpiCount))
                throw new ArgumentException("External-select declaration references an unadvertised SPI channel");
            string? systemPath = OperatingSystem.IsLinux() && config?.Device?.StartsWith("/dev/", StringComparison.Ordinal) == true
                ? device.GetFileSystemName() : null;
            config?.ValidateAdapter(device.DevicePath, systemPath, session.Identity.I2cCount,
                session.Identity.SpiCount, channel => session.ReadSpiInfo(channel).CsCount, declarations);
            var info = session.ReadI2cInfo(options.Channel);
            if ((info.Features & (options.ReadProbe ? 0x10 : 0x04)) == 0)
                throw new NotSupportedException($"Adapter does not advertise {(options.ReadProbe ? "read" : "write")}-direction address probes");
            session.EnableUnverifiedBusIo();
            using var channel = session.I2c(options.Channel);
            int interrupted = 0;
            ConsoleCancelEventHandler handler = (_, eventArgs) =>
            {
                eventArgs.Cancel = true;
                Interlocked.Exchange(ref interrupted, 1);
            };
            Console.CancelKeyPress += handler;
            try
            {
                return ScanAsync(options, Console.Out, Console.Error,
                    address => options.ReadProbe
                        ? channel.ProbeReadAsync(address, options.Rate)
                        : channel.ProbeWriteAsync(address, options.Rate),
                    () => Volatile.Read(ref interrupted) != 0).GetAwaiter().GetResult();
            }
            finally { Console.CancelKeyPress -= handler; }
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException
            or InvalidOperationException or ArgumentException or NotSupportedException
            or AggregateException or OhbpFormatException or TimeoutException or OperationCanceledException)
        {
            Console.Error.WriteLine($"ohbp: {error.Message}");
            return 1;
        }
    }

    internal static ScanOptions Parse(string[] args)
    {
        string? device = null;
        uint? rate = null;
        bool yes = false, read = false;
        bool confirmBoard = false;
        string? config = null;
        List<int>? noExternalSelects = null;
        int start = 0x08, end = 0x77;
        int? channel = null;
        var seen = new HashSet<string>();
        for (int i = 0; i < args.Length; i++)
        {
            string arg = args[i];
            if (channel is not null) throw new ArgumentException("Options must precede I2CBUS");
            if (arg == "-y")
            {
                if (!seen.Add(arg)) throw new ArgumentException("Duplicate -y option");
                yes = true;
                continue;
            }
            if (arg == "--confirm-board")
            {
                if (!seen.Add(arg)) throw new ArgumentException("Duplicate --confirm-board option");
                confirmBoard = true;
                continue;
            }
            if (arg.StartsWith("--", StringComparison.Ordinal))
            {
                if (arg != "--no-external-selects" && !seen.Add(arg))
                    throw new ArgumentException($"Duplicate option {arg}");
                if (++i == args.Length) throw new ArgumentException($"Missing value for {arg}");
                string value = args[i];
                switch (arg)
                {
                    case "--device":
                        if (string.IsNullOrEmpty(value)) throw new ArgumentException("Device path is empty");
                        device = value;
                        break;
                    case "--config":
                        if (string.IsNullOrEmpty(value)) throw new ArgumentException("Configuration path is empty");
                        config = value;
                        break;
                    case "--no-external-selects":
                        int selectChannel = ParseNumber(value, "SPI channel");
                        if (selectChannel is < 0 or > 15)
                            throw new ArgumentException("SPI channel must be between 0 and 15");
                        (noExternalSelects ??= []).Add(selectChannel);
                        break;
                    case "--i2c-rate-hz":
                        int frequency = ParseNumber(value, "I2C rate");
                        if (frequency is < 1 or > 1_000_000)
                            throw new ArgumentException("I2C rate must be between 1 Hz and 1 MHz");
                        rate = (uint)frequency;
                        break;
                    case "--probe-mode":
                        read = value switch
                        {
                            "write" => false,
                            "read" => true,
                            _ => throw new ArgumentException("Probe mode must be write or read")
                        };
                        break;
                    case "--start-address": start = ParseNumber(value, "start address"); break;
                    case "--end-address": end = ParseNumber(value, "end address"); break;
                    default: throw new ArgumentException($"Unknown option {arg}");
                }
            }
            else channel = ParseNumber(arg, "I2C channel");
        }
        if (channel is null or < 0 or > 15)
            throw new ArgumentException("I2C channel must be between 0 and 15");
        if (start is < 0x08 or > 0x77 || end is < 0x08 or > 0x77 || start > end)
            throw new ArgumentException("Scan range must be ordered within 0x08..0x77");
        return new ScanOptions(channel.Value, device, rate, yes, read, start, end, config, confirmBoard, noExternalSelects);
    }

    private static int ParseNumber(string value, string name)
    {
        bool hex = value.StartsWith("0x", StringComparison.OrdinalIgnoreCase);
        if (!int.TryParse(hex ? value[2..] : value,
            hex ? NumberStyles.AllowHexSpecifier : NumberStyles.None, CultureInfo.InvariantCulture, out int result))
            throw new ArgumentException($"Invalid {name}");
        return result;
    }

    internal static async Task<int> ScanAsync(ScanOptions options, TextWriter output, TextWriter error,
        Func<int, Task<I2cOperationResult>> probe, Func<bool> interrupted)
    {
        var scan = new ScanOutput(options.Start, options.End, output);
        int exitCode = 0;
        int accepted = 0;
        string? failure = null;
        I2cOperationResult? lastResult = null;

        void ReportClock()
        {
            if (lastResult is { Transfer: not null, ClockPreparation: { } clock })
                error.WriteLine($"ohbp: earlier clock response status 0x{clock.Status:x2}" +
                    (clock.ClockHz is { } rate ? $", rate {rate} Hz" : ""));
        }

        bool Render(Action render)
        {
            try
            {
                render();
                return true;
            }
            catch (IOException exception)
            {
                string status = lastResult?.Transfer is { } transfer
                    ? $", last peer status 0x{transfer.Status:x2}" : "";
                error.WriteLine($"ohbp: scan output failed: {exception.Message}; " +
                    $"{accepted} accepted probe result(s){status}; probes will not be retried");
                ReportClock();
                if (failure is not null) error.WriteLine($"ohbp: {failure}");
                if (failure is null && lastResult?.InfoError is { } infoError)
                    error.WriteLine($"ohbp: INFO check failed: {infoError.Message}");
                return false;
            }
        }

        if (!Render(scan.Start)) return interrupted() ? 130 : 1;
        for (int address = options.Start; address <= options.End; address++)
        {
            if (interrupted())
            {
                exitCode = 130;
                break;
            }
            I2cOperationResult result;
            try { result = await probe(address).ConfigureAwait(false); }
            catch (Exception exception) when (exception is IOException or TimeoutException
                or InvalidOperationException or ArgumentException or NotSupportedException
                or AggregateException or OhbpFormatException or OperationCanceledException)
            {
                exitCode = 1;
                string preparation = exception is ChannelPreparationException { Clock: { } clock }
                    ? $" Earlier clock response: status 0x{clock.Status:x2}, rate {clock.ClockHz} Hz."
                    : "";
                string cause = exception is ChannelPreparationException { InnerException: { } inner }
                    ? $" Cause: {inner.Message}." : "";
                failure = exception.Message + preparation + cause +
                    " Completion may be unknown; check the peripheral before continuing";
                break;
            }
            lastResult = result;
            if (result.Transfer is { Status: 0 or 0x10 } transfer)
            {
                accepted++;
                if (!Render(() => scan.Result(address, transfer.Status == 0)))
                    return interrupted() ? 130 : 1;
            }
            else
            {
                exitCode = 1;
                failure = result.Transfer is { } rejected
                    ? $"Probe failed with status 0x{rejected.Status:x2}"
                    : result.ClockPreparation is { } clock
                        ? $"Clock preparation returned status 0x{clock.Status:x2}" +
                            (clock.ClockHz is { } rate ? $", rate {rate} Hz" : "") + "; probe was not submitted"
                        : "Probe was not submitted";
            }
            if (result.InfoError is not null)
            {
                exitCode = 1;
                failure = $"{failure}{(failure is null ? "" : "; ")}INFO check failed: {result.InfoError.Message}";
            }
            if (exitCode != 0) break;
        }
        if (interrupted()) exitCode = 130;
        if (!Render(scan.Finish)) return interrupted() ? 130 : 1;
        if (exitCode != 0)
        {
            ReportClock();
            if (failure is not null) error.WriteLine($"ohbp: {failure}");
            error.WriteLine("ohbp: scan incomplete; ?? marks addresses without a confirmed result");
        }
        return exitCode;
    }

    private sealed class ScanOutput(int start, int end, TextWriter output)
    {
        private int _next;
        private bool _rowStarted;

        internal void Start()
        {
            output.WriteLine("     " + string.Join("  ", Enumerable.Range(0, 16).Select(column => column.ToString("x"))));
            WriteUntil(start, -1, false);
        }

        internal void Result(int address, bool found) => WriteUntil(address + 1, address, found);
        internal void Finish() => WriteUntil(0x80, -1, false);

        private void WriteUntil(int limit, int foundAddress, bool found)
        {
            while (_next < limit)
            {
                if (!_rowStarted)
                {
                    output.Write($"{_next:x2}:");
                    _rowStarted = true;
                }
                string cell = _next < start || _next > end ? "  "
                    : _next == foundAddress ? found ? $"{_next:x2}" : "--" : "??";
                output.Write($" {cell}");
                _next++;
                if (_next % 16 == 0)
                {
                    output.WriteLine();
                    _rowStarted = false;
                }
            }
            output.Flush();
        }
    }
}
