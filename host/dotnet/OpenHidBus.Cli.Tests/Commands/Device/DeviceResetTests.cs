// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Diagnostics;

namespace OpenHidBus.Cli.Tests;

public class DeviceResetTests
{
    [Fact]
    public void ResetRefusesBeforeOpeningAnAdapterWhenQuarantineCannotBeRetained()
    {
        var start = new ProcessStartInfo("dotnet")
        {
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false
        };
        start.ArgumentList.Add(Path.Combine(AppContext.BaseDirectory, "OpenHidBus.Cli.dll"));
        start.ArgumentList.Add("device");
        start.ArgumentList.Add("reset");
        start.ArgumentList.Add("-y");
        using var process = Process.Start(start)!;
        string output = process.StandardOutput.ReadToEnd();
        string error = process.StandardError.ReadToEnd();
        process.WaitForExit();
        Assert.Equal(1, process.ExitCode);
        Assert.Empty(output);
        Assert.Contains("reset quarantine cannot yet be retained", error);
    }
}
