// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Globalization;
using System.Text;
using OpenHidBus.HidSharp;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Cli;

internal sealed record SpiOptions(string? Device, string? Config, bool ConfirmBoard, int Channel, int Select,
    byte? PolarityMask, IReadOnlyList<int> NoExternalSelects, uint? Speed, int Mode, bool LsbFirst,
    bool CsHigh, bool Verbose, bool Yes, byte[] Payload);

internal static class SpiDevTest
{
    private const string Usage =
        "Usage: ohbp spidev_test [--device PATH|-D PATH] [--config FILE] [--confirm-board]\n" +
        "       [--spi-cs-polarity-mask MASK] [--no-external-selects CHANNEL]...\n" +
        "       [--mode MODE | [-H] [-O]] [-L] [-C] [-b BITS] [-d US] [-w US]\n" +
        "       [-s HZ] [-v] [-y] --channel CHANNEL --cs SELECT -p PAYLOAD";

    internal static int Run(string[] args)
    {
        if (Program.HelpRequested(args, "--device", "-D", "--config", "--channel", "--cs",
            "--spi-cs-polarity-mask", "--no-external-selects", "-s", "--speed", "-p",
            "--mode", "-b", "--bpw", "-d", "--delay", "-w", "--word-delay"))
        {
            Console.WriteLine(Usage);
            Console.WriteLine("The board-wide polarity mask and no-external-selects declaration must match the board.");
            Console.WriteLine("Saved board settings require --confirm-board; -y skips the exchange confirmation only.");
            return 0;
        }
        SpiOptions options;
        BoardConfiguration? config;
        try
        {
            options = Parse(args);
            config = options.Config is null ? null : BoardConfiguration.Load(options.Config);
            if (config?.Device is not null && options.Device is not null && config.Device != options.Device)
                throw new ArgumentException("Command and configuration device paths conflict");
            if (config?.Device is not null) Program.ValidatePath(config.Device);
            options = ApplyBoardSettings(options, config);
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
        if (!Confirm(options.Yes)) return 1;
        try
        {
            if (options.Device is not null) Program.ValidatePath(options.Device);
            var candidates = HidDiscovery.Candidates(options.Device);
            if (candidates.Count != 1)
                throw new InvalidOperationException(options.Device is not null && candidates.Count == 0
                    ? "Selected OHBP HID interface was not found"
                    : "Select exactly one OHBP interface; use --device PATH when multiple candidates exist");
            var device = candidates[0];
            Program.ValidatePath(device.DevicePath);
            using var session = HidSession.Open(device);
            if (options.NoExternalSelects.Any(channel => channel >= session.Identity.SpiCount))
                throw new ArgumentException("External-select declaration references an unadvertised SPI channel");
            string? systemPath = OperatingSystem.IsLinux() && config?.Device?.StartsWith("/dev/", StringComparison.Ordinal) == true
                ? device.GetFileSystemName() : null;
            config?.ValidateAdapter(device.DevicePath, systemPath, session.Identity.I2cCount,
                session.Identity.SpiCount, channel => session.ReadSpiInfo(channel).CsCount, options.NoExternalSelects);
            var info = session.ReadSpiInfo(options.Channel);
            byte mask = options.PolarityMask!.Value;
            if (options.Select >= info.CsCount || (mask >> info.CsCount) != 0)
                throw new ArgumentException("Select or board polarity mask exceeds the advertised select count");
            var configuration = new SpiConfiguration(mask, info.Settings, info.PostTransferDelayUs,
                info.WordDelayUs == 0xff ? (byte)0 : info.WordDelayUs);
            session.EnableUnverifiedBusIo();
            using var channel = session.Spi(options.Channel, mask, noExternalSelects: true);
            var request = new SpiOperationRequest(configuration, options.Speed, options.Select, options.Mode,
                options.LsbFirst, options.CsHigh, HalfDuplex: false, Fill: 0);
            int interrupted = 0;
            ConsoleCancelEventHandler handler = (_, eventArgs) =>
            {
                eventArgs.Cancel = true;
                Interlocked.Exchange(ref interrupted, 1);
            };
            Console.CancelKeyPress += handler;
            try
            {
                return ExecuteAsync(() => channel.ExchangeAsync(request, options.Payload, options.Payload.Length),
                    options.Payload.Length, options.Verbose, options.Payload, Console.Out, Console.Error,
                    () => Volatile.Read(ref interrupted) != 0).GetAwaiter().GetResult();
            }
            finally { Console.CancelKeyPress -= handler; }
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or InvalidOperationException
            or ArgumentException or NotSupportedException or OhbpFormatException or TimeoutException
            or OperationCanceledException or AggregateException)
        {
            Console.Error.WriteLine($"ohbp: {error.Message}");
            return 1;
        }
    }

    internal static SpiOptions Parse(string[] args)
    {
        string? device = null, config = null;
        int? channel = null, select = null, mode = null;
        byte? mask = null;
        uint? speed = null;
        bool confirm = false, lsb = false, csHigh = false, verbose = false, yes = false, cpha = false, cpol = false;
        byte[]? payload = null;
        var noExternal = new List<int>();
        var seen = new HashSet<string>();
        for (int i = 0; i < args.Length; i++)
        {
            string arg = args[i] switch
            {
                "-D" => "--device", "--speed" => "-s", "--cpha" => "-H", "--cpol" => "-O",
                "--lsb" => "-L", "--cs-high" => "-C", "--bpw" => "-b",
                "--delay" => "-d", "--word-delay" => "-w", "--verbose" => "-v", "--yes" => "-y",
                _ => args[i]
            };
            if (arg != "--no-external-selects" && !seen.Add(arg))
                throw new ArgumentException($"Duplicate option {arg}");
            switch (arg)
            {
                case "--confirm-board": confirm = true; continue;
                case "-H": cpha = true; continue;
                case "-O": cpol = true; continue;
                case "-L": lsb = true; continue;
                case "-C": csHigh = true; continue;
                case "-v": verbose = true; continue;
                case "-y": yes = true; continue;
            }
            if (arg is not ("--device" or "--config" or "--channel" or "--cs" or "--spi-cs-polarity-mask"
                or "--no-external-selects" or "-s" or "-p" or "--mode" or "-b" or "-d" or "-w"))
                throw new ArgumentException($"Unknown option {arg}");
            if (++i == args.Length) throw new ArgumentException($"Missing value for {arg}");
            string value = args[i];
            switch (arg)
            {
                case "--device": device = RequireNonEmpty(value, "device"); break;
                case "--config": config = RequireNonEmpty(value, "configuration"); break;
                case "--channel": channel = ParseBoundedNumber(value, 15, "SPI channel"); break;
                case "--cs": select = ParseBoundedNumber(value, 7, "chip select"); break;
                case "--spi-cs-polarity-mask": mask = (byte)ParseBoundedNumber(value, 255, "SPI polarity mask"); break;
                case "--no-external-selects": noExternal.Add(ParseBoundedNumber(value, 15, "SPI channel")); break;
                case "-s":
                    speed = ParseNumber(value, "SPI speed");
                    if (speed == 0) throw new ArgumentException("SPI speed must be positive");
                    break;
                case "-p": payload = ParsePayload(value); break;
                case "--mode": mode = ParseBoundedNumber(value, 3, "SPI mode"); break;
                case "-b": if (ParseNumber(value, "word size") != 8) throw new ArgumentException("Only 8-bit SPI words are supported"); break;
                case "-d" or "-w": if (ParseNumber(value, "delay") != 0) throw new ArgumentException("Only zero SPI delays are supported"); break;
            }
        }
        if (mode.HasValue && (cpha || cpol)) throw new ArgumentException("--mode cannot be combined with -H or -O");
        if (channel is null || select is null || payload is null)
            throw new ArgumentException("--channel, --cs and -p are required");
        return new SpiOptions(device, config, confirm, channel.Value, select.Value, mask, noExternal,
            speed, mode ?? ((cpol ? 2 : 0) | (cpha ? 1 : 0)), lsb, csHigh, verbose, yes, payload);
    }

    internal static SpiOptions ApplyBoardSettings(SpiOptions options, BoardConfiguration? config)
    {
        byte? mask = options.PolarityMask;
        var declared = options.NoExternalSelects.ToList();
        bool used = false;
        if (config is not null && config.Spi.TryGetValue(options.Channel, out var saved))
        {
            if (saved.PolarityMask is byte savedMask)
            {
                if (mask is not null && mask != savedMask)
                    throw new ArgumentException("Command and configuration SPI polarity masks conflict");
                mask = savedMask;
                used = true;
            }
            if (saved.NoExternalSelects && !declared.Contains(options.Channel))
            {
                declared.Add(options.Channel);
                used = true;
            }
        }
        if (used && !options.ConfirmBoard) throw new ArgumentException("Saved board settings require --confirm-board");
        if (mask is null) throw new ArgumentException("SPI requires a trusted board-wide polarity mask");
        if (!declared.Contains(options.Channel)) throw new ArgumentException("SPI requires --no-external-selects for the selected channel");
        if (((mask.Value & (1 << options.Select)) != 0) != options.CsHigh)
            throw new ArgumentException("Selected polarity conflicts with the trusted board mask");
        return options with { PolarityMask = mask, NoExternalSelects = declared };
    }

    internal static async Task<int> ExecuteAsync(Func<Task<SpiOperationResult>> exchange, int requested,
        bool verbose, byte[] payload, TextWriter output, TextWriter error, Func<bool> interrupted)
    {
        if (interrupted())
        {
            error.WriteLine("ohbp: interrupted before the SPI exchange was submitted");
            return 130;
        }
        SpiOperationResult result;
        try { result = await exchange().ConfigureAwait(false); }
        catch (Exception failure) when (failure is IOException or InvalidOperationException or ArgumentException
            or NotSupportedException or OhbpFormatException or TimeoutException or OperationCanceledException or AggregateException)
        {
            if (failure is ChannelPreparationException { Configuration: { } configuration })
                error.WriteLine($"ohbp: earlier configuration response status 0x{configuration.Status:x2}");
            if (failure is ChannelPreparationException { Clock: { } clock })
                error.WriteLine($"ohbp: earlier clock response status 0x{clock.Status:x2}, rate {clock.ClockHz} Hz");
            if (failure is ChannelPreparationException { InnerException: { } cause })
                error.WriteLine($"ohbp: {cause.Message}");
            error.WriteLine($"ohbp: {failure.Message}; completion may be unknown; assess the peripheral before continuing");
            return interrupted() ? 130 : 1;
        }
        bool success = result.Exchange is { Status: 0 } && result.InfoError is null;
        if (!success && result.Configuration is { } configurationResult)
            error.WriteLine($"ohbp: configuration response status 0x{configurationResult.Status:x2}");
        if (!success && result.Clock is { } clockResult)
            error.WriteLine($"ohbp: clock response status 0x{clockResult.Status:x2}" +
                (clockResult.ClockHz is { } rate ? $", rate {rate} Hz" : ""));
        if (result.Exchange is { } transfer && transfer.ReadData.Length > 0)
        {
            try
            {
                if (!success)
                    output.WriteLine(string.Join(" ", transfer.ReadData.Select(value => $"0x{value:x2}")));
                else if (verbose)
                {
                    output.WriteLine($"TX | {string.Join(" ", payload.Select(value => $"{value:X2}"))}");
                    output.WriteLine($"RX | {string.Join(" ", transfer.ReadData.Select(value => $"{value:X2}"))}");
                }
                else output.WriteLine(Convert.ToHexStringLower(transfer.ReadData));
                output.Flush();
            }
            catch (IOException failure)
            {
                string written = transfer.WriteCount == ushort.MaxValue ? "unknown" : transfer.WriteCount.ToString(CultureInfo.InvariantCulture);
                error.WriteLine($"ohbp: cannot write SPI result: {failure.Message}; peer status 0x{transfer.Status:x2}, " +
                    $"write count {written}, read count {transfer.ReadData.Length}; the exchange will not be retried");
                if (success && result.Configuration is { } outputConfiguration)
                    error.WriteLine($"ohbp: configuration response status 0x{outputConfiguration.Status:x2}");
                if (success && result.Clock is { } outputClock)
                    error.WriteLine($"ohbp: clock response status 0x{outputClock.Status:x2}" +
                        (outputClock.ClockHz is { } rate ? $", rate {rate} Hz" : ""));
                if (result.InfoError is not null) error.WriteLine($"ohbp: INFO check failed: {result.InfoError.Message}");
                return interrupted() ? 130 : 1;
            }
        }
        if (!success && result.Exchange is { } failed)
        {
            string written = failed.WriteCount == ushort.MaxValue ? "unknown" : failed.WriteCount.ToString(CultureInfo.InvariantCulture);
            error.WriteLine($"ohbp: SPI response status 0x{failed.Status:x2}; write count {written}, read count {failed.ReadData.Length}" +
                (failed.ReadData.Length > 0 ? failed.ReadData.Length < requested ? "; partial read data from failed operation" : "; read data from failed operation" : ""));
        }
        else if (result.Exchange is null)
        {
            error.WriteLine("ohbp: SPI exchange was not submitted");
        }
        if (result.InfoError is not null)
        {
            error.WriteLine($"ohbp: INFO check failed: {result.InfoError.Message}");
        }
        if (interrupted()) { error.WriteLine("ohbp: interrupted after tracking the in-progress exchange"); return 130; }
        return success ? 0 : 1;
    }

    private static bool Confirm(bool yes)
    {
        if (yes) return true;
        Console.Error.Write("WARNING: this SPI exchange asserts the selected chip select and sends the given bytes; " +
            "it may alter the selected device. Continue? [y/N] ");
        Console.Error.Flush();
        string? answer = Console.ReadLine()?.Trim();
        if (string.Equals(answer, "y", StringComparison.OrdinalIgnoreCase)
            || string.Equals(answer, "yes", StringComparison.OrdinalIgnoreCase)) return true;
        Console.Error.WriteLine("Aborted.");
        return false;
    }

    private static byte[] ParsePayload(string value)
    {
        if (value.Length == 0) throw new ArgumentException("SPI data must not be empty");
        var bytes = new List<byte>();
        var encoder = new UTF8Encoding(false, true);
        try
        {
            int start = 0;
            for (int i = 0; i < value.Length; i++)
            {
                if (value[i] != '\\' || i + 1 >= value.Length || value[i + 1] != 'x') continue;
                bytes.AddRange(encoder.GetBytes(value[start..i]));
                if (i + 3 >= value.Length || !byte.TryParse(value.AsSpan(i + 2, 2),
                    NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out byte octet))
                    throw new ArgumentException("Invalid SPI hexadecimal escape");
                bytes.Add(octet);
                i += 3;
                start = i + 1;
            }
            bytes.AddRange(encoder.GetBytes(value[start..]));
        }
        catch (EncoderFallbackException error) { throw new ArgumentException("SPI payload must be valid Unicode", error); }
        return bytes.ToArray();
    }

    private static string RequireNonEmpty(string value, string name) =>
        string.IsNullOrEmpty(value) ? throw new ArgumentException($"{name} path is empty") : value;

    private static uint ParseNumber(string value, string name)
    {
        bool hex = value.StartsWith("0x", StringComparison.OrdinalIgnoreCase);
        if (!uint.TryParse(hex ? value[2..] : value, hex ? NumberStyles.AllowHexSpecifier : NumberStyles.None,
            CultureInfo.InvariantCulture, out uint number))
            throw new ArgumentException($"Invalid {name}");
        return number;
    }

    private static int ParseBoundedNumber(string value, int maximum, string name)
    {
        uint number = ParseNumber(value, name);
        if (number > maximum) throw new ArgumentException($"{name} must be between 0 and {maximum}");
        return (int)number;
    }
}
