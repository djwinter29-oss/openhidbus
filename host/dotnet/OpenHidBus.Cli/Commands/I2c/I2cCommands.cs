// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Globalization;
using System.Text.RegularExpressions;
using HidSharp;
using OpenHidBus.HidSharp;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Cli;

internal enum I2cReadFormat { Bytes, Word }

internal sealed record I2cCommandRequest(
    string Command,
    int Channel,
    int Address,
    byte[] Write,
    int ReadLength,
    I2cReadFormat ReadFormat,
    string? Device,
    uint? Rate,
    bool Yes,
    string? Config = null,
    bool ConfirmBoard = false,
    IReadOnlyList<int>? NoExternalSelects = null);

internal static partial class I2cCommands
{
    private const string Usage =
        "Usage: ohbp i2cget [--device PATH] [--config FILE] [--confirm-board] [--no-external-selects CHANNEL]... [--i2c-rate-hz HZ] [-y] I2CBUS CHIP [DATA [MODE [LENGTH]]]\n" +
        "       ohbp i2cset [--device PATH] [--config FILE] [--confirm-board] [--no-external-selects CHANNEL]... [--i2c-rate-hz HZ] [-y] I2CBUS CHIP DATA [VALUE ...] [MODE]\n" +
        "       ohbp i2ctransfer [--device PATH] [--config FILE] [--confirm-board] [--no-external-selects CHANNEL]... [--i2c-rate-hz HZ] [-y] I2CBUS DESC [DATA ...] [DESC]";

    internal static int Run(string[] args)
    {
        if (args.Length > 0 && Program.HelpRequested(args[1..], "--device", "--config",
            "--i2c-rate-hz", "--no-external-selects"))
        {
            Console.WriteLine(Usage);
            return 0;
        }

        I2cCommandRequest request;
        try
        {
            if (args.Length == 0) throw new ArgumentException("Expected an I2C command");
            request = Parse(args[0], args[1..]);
        }
        catch (ArgumentException error)
        {
            Console.Error.WriteLine($"ohbp: {error.Message}");
            Console.Error.WriteLine(Usage);
            return 2;
        }
        BoardConfiguration? config;
        try
        {
            config = request.Config is null ? null : BoardConfiguration.Load(request.Config);
            request = ApplyConfiguration(request, config);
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

        int interrupted = 0;
        ConsoleCancelEventHandler handler = (_, eventArgs) =>
        {
            eventArgs.Cancel = true;
            Interlocked.Exchange(ref interrupted, 1);
        };
        Console.CancelKeyPress += handler;
        try
        {
            if (!request.Yes)
            {
                Console.Error.Write(
                    "WARNING: this command sends one I2C transaction that may affect a peripheral. " +
                    "Verify that the selected bus rate and operation are safe. Continue? [y/N] ");
                Console.Error.Flush();
                string? answer = Console.ReadLine();
                if (Volatile.Read(ref interrupted) != 0) return 130;
                if (!string.Equals(answer?.Trim(), "y", StringComparison.OrdinalIgnoreCase)
                    && !string.Equals(answer?.Trim(), "yes", StringComparison.OrdinalIgnoreCase))
                {
                    Console.Error.WriteLine("Aborted.");
                    return 1;
                }
            }
            if (Volatile.Read(ref interrupted) != 0) return 130;
            if (request.Device is not null) Program.ValidatePath(request.Device);
            var candidates = HidDiscovery.Candidates(request.Device);
            if (candidates.Count != 1)
                throw new InvalidOperationException(request.Device is not null && candidates.Count == 0
                    ? "Selected OHBP HID interface was not found"
                    : "Select exactly one OHBP interface; use --device PATH when multiple candidates exist");
            HidDevice device = candidates[0];
            Program.ValidatePath(device.DevicePath);
            using var session = HidSession.Open(device);
            int[] declarations = request.NoExternalSelects?.ToArray() ?? [];
            if (declarations.Any(channel => channel >= session.Identity.SpiCount))
                throw new ArgumentException("External-select declaration references an unadvertised SPI channel");
            string? systemPath = OperatingSystem.IsLinux() && config?.Device?.StartsWith("/dev/", StringComparison.Ordinal) == true
                ? device.GetFileSystemName() : null;
            config?.ValidateAdapter(device.DevicePath, systemPath, session.Identity.I2cCount,
                session.Identity.SpiCount, channel => session.ReadSpiInfo(channel).CsCount, declarations);
            session.EnableUnverifiedBusIo();
            using var channel = session.I2c(request.Channel);
            return ExecuteAsync(request, channel, Console.Out, Console.Error,
                () => Volatile.Read(ref interrupted) != 0).GetAwaiter().GetResult();
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException
            or InvalidOperationException or ArgumentException or NotSupportedException
            or AggregateException or OhbpFormatException or TimeoutException or OperationCanceledException)
        {
            Console.Error.WriteLine($"ohbp: {error.Message}");
            return Volatile.Read(ref interrupted) != 0 ? 130 : 1;
        }
        finally { Console.CancelKeyPress -= handler; }
    }

    internal static I2cCommandRequest ApplyConfiguration(
        I2cCommandRequest request, BoardConfiguration? config)
    {
        if (config?.Device is not null && request.Device is not null && config.Device != request.Device)
            throw new ArgumentException("Command and configuration device paths conflict");
        if (config?.Device is not null) Program.ValidatePath(config.Device);
        return config is null ? request : request with
        {
            Rate = config.I2cRate(request.Channel, request.Rate, request.ConfirmBoard)
        };
    }

    internal static I2cCommandRequest Parse(string command, string[] args)
    {
        string? device = null;
        string? config = null;
        uint? rate = null;
        bool yes = false, confirmBoard = false;
        List<int>? noExternalSelects = null;
        var seen = new HashSet<string>(StringComparer.Ordinal);
        var operands = new List<string>();
        bool optionsEnded = false;
        for (int i = 0; i < args.Length; i++)
        {
            string arg = args[i];
            if (!optionsEnded && arg == "--")
            {
                optionsEnded = true;
                continue;
            }
            if (!optionsEnded && arg == "--confirm-board")
            {
                if (!seen.Add(arg)) throw new ArgumentException("Duplicate --confirm-board option");
                confirmBoard = true;
                continue;
            }
            if (!optionsEnded && arg.StartsWith("-", StringComparison.Ordinal))
            {
                if (arg != "--no-external-selects" && !seen.Add(arg))
                    throw new ArgumentException($"Duplicate option {arg}");
                switch (arg)
                {
                    case "-y":
                        yes = true;
                        break;
                    case "--device":
                    case "--i2c-rate-hz":
                    case "--config":
                    case "--no-external-selects":
                        if (++i == args.Length) throw new ArgumentException($"Missing value for {arg}");
                        string value = args[i];
                        if (arg == "--device")
                        {
                            if (string.IsNullOrEmpty(value) || value.Contains('\0'))
                                throw new ArgumentException("Expected a nonempty HID path");
                            device = value;
                        }
                        else if (arg == "--config")
                        {
                            if (string.IsNullOrEmpty(value))
                                throw new ArgumentException("Configuration path is empty");
                            config = value;
                        }
                        else if (arg == "--i2c-rate-hz")
                        {
                            int parsed = ParseNumber(value, "I2C rate");
                            if (parsed is < 1 or > 1_000_000)
                                throw new ArgumentException("I2C rate must be between 1 Hz and 1 MHz");
                            rate = (uint)parsed;
                        }
                        else if (arg == "--no-external-selects")
                        {
                            int channel = ParseNumber(value, "SPI channel");
                            if (channel is < 0 or > 15)
                                throw new ArgumentException("SPI channel must be between 0 and 15");
                            (noExternalSelects ??= []).Add(channel);
                        }
                        break;
                    default:
                        throw new ArgumentException($"Unknown option {arg}");
                }
            }
            else
            {
                optionsEnded = true;
                operands.Add(arg);
            }
        }

        if (command is not ("i2cget" or "i2cset" or "i2ctransfer"))
            throw new ArgumentException($"Unknown I2C command {command}");
        return command switch
        {
            "i2cget" => ParseGet(operands.ToArray(), device, rate, yes, config, confirmBoard, noExternalSelects),
            "i2cset" => ParseSet(operands.ToArray(), device, rate, yes, config, confirmBoard, noExternalSelects),
            _ => ParseTransfer(operands.ToArray(), device, rate, yes, config, confirmBoard, noExternalSelects),
        };
    }

    private static I2cCommandRequest ParseGet(string[] values, string? device, uint? rate, bool yes,
        string? config, bool confirmBoard, IReadOnlyList<int>? noExternalSelects)
    {
        if (values.Length is < 2 or > 5)
            throw new ArgumentException("i2cget requires I2CBUS CHIP [DATA [MODE [LENGTH]]]");
        int channel = ParseChannel(values[0]);
        int address = ParseAddress(values[1]);
        if (values.Length == 2)
            return new I2cCommandRequest("i2cget", channel, address, [], 1, I2cReadFormat.Bytes, device, rate, yes,
                config, confirmBoard, noExternalSelects);

        byte register = ParseByte(values[2], "register");
        string mode = values.Length >= 4 ? values[3] : "b";
        if (mode is not ("b" or "w" or "i"))
            throw new ArgumentException("Unsupported i2cget mode; use b, w or i");
        if (mode != "i" && values.Length == 5)
            throw new ArgumentException("LENGTH is only supported for i2cget mode i");
        int length = mode == "i"
            ? values.Length == 5 ? RequireRange(ParseNumber(values[4], "length"), 1, 32, "length") : 32
            : mode == "w" ? 2 : 1;
        return new I2cCommandRequest("i2cget", channel, address, [register], length,
            mode == "w" ? I2cReadFormat.Word : I2cReadFormat.Bytes, device, rate, yes,
            config, confirmBoard, noExternalSelects);
    }

    private static I2cCommandRequest ParseSet(string[] values, string? device, uint? rate, bool yes,
        string? config, bool confirmBoard, IReadOnlyList<int>? noExternalSelects)
    {
        if (values.Length < 3)
            throw new ArgumentException("i2cset requires I2CBUS CHIP DATA [VALUE ...] [MODE]");
        int channel = ParseChannel(values[0]);
        int address = ParseAddress(values[1]);
        byte register = ParseByte(values[2], "register");
        var tokens = values.Skip(3).ToList();
        string? explicitMode = tokens.Count > 0 && tokens[^1] is "b" or "w" or "i" or "c"
            ? tokens[^1] : null;
        if (explicitMode is not null) tokens.RemoveAt(tokens.Count - 1);
        string mode = explicitMode ?? (tokens.Count == 0 ? "c" : "b");
        if (mode == "c" && tokens.Count != 0)
            throw new ArgumentException("i2cset mode c does not accept a VALUE");
        if (mode is "b" or "w" && tokens.Count != 1)
            throw new ArgumentException($"i2cset mode {mode} requires one value");
        if (mode == "i" && tokens.Count is < 1 or > 32)
            throw new ArgumentException("i2cset mode i requires 1 to 32 values");

        var write = new List<byte> { register };
        foreach (string token in tokens)
        {
            int max = mode == "w" ? 0xffff : 0xff;
            int value = ParseNumber(token, "value");
            if (value < 0 || value > max)
                throw new ArgumentException($"value must be between 0 and {max}");
            if (mode == "w")
            {
                write.Add((byte)value);
                write.Add((byte)(value >> 8));
            }
            else write.Add((byte)value);
        }
        return new I2cCommandRequest("i2cset", channel, address, write.ToArray(), 0,
            I2cReadFormat.Bytes, device, rate, yes, config, confirmBoard, noExternalSelects);
    }

    private static I2cCommandRequest ParseTransfer(string[] values, string? device, uint? rate, bool yes,
        string? config, bool confirmBoard, IReadOnlyList<int>? noExternalSelects)
    {
        if (values.Length < 2)
            throw new ArgumentException("i2ctransfer requires I2CBUS and one or more descriptors");
        int channel = ParseChannel(values[0]);
        var messages = new List<(char Direction, int Length, int Address, byte[] Write)>();
        int? currentAddress = null;
        int? firstAddress = null;
        for (int index = 1; index < values.Length;)
        {
            Match match = Descriptor().Match(values[index]);
            if (!match.Success)
                throw new ArgumentException("Expected descriptor rLENGTH[@CHIP] or wLENGTH[@CHIP]");
            char direction = match.Groups[1].Value[0];
            int length = RequireRange(ParseNumber(match.Groups[2].Value, "message length"), 1, int.MaxValue, "message length");
            if (match.Groups[3].Success)
                currentAddress = ParseAddress(match.Groups[3].Value);
            if (currentAddress is null)
                throw new ArgumentException("The first i2ctransfer descriptor requires @CHIP");
            firstAddress ??= currentAddress;
            if (currentAddress != firstAddress)
                throw new ArgumentException("i2ctransfer messages to different addresses are not supported");
            index++;
            byte[] write = [];
            if (direction == 'w')
            {
                if (values.Length - index < length)
                    throw new ArgumentException("Not enough write data for descriptor");
                write = values.Skip(index).Take(length).Select(value => ParseByte(value, "write byte")).ToArray();
                index += length;
            }
            messages.Add((direction, length, currentAddress.Value, write));
            if (messages.Count > 2)
                throw new ArgumentException("Only one message or one write-read pair is supported");
        }
        if (messages.Count == 2 && (messages[0].Direction != 'w' || messages[1].Direction != 'r'))
            throw new ArgumentException("Only a write followed by a read is supported");
        var first = messages[0];
        byte[] writeData = first.Direction == 'w' ? first.Write : [];
        int readLength = first.Direction == 'r' ? first.Length
            : messages.Count == 2 ? messages[1].Length : 0;
        return new I2cCommandRequest("i2ctransfer", channel, first.Address, writeData,
            readLength, I2cReadFormat.Bytes, device, rate, yes, config, confirmBoard, noExternalSelects);
    }

    internal static async Task<int> ExecuteAsync(I2cCommandRequest request, I2cChannel channel,
        TextWriter output, TextWriter error, Func<bool>? interrupted = null)
    {
        interrupted ??= static () => false;
        if (interrupted())
        {
            error.WriteLine("ohbp: interrupted before the I2C operation was submitted");
            return 130;
        }

        try
        {
            I2cInfo info = channel.ReadInfo();
            if (request.Write.Length > info.MaxWrite)
                throw new ArgumentException($"I2C write length {request.Write.Length} exceeds channel maximum {info.MaxWrite}");
            if (request.ReadLength > info.MaxRead)
                throw new ArgumentException($"I2C read length {request.ReadLength} exceeds channel maximum {info.MaxRead}");
        }
        catch (Exception exception) when (exception is IOException or TimeoutException
            or InvalidOperationException or ArgumentException or NotSupportedException
            or AggregateException or OhbpFormatException or OperationCanceledException)
        {
            error.WriteLine($"ohbp: unable to validate I2C channel before transfer; " +
                $"the operation was not submitted: {exception.Message}");
            return interrupted() ? 130 : 1;
        }

        return await ExecuteWithOperationAsync(request,
            () => channel.TransferAsync(request.Address, request.Write, request.ReadLength, request.Rate),
            output, error, interrupted).ConfigureAwait(false);
    }

    internal static async Task<int> ExecuteWithOperationAsync(I2cCommandRequest request,
        Func<Task<I2cOperationResult>> operation, TextWriter output, TextWriter error,
        Func<bool>? interrupted = null)
    {
        interrupted ??= static () => false;
        if (interrupted())
        {
            error.WriteLine("ohbp: interrupted before the I2C operation was submitted");
            return 130;
        }

        I2cOperationResult result;
        try { result = await operation().ConfigureAwait(false); }
        catch (Exception exception) when (exception is IOException or TimeoutException
            or InvalidOperationException or ArgumentException or NotSupportedException
            or AggregateException or OhbpFormatException or OperationCanceledException)
        {
            if (exception is ChannelPreparationException { Clock: { } clock })
                error.WriteLine($"ohbp: earlier clock response status 0x{clock.Status:x2}" +
                    (clock.ClockHz is { } rate ? $", rate {rate} Hz" : ""));
            if (exception is ChannelPreparationException { InnerException: { } cause })
                error.WriteLine($"ohbp: subsequent operation failure: {cause.Message}");
            bool unknown = exception is IOException or TimeoutException or OperationCanceledException;
            error.WriteLine(unknown
                ? $"ohbp: completion may be unknown; reliable read count 0, write count " +
                    $"{(request.Write.Length == 0 ? "0" : "unknown")}: {exception.Message}"
                : $"ohbp: {exception.Message}");
            return interrupted() ? 130 : 1;
        }

        if (result.Transfer is { } transfer)
        {
            bool succeeded = transfer.Status == 0 && result.InfoError is null;
            if (request.ReadLength > 0 && transfer.ReadData.Length > 0)
            {
                string text = succeeded && request.ReadFormat == I2cReadFormat.Word
                    ? $"0x{transfer.ReadData[0] | (transfer.ReadData[1] << 8):x4}"
                    : string.Join(" ", transfer.ReadData.Select(value => $"0x{value:x2}"));
                try
                {
                    output.WriteLine(text);
                    output.Flush();
                }
                catch (IOException exception)
                {
                    string writeCount = transfer.WriteCount == ushort.MaxValue
                        ? "unknown" : transfer.WriteCount.ToString(CultureInfo.InvariantCulture);
                    error.WriteLine($"ohbp: cannot write read result to stdout: {exception.Message}; " +
                        $"peer status 0x{transfer.Status:x2}, write count {writeCount}, read count {transfer.ReadData.Length}; " +
                        "the I2C operation has already completed and will not be retried");
                    if (result.ClockPreparation is { } preparation)
                        error.WriteLine($"ohbp: earlier clock response status 0x{preparation.Status:x2}" +
                            (preparation.ClockHz is { } rate ? $", rate {rate} Hz" : ""));
                    if (result.InfoError is not null)
                        error.WriteLine($"ohbp: INFO verification failed: {result.InfoError.Message}");
                    return interrupted() ? 130 : 1;
                }
            }
            if (!succeeded)
            {
                if (result.ClockPreparation is { } preparation)
                    error.WriteLine($"ohbp: earlier clock response status 0x{preparation.Status:x2}" +
                        (preparation.ClockHz is { } acceptedRate ? $", rate {acceptedRate} Hz" : ""));
                string status = $"{transfer.Status:x2}";
                string name = Enum.IsDefined(typeof(OhbpStatus), transfer.Status)
                    ? $" ({(OhbpStatus)transfer.Status})" : "";
                string writeCount = transfer.WriteCount == ushort.MaxValue
                    ? "unknown" : transfer.WriteCount.ToString(CultureInfo.InvariantCulture);
                string dataState = transfer.ReadData.Length == 0 ? ""
                    : transfer.ReadData.Length < request.ReadLength ? "partial read data from failed operation; "
                    : "read data from failed operation; ";
                error.WriteLine(
                    $"ohbp: {dataState}peer status 0x{status}{name}, write count {writeCount}, " +
                    $"read count {transfer.ReadData.Length}");
                if (result.InfoError is not null)
                    error.WriteLine($"ohbp: INFO verification failed: {result.InfoError.Message}");
            }
        }
        else if (result.ClockPreparation is { } clock)
        {
            string name = Enum.IsDefined(typeof(OhbpStatus), clock.Status)
                ? $" ({(OhbpStatus)clock.Status})" : "";
            string reason = clock.Status == 0
                ? "clock preparation succeeded but its INFO verification failed"
                : $"clock preparation failed with status 0x{clock.Status:x2}{name}";
            error.WriteLine($"ohbp: {reason}; the I2C operation was not submitted");
            if (result.InfoError is not null)
                error.WriteLine($"ohbp: INFO verification failed: {result.InfoError.Message}");
        }
        else if (result.InfoError is not null)
        {
            error.WriteLine($"ohbp: INFO verification failed; the I2C operation was not submitted: {result.InfoError.Message}");
        }
        else
        {
            error.WriteLine("ohbp: no I2C transfer result was returned; completion may be unknown");
        }

        if (interrupted())
        {
            error.WriteLine("ohbp: interrupted; no retry was attempted");
            return 130;
        }
        return result.Transfer is { Status: 0 } && result.InfoError is null ? 0 : 1;
    }

    private static int ParseChannel(string value)
    {
        int channel = ParseNumber(value, "I2C channel");
        return RequireRange(channel, 0, 15, "I2C channel");
    }

    private static int ParseAddress(string value)
    {
        int address = ParseNumber(value, "address");
        return RequireRange(address, 0x08, 0x77, "address");
    }

    private static byte ParseByte(string value, string name)
    {
        int number = ParseNumber(value, name);
        return (byte)RequireRange(number, 0, 0xff, name);
    }

    private static int RequireRange(int value, int minimum, int maximum, string name)
    {
        if (value < minimum || value > maximum)
            throw new ArgumentException($"{name} must be between {minimum} and {maximum}");
        return value;
    }

    private static int ParseNumber(string value, string name)
    {
        bool hex = value.StartsWith("0x", StringComparison.OrdinalIgnoreCase);
        string digits = hex ? value[2..] : value;
        if (digits.Length == 0 ||
            !int.TryParse(digits, hex ? NumberStyles.AllowHexSpecifier : NumberStyles.None,
                CultureInfo.InvariantCulture, out int result))
            throw new ArgumentException($"Invalid {name}");
        return result;
    }

    [GeneratedRegex(@"^([rw])([0-9]+)(?:@(.+))?$", RegexOptions.CultureInvariant)]
    private static partial Regex Descriptor();
}
