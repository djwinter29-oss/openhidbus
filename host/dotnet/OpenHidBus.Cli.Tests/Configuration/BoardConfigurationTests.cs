// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text;
using System.Diagnostics;
using OpenHidBus.Cli;

namespace OpenHidBus.Cli.Tests;

public class BoardConfigurationTests
{
    [Fact]
    public void ParsesExplicitBoardSettings()
    {
        var config = Parse("""{"version":1,"device":"/dev/hidraw5","i2c":{"0":{"rate_hz":100000}},"spi":{"1":{"polarity_mask":2,"external_selects":"none"}}}""");
        Assert.Equal("/dev/hidraw5", config.Device);
        Assert.Equal(100_000u, config.I2cRates[0]);
        Assert.Equal(new SpiBoardSettings(2, true), config.Spi[1]);
    }

    [Theory]
    [InlineData("""{"version":1,"version":1}""")]
    [InlineData("""{"version":1,"i2c":{"0":{"rate_hz":100000}}}""")]
    [InlineData("""{"version":1,"device":"x","i2c":{"00":{"rate_hz":100000}}}""")]
    [InlineData("""{"version":1,"device":"x","i2c":{"0":{"rate_hz":true}}}""")]
    [InlineData("""{"version":1,"device":"x","spi":{"0":{"external_selects":"unknown"}}}""")]
    [InlineData("""{"version":1,"device":"x","spi":{"0":{"polarity_mask":256}}}""")]
    [InlineData("""{"version":1,"device":"x","spi":{"0":{}}}""")]
    [InlineData("""{"version":1,"device":"x","i2c":{"0":{"rate_hz":1,"rate_hz":1}}}""")]
    [InlineData("""{"version":1,"device":"x","i2c":{"0":{"rate_hz":1.0}}}""")]
    [InlineData("""{"version":1,"unexpected":1}""")]
    public void RejectsInvalidConfiguration(string json) =>
        Assert.Throws<ArgumentException>(() => Parse(json));

    [Fact]
    public void RejectsOversizedAndInvalidUtf8Files()
    {
        Assert.Throws<ArgumentException>(() => BoardConfiguration.Parse(new byte[64 * 1024 + 1]));
        Assert.Throws<ArgumentException>(() => BoardConfiguration.Parse([0xff]));
    }

    [Fact]
    public void SavedRateRequiresConfirmationUnlessOverridden()
    {
        var config = Parse("""{"version":1,"device":"x","i2c":{"0":{"rate_hz":100000}}}""");
        Assert.Throws<ArgumentException>(() => config.I2cRate(0, null, false));
        Assert.Equal(200_000u, config.I2cRate(0, 200_000, false));
        Assert.Equal(100_000u, config.I2cRate(0, null, true));
    }

    [Fact]
    public void ValidatesEverySavedChannelBeforeBusWork()
    {
        var config = Parse("""{"version":1,"device":"x","i2c":{"0":{"rate_hz":100000}},"spi":{"1":{"polarity_mask":4}}}""");
        Assert.Throws<ArgumentException>(() => config.ValidateAdapter("other", null, 1, 2, _ => 3, []));
        Assert.Throws<ArgumentException>(() => config.ValidateAdapter("x", null, 0, 2, _ => 3, []));
        Assert.Throws<ArgumentException>(() => config.ValidateAdapter("x", null, 1, 1, _ => 3, []));
        Assert.Throws<ArgumentException>(() => config.ValidateAdapter("x", null, 1, 2, _ => 2, []));
        Assert.Throws<ArgumentException>(() => config.ValidateAdapter("x", null, 1, 2, _ => 3, [2]));
        config.ValidateAdapter("x", null, 1, 2, _ => 3, [1]);
    }

    [Fact]
    public void ScanRejectsUnconfirmedSavedRateBeforeOpeningADevice()
    {
        string path = Path.GetTempFileName();
        try
        {
            File.WriteAllText(path, """{"version":1,"device":"x","i2c":{"0":{"rate_hz":100000}}}""");
            var start = new ProcessStartInfo("dotnet")
            {
                RedirectStandardOutput = true, RedirectStandardError = true, UseShellExecute = false
            };
            foreach (string arg in new[] { Path.Combine(AppContext.BaseDirectory, "OpenHidBus.Cli.dll"),
                "i2cdetect", "--config", path, "-y", "0" }) start.ArgumentList.Add(arg);
            using var process = Process.Start(start)!;
            string error = process.StandardError.ReadToEnd();
            process.WaitForExit();
            Assert.Equal(2, process.ExitCode);
            Assert.Contains("--confirm-board", error);
        }
        finally { File.Delete(path); }
    }

    private static BoardConfiguration Parse(string json) =>
        BoardConfiguration.Parse(Encoding.UTF8.GetBytes(json));
}
