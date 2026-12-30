// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text.Json;
using OpenHidBus.Cli;
using OpenHidBus.Host;
using OpenHidBus.Protocol;

namespace OpenHidBus.Cli.Tests;

public class DeviceInformationTests
{
    [Theory]
    [InlineData(true, "1.2.3")]
    [InlineData(false, "not reported")]
    public void PresentsIdentityValidatedChannelsAndUnavailableChannels(bool knownFirmware, string firmware)
    {
        string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
        using var document = JsonDocument.Parse(File.ReadAllText(path));
        byte[] Report(string name) =>
            Convert.FromHexString(document.RootElement.GetProperty(name).GetProperty("report").GetString()!);
        byte[] identityReport = Report("identity");
        if (!knownFirmware) Array.Clear(identityReport, 24, 3);
        var identity = DeviceIdentity.Parse(identityReport);
        var i2c = I2cInfo.Parse(Report("i2c_info"), 0);
        var spi = SpiInfo.Parse(Report("spi_info"), 0);
        var information = new AdapterInformation(identity, [i2c], [spi],
            [new UnavailableChannel(1, "invalid")], [], SystemResetStatus.Ready);
        var output = new StringWriter();
        DeviceInformation.Write(output, "x\u001bport", information);
        string text = output.ToString();
        Assert.Contains("""adapter: "x\u001Bport" """.TrimEnd(), text);
        Assert.Contains($"firmware: {firmware}", text);
        Assert.DoesNotContain("protocol:", text);
        Assert.Contains($"I2C 0: INFO 0x20, data 0x21", text);
        Assert.Contains("I2C 1: unavailable (invalid INFO)", text);
        Assert.Contains("SPI 0: INFO 0x40, data 0x41", text);
        Assert.DoesNotContain('\u001b', text);
    }
}
