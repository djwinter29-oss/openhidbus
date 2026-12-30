// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text;
using System.Text.Json;
using HidSharp;
using OpenHidBus.HidSharp;

namespace OpenHidBus.Cli;

internal static class Program
{
    private static int Main(string[] args)
    {
        const string usage = "Usage: ohbp device list | ohbp device info [--device PATH]";
        if (args is ["-h" or "--help"] or ["device", "-h" or "--help"]
            or ["device", "list" or "info", "-h" or "--help"])
        {
            Console.WriteLine(usage);
            return 0;
        }
        if (args is not (["device", "list"] or ["device", "info"] or ["device", "info", "--device", _]))
        {
            Console.Error.WriteLine(usage);
            return 2;
        }
        try
        {
            var candidates = HidDiscovery.Candidates();
            foreach (var candidate in candidates)
                ValidatePath(candidate.DevicePath);
            if (args[1] == "list")
            {
                foreach (var candidate in candidates)
                    Console.WriteLine(JsonSerializer.Serialize(candidate.DevicePath));
                return 0;
            }
            string? path = args.Length == 4 ? args[3] : null;
            HidDevice[] selected = candidates.Where(device => path is null || device.DevicePath == path).ToArray();
            if (selected.Length != 1)
                throw new InvalidOperationException(
                    "Select exactly one OHBP interface; use --device PATH when multiple candidates exist");
            using var session = HidDiscovery.Open(selected[0]);
            var information = session.ReadInformation();
            Console.WriteLine(JsonSerializer.Serialize(new
            {
                path = selected[0].DevicePath,
                protocol = 1,
                identity = information.Identity,
                i2c = information.I2cChannels,
                spi = information.SpiChannels,
                unavailableI2c = information.UnavailableI2c,
                unavailableSpi = information.UnavailableSpi,
                resetStatus = information.ResetStatus.ToString(),
            }));
            return 0;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException
            or InvalidOperationException or ArgumentException or NotSupportedException
            or AggregateException or OpenHidBus.Protocol.OhbpFormatException)
        {
            Console.Error.WriteLine($"ohbp: {error.Message}");
            return 1;
        }
    }

    private static void ValidatePath(string path)
    {
        if (string.IsNullOrEmpty(path))
            throw new InvalidOperationException("A candidate has no usable HID path");
        try { _ = new UTF8Encoding(false, true).GetByteCount(path); }
        catch (EncoderFallbackException error)
        {
            throw new InvalidOperationException("A candidate HID path cannot be represented", error);
        }
    }
}
