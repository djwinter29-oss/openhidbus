// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text.Json;
using OpenHidBus.Protocol;
using OpenHidBus.Protocol.V1;
using V1SpiInfo = OpenHidBus.Protocol.V1.SpiInfo;

namespace OpenHidBus.Core.Tests;

public class V1ControlTests
{
    private static V1SpiInfo SpiInfo()
    {
        string path = Path.Combine(AppContext.BaseDirectory, "vectors", "ohbp-v1-identity-info.json");
        using var document = JsonDocument.Parse(File.ReadAllText(path));
        byte[] report = Convert.FromHexString(
            document.RootElement.GetProperty("spi_info").GetProperty("report").GetString()!);
        return V1SpiInfo.Parse(report, 0);
    }

    [Fact]
    public void I2cClockCorrelatesRateAndRejectsInapplicableStatus()
    {
        var request = ControlRequest.I2cClock(0x1234, 100_000);
        Assert.Equal("34122100000000000000a0860100", Convert.ToHexString(request.Encode()).ToLowerInvariant());
        var response = request.Encode();
        Assert.Equal(100_000u, request.ParseResponse(response).ClockHz);
        response[10]++;
        Assert.Throws<OhbpFormatException>(() => request.ParseResponse(response));
        response = response[..10];
        response[3] = 0x06;
        Assert.Throws<OhbpFormatException>(() => request.ParseResponse(response));
    }

    [Fact]
    public void SpiClockEnforcesSelectionAndPreservesErrorStatus()
    {
        var info = SpiInfo();
        var request = ControlRequest.SpiClock(1, info.MaxHz, info);
        byte[] response = request.Encode();
        Assert.Equal(info.MaxHz, request.ParseResponse(response).ClockHz);
        response[10] ^= 1;
        Assert.Throws<OhbpFormatException>(() => request.ParseResponse(response));
        response = response[..10];
        response[3] = 0x09;
        Assert.Equal(new ControlResult(0x09, null), request.ParseResponse(response));
        response[3] = 0x04;
        Assert.Throws<OhbpFormatException>(() => request.ParseResponse(response));
    }

    [Fact]
    public void ResetRejectsWrongStatusOrUnexpectedPayload()
    {
        var request = ControlRequest.Reset(7, ChannelFamily.I2c);
        Assert.Equal("07002200000000000000", Convert.ToHexString(request.Encode()).ToLowerInvariant());
        var response = request.Encode();
        response[3] = 0x0a;
        Assert.Equal(0x0a, request.ParseResponse(response).Status);
        response[3] = 0x05;
        Assert.Throws<OhbpFormatException>(() => request.ParseResponse(response));
        Assert.Throws<OhbpFormatException>(() => request.ParseResponse([.. request.Encode(), 0]));
    }

    [Fact]
    public void SpiConfigurationMustFitAndEchoEveryField()
    {
        var info = SpiInfo() with { ConfigFeatures = 0x1f };
        var config = new SpiConfiguration(info.CsPolarityMask, 2, 1, 1);
        var request = ControlRequest.ConfigureSpi(7, config, info);
        byte[] response = request.Encode();
        Assert.Equal(15, response.Length);
        Assert.Equal(0, request.ParseResponse(response).Status);
        response[14] = 2;
        Assert.Throws<OhbpFormatException>(() => request.ParseResponse(response));
        Assert.Throws<NotSupportedException>(() =>
            ControlRequest.ConfigureSpi(7, config, info with { ConfigFeatures = 0 }));
        Assert.Throws<ArgumentException>(() => ControlRequest.ConfigureSpi(7,
            config with { PostTransferDelayUs = ushort.MaxValue, WordDelayUs = 0xfe },
            info with { OperationMs = 1 }));
        Assert.Throws<ArgumentException>(() =>
            ControlRequest.ConfigureSpi(7, config, info with { MaxExchange = 0 }));
        Assert.Throws<ArgumentException>(() =>
            ControlRequest.SpiClock(7, 100, info with { MinHz = 0 }));
    }
}
