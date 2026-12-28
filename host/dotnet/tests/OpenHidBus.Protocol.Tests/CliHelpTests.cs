// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Diagnostics;

namespace OpenHidBus.Protocol.Tests;

public class CliHelpTests
{
    [Theory]
    [InlineData("-h")]
    [InlineData("--help")]
    [InlineData("device -h")]
    [InlineData("device list --help")]
    [InlineData("device info -h")]
    public void HelpSucceedsWithoutOpeningDevices(string arguments)
    {
        var start = new ProcessStartInfo("dotnet")
        {
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false
        };
        start.ArgumentList.Add(Path.Combine(AppContext.BaseDirectory, "OpenHidBus.Cli.dll"));
        foreach (string argument in arguments.Split(' ')) start.ArgumentList.Add(argument);
        using var process = Process.Start(start)!;
        string output = process.StandardOutput.ReadToEnd();
        string error = process.StandardError.ReadToEnd();
        process.WaitForExit();
        Assert.Equal(0, process.ExitCode);
        Assert.Contains("Usage: ohbp", output);
        Assert.Empty(error);
    }

    [Fact]
    public void InvalidCommandReturnsParserError()
    {
        var start = new ProcessStartInfo("dotnet")
        {
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false
        };
        start.ArgumentList.Add(Path.Combine(AppContext.BaseDirectory, "OpenHidBus.Cli.dll"));
        start.ArgumentList.Add("unsupported");
        using var process = Process.Start(start)!;
        string error = process.StandardError.ReadToEnd();
        process.WaitForExit();
        Assert.Equal(2, process.ExitCode);
        Assert.Contains("Usage: ohbp", error);
    }
}
