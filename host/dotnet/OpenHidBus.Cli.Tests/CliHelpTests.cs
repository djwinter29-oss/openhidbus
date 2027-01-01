// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Diagnostics;
using System.Reflection;
using OpenHidBus.Cli;
using OpenHidBus.Host;

namespace OpenHidBus.Cli.Tests;

public class CliHelpTests
{
    [Theory]
    [InlineData("list")]
    [InlineData("info")]
    public void DeviceDiscoveryTimeoutReportsFailure(string command)
    {
        using var errors = new StringWriter();
        int exit = Program.RunDevice(["device", command],
            _ => throw new ManagementCallTimeoutException("discovery deadline expired"),
            _ => throw new ManagementCallTimeoutException("discovery deadline expired"), errors);
        Assert.Equal(1, exit);
        Assert.Contains("discovery deadline expired", errors.ToString());
    }

    [Fact]
    public void VersionSucceedsWithoutOpeningDevices()
    {
        var start = new ProcessStartInfo("dotnet")
        {
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false
        };
        start.ArgumentList.Add(Path.Combine(AppContext.BaseDirectory, "OpenHidBus.Cli.dll"));
        start.ArgumentList.Add("--version");
        using var process = Process.Start(start)!;
        string output = process.StandardOutput.ReadToEnd();
        string error = process.StandardError.ReadToEnd();
        process.WaitForExit();
        Assert.Equal(0, process.ExitCode);
        string version = typeof(Program).Assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()!
            .InformationalVersion;
        Assert.Equal($"ohbp {version}{Environment.NewLine}", output);
        Assert.Empty(error);
    }

    [Theory]
    [InlineData("-h")]
    [InlineData("--help")]
    [InlineData("device -h")]
    [InlineData("device list --help")]
    [InlineData("device info -h")]
    [InlineData("device reset --help")]
    [InlineData("i2cdetect --help")]
    [InlineData("i2cdetect --start-address 0x50 -h")]
    [InlineData("i2cget --i2c-rate-hz 100000 -h")]
    [InlineData("spidev_test --help")]
    [InlineData("spidev_test --channel 0 -h")]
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
        if (arguments == "spidev_test --help")
            Assert.Contains("--no-external-selects", output);
        if (arguments == "device reset --help")
            Assert.Contains("no earlier reset can still arrive", output);
        Assert.Empty(error);
    }

    [Theory]
    [InlineData("i2cget --config -h")]
    [InlineData("i2cdetect --config -h")]
    [InlineData("spidev_test -p -h")]
    [InlineData("i2cget -- 0 0x50 -h")]
    public void HelpLikeOptionValuesAndOperandsAreNotTreatedAsHelp(string arguments)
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
        _ = process.StandardError.ReadToEnd();
        process.WaitForExit();
        Assert.NotEqual(0, process.ExitCode);
        Assert.DoesNotContain("Usage: ohbp", output);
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

    [Theory]
    [InlineData("list")]
    [InlineData("info")]
    public void MissingSelectedDeviceFailsWithoutInspectingOtherDevices(string command)
    {
        var start = new ProcessStartInfo("dotnet")
        {
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false
        };
        start.ArgumentList.Add(Path.Combine(AppContext.BaseDirectory, "OpenHidBus.Cli.dll"));
        start.ArgumentList.Add("device");
        start.ArgumentList.Add(command);
        start.ArgumentList.Add("--device");
        start.ArgumentList.Add("openhidbus-nonexistent-selected-path");
        using var process = Process.Start(start)!;
        string error = process.StandardError.ReadToEnd();
        process.WaitForExit();
        Assert.Equal(1, process.ExitCode);
        Assert.Contains("Selected OHBP HID interface was not found", error);
    }
}
