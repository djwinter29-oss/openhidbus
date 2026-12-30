// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Reflection;
using System.Text;
using System.Text.Json;
using HidSharp;
using OpenHidBus.HidSharp;

namespace OpenHidBus.Cli;

internal static class Program
{
    private static int Main(string[] args)
    {
        const string usage = "Usage: ohbp --version | ohbp device list [--device PATH] | ohbp device info [--device PATH] | ohbp device reset [OPTIONS] | ohbp i2cget [OPTIONS] I2CBUS CHIP [DATA [MODE [LENGTH]]] | ohbp i2cset [OPTIONS] I2CBUS CHIP DATA [VALUE ...] [MODE] | ohbp i2ctransfer [OPTIONS] I2CBUS DESC [DATA ...] [DESC] | ohbp i2cdetect [OPTIONS] I2CBUS | ohbp spidev_test [OPTIONS]";
        if (args is ["--version"])
        {
            string version = typeof(Program).Assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()
                ?.InformationalVersion ?? throw new InvalidOperationException("CLI version is unavailable");
            Console.WriteLine($"ohbp {version}");
            return 0;
        }
        if (args is ["i2cget" or "i2cset" or "i2ctransfer", ..])
            return I2cCommands.Run(args);
        if (args is ["i2cdetect", ..])
            return I2cDetect.Run(args[1..]);
        if (args is ["spidev_test", ..])
            return SpiDevTest.Run(args[1..]);
        if (args is ["device", "reset", ..])
            return DeviceReset.Run(args[2..]);
        if (args is ["-h" or "--help"] or ["device", "-h" or "--help"]
            or ["device", "list" or "info", "-h" or "--help"])
        {
            Console.WriteLine(usage);
            return 0;
        }
        if (args is not (["device", "list"] or ["device", "info"]
            or ["device", "list" or "info", "--device", _]))
        {
            Console.Error.WriteLine(usage);
            return 2;
        }
        return RunDevice(args, HidDiscovery.Candidates, Console.Error);
    }

    internal static int RunDevice(string[] args, Func<string?, IReadOnlyList<HidDevice>> discover, TextWriter errorOutput)
    {
        try
        {
            string? path = args.Length == 4 ? args[3] : null;
            if (path is not null) ValidatePath(path);
            var candidates = discover(path);
            foreach (var candidate in candidates)
                ValidatePath(candidate.DevicePath);
            if (args[1] == "list")
            {
                if (path is not null && candidates.Count == 0)
                    throw new InvalidOperationException("Selected OHBP HID interface was not found");
                foreach (var candidate in candidates)
                    Console.WriteLine(JsonSerializer.Serialize(candidate.DevicePath));
                return 0;
            }
            HidDevice[] selected = candidates.ToArray();
            if (path is not null && selected.Length == 0)
                throw new InvalidOperationException("Selected OHBP HID interface was not found");
            if (selected.Length != 1)
                throw new InvalidOperationException(
                    "Select exactly one OHBP interface; use --device PATH when multiple candidates exist");
            using var session = HidDiscovery.Open(selected[0]);
            var information = session.ReadInformation();
            DeviceInformation.Write(Console.Out, selected[0].DevicePath, information);
            return 0;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException
            or InvalidOperationException or ArgumentException or NotSupportedException
            or AggregateException or OpenHidBus.Protocol.OhbpFormatException or TimeoutException)
        {
            errorOutput.WriteLine($"ohbp: {error.Message}");
            return 1;
        }
    }

    internal static void ValidatePath(string path)
    {
        if (string.IsNullOrEmpty(path))
            throw new InvalidOperationException("A candidate has no usable HID path");
        try { _ = new UTF8Encoding(false, true).GetByteCount(path); }
        catch (EncoderFallbackException error)
        {
            throw new InvalidOperationException("A candidate HID path cannot be represented", error);
        }
    }

    internal static bool HelpRequested(string[] args, params string[] valueOptions)
    {
        for (int index = 0; index < args.Length; index++)
        {
            string arg = args[index];
            if (arg == "--") return false;
            if (arg is "-h" or "--help") return true;
            if (valueOptions.Contains(arg, StringComparer.Ordinal) && index + 1 < args.Length)
                index++;
        }
        return false;
    }
}
