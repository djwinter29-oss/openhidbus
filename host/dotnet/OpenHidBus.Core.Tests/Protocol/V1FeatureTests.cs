// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text.Json;
using OpenHidBus.Protocol;
using OpenHidBus.Protocol.V1;
using V1Identity = OpenHidBus.Protocol.V1.DeviceIdentity;
using V1I2cInfo = OpenHidBus.Protocol.V1.I2cInfo;
using V1SpiInfo = OpenHidBus.Protocol.V1.SpiInfo;

namespace OpenHidBus.Core.Tests;

public class V1FeatureTests
{
    private static byte[] Report(string name)
    {
        string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
        using var document = JsonDocument.Parse(File.ReadAllText(path));
        return Convert.FromHexString(document.RootElement.GetProperty(name).GetProperty("report").GetString()!);
    }

    [Fact]
    public void IdentityAndInfoParseSharedV1Vectors()
    {
        var identity = V1Identity.Parse(Report("identity"));
        var i2c = V1I2cInfo.Parse(Report("i2c_info"), 0);
        var spi = V1SpiInfo.Parse(Report("spi_info"), 0);
        Assert.Equal((ushort)42, identity.SessionId);
        Assert.Equal("BOARD123", identity.BoardName);
        Assert.Equal("MCU00000", identity.McuName);
        Assert.Equal(new Version(1, 2, 3), identity.FirmwareVersion);
        Assert.Equal((byte)2, identity.I2cCount);
        Assert.Equal((byte)1, identity.SpiCount);
        Assert.Equal((byte)0x23, identity.I2cDataReportId(1));
        Assert.Equal((byte)0x40, identity.SpiInfoReportId(0));
        Assert.Equal(identity.SessionId, i2c.SessionId);
        Assert.Equal(identity.SessionId, spi.SessionId);
        Assert.Equal(100_000u, i2c.ClockHz);
        Assert.Equal(1_000_000u, spi.ClockHz);
    }

    [Fact]
    public void MalformedOptionalNamesDoNotRejectIdentity()
    {
        byte[] report = Report("identity");
        report[8] = 0;
        report[16] = 0xff;
        var identity = V1Identity.Parse(report);
        Assert.Null(identity.BoardName);
        Assert.Null(identity.McuName);
    }

    [Theory]
    [InlineData(0, 0x02)]
    [InlineData(5, 0x02)]
    [InlineData(6, 0x00)]
    [InlineData(29, 0x01)]
    public void RejectsInvalidIdentityFields(int offset, byte value)
    {
        byte[] report = Report("identity");
        report[offset] = value;
        Assert.Throws<OhbpFormatException>(() => V1Identity.Parse(report));
    }

    [Theory]
    [InlineData("i2c_info", 1, 4)]
    [InlineData("i2c_info", 2, 0xff)]
    [InlineData("i2c_info", 38, 1)]
    [InlineData("spi_info", 1, 4)]
    [InlineData("spi_info", 2, 0x08)]
    [InlineData("spi_info", 52, 1)]
    public void RejectsInvalidInfoFields(string name, int offset, byte value)
    {
        byte[] report = Report(name);
        report[offset] = value;
        if (name == "i2c_info")
            Assert.Throws<OhbpFormatException>(() => V1I2cInfo.Parse(report, 0));
        else
            Assert.Throws<OhbpFormatException>(() => V1SpiInfo.Parse(report, 0));
    }

    [Fact]
    public void RejectsInvalidChannelsAndMismatchedReportIds()
    {
        var identity = V1Identity.Parse(Report("identity"));
        Assert.Throws<ArgumentOutOfRangeException>(() => identity.I2cInfoReportId(2));
        Assert.Throws<ArgumentOutOfRangeException>(() => V1SpiInfo.Parse(Report("spi_info"), 16));
        Assert.Throws<OhbpFormatException>(() => V1I2cInfo.Parse(Report("i2c_info"), 1));
        Assert.Throws<OhbpFormatException>(() => V1Identity.Parse(new byte[63]));
    }

    [Fact]
    public void RejectsImpossibleClockAndDelayBudgets()
    {
        byte[] i2c = Report("i2c_info");
        i2c[8] = 1;
        Array.Clear(i2c, 9, 3);
        Assert.Throws<OhbpFormatException>(() => V1I2cInfo.Parse(i2c, 0));

        byte[] spi = Report("spi_info");
        spi[26] = 1;
        spi[27] = 0;
        Assert.Throws<OhbpFormatException>(() => V1SpiInfo.Parse(spi, 0));
    }

    [Fact]
    public void RejectsUnsupportedSpiDelayAndCountedReadLimit()
    {
        byte[] spi = Report("spi_info");
        spi[3] &= 0xef;
        Assert.Throws<OhbpFormatException>(() => V1SpiInfo.Parse(spi, 0));
        byte[] i2c = Report("i2c_info");
        i2c[14] = 1;
        i2c[15] = 0;
        Assert.Throws<OhbpFormatException>(() => V1I2cInfo.Parse(i2c, 0));
    }
}
