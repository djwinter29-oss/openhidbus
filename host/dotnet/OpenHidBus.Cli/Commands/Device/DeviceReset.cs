// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

namespace OpenHidBus.Cli;

internal static class DeviceReset
{
    internal static int Run(string[] args)
    {
        if (args is ["-h" or "--help"])
        {
            Console.WriteLine("Usage: ohbp device reset");
            Console.WriteLine("Unavailable: reset quarantine cannot yet be retained across CLI invocations.");
            return 0;
        }

        Console.Error.WriteLine("ohbp: device reset is unavailable: reset quarantine cannot yet be retained across CLI invocations");
        return 1;
    }
}
