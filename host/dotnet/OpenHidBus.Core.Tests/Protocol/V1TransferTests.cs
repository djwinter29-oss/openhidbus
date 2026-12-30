// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text.Json;
using OpenHidBus.Protocol;
using OpenHidBus.Protocol.V1;
using V1I2cTransfer = OpenHidBus.Protocol.V1.I2cTransfer;
using V1SpiExchange = OpenHidBus.Protocol.V1.SpiExchange;
using V1I2cInfo = OpenHidBus.Protocol.V1.I2cInfo;
using V1SpiInfo = OpenHidBus.Protocol.V1.SpiInfo;

namespace OpenHidBus.Core.Tests;

public class V1TransferTests
{
    private static JsonDocument Load(string file) => JsonDocument.Parse(
        File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "vectors", file)));

    private static bool Flag(JsonElement element, string property) =>
        element.TryGetProperty(property, out var value) && value.GetBoolean();

    private static byte[] Bytes(JsonElement element, string property) =>
        Convert.FromHexString(element.GetProperty(property).GetString()!);

    private static V1I2cInfo I2cCapabilities(JsonElement caps)
    {
        using var fixture = Load("ohbp-v1-identity-info.json");
        var info = V1I2cInfo.Parse(Bytes(fixture.RootElement.GetProperty("i2c_info"), "report"), 0);
        byte features = (byte)((Flag(caps, "write_read") ? 2 : 0)
            | (Flag(caps, "probe") ? 4 : 0) | (Flag(caps, "count_prefixed_read") ? 8 : 0)
            | (Flag(caps, "read_direction_probe") ? 16 : 0));
        return info with
        {
            Features = features,
            MaxWrite = caps.GetProperty("max_write").GetUInt16(),
            MaxRead = caps.GetProperty("max_read").GetUInt16(),
            MaxMessageSize = caps.GetProperty("max_message_size").GetUInt16()
        };
    }

    private static V1SpiInfo SpiCapabilities(JsonElement caps)
    {
        using var fixture = Load("ohbp-v1-identity-info.json");
        var info = V1SpiInfo.Parse(Bytes(fixture.RootElement.GetProperty("spi_info"), "report"), 0);
        return info with
        {
            Features = (byte)((caps.GetProperty("modes").GetByte() << 4) | (Flag(caps, "lsb_first") ? 1 : 0)),
            MaxWrite = caps.GetProperty("max_write").GetUInt16(),
            MaxRead = caps.GetProperty("max_read").GetUInt16(),
            MaxExchange = caps.GetProperty("max_exchange").GetUInt16(),
            MaxMessageSize = caps.GetProperty("max_message_size").GetUInt16(),
            CsCount = caps.GetProperty("cs_count").GetByte(),
            CsPolarityMask = caps.GetProperty("cs_high").GetByte(),
            Settings = 0
        };
    }

    private static V1I2cTransfer I2c(JsonElement vector) => new(
        vector.GetProperty("seq").GetUInt16(), vector.GetProperty("address").GetInt32(),
        Bytes(vector, "write"), vector.GetProperty("read_length").GetInt32(),
        I2cCapabilities(vector.GetProperty("capabilities")),
        countPrefixed: Flag(vector, "count_prefixed"), readProbe: Flag(vector, "read_probe"));

    private static V1SpiExchange Spi(JsonElement vector) => new(
        vector.GetProperty("seq").GetUInt16(), vector.GetProperty("chip_select").GetInt32(),
        vector.GetProperty("mode").GetInt32(), Flag(vector, "lsb_first"), Flag(vector, "cs_high"),
        Flag(vector, "half_duplex"), Bytes(vector, "write"), vector.GetProperty("read_length").GetInt32(),
        SpiCapabilities(vector.GetProperty("capabilities")), vector.GetProperty("fill").GetByte());

    [Fact]
    public void SharedV1TransferVectorsEncodeAndPreserveProgress()
    {
        using var fixture = Load("ohbp-v1-transfer.json");
        foreach (var family in new[] { "i2c", "spi" })
        foreach (var vector in fixture.RootElement.GetProperty(family).EnumerateArray())
        {
            byte[] request;
            TransferResult result;
            if (family == "i2c")
            {
                var transfer = I2c(vector);
                request = transfer.Encode();
                result = transfer.ParseResponse(Bytes(vector, "response"));
            }
            else
            {
                var transfer = Spi(vector);
                request = transfer.Encode();
                result = transfer.ParseResponse(Bytes(vector, "response"));
            }
            Assert.Equal(Bytes(vector, "request"), request);
            Assert.Equal(vector.GetProperty("status").GetByte(), result.Status);
            Assert.Equal(vector.GetProperty("write_count").GetUInt16(), result.WriteCount);
            Assert.Equal(Bytes(vector, "read_data"), result.ReadData);
        }
    }

    [Fact]
    public void SharedV1InvalidResponsesAreRejected()
    {
        using var fixture = Load("ohbp-v1-transfer.json");
        foreach (var invalid in fixture.RootElement.GetProperty("invalid_responses").EnumerateArray())
        {
            string family = invalid.GetProperty("bus").GetString()!;
            string name = invalid.GetProperty("based_on").GetString()!;
            var vector = fixture.RootElement.GetProperty(family).EnumerateArray()
                .Single(item => item.GetProperty("name").GetString() == name);
            byte[] response = Bytes(invalid, "response");
            if (family == "i2c")
                Assert.Throws<OhbpFormatException>(() => I2c(vector).ParseResponse(response));
            else
                Assert.Throws<OhbpFormatException>(() => Spi(vector).ParseResponse(response));
        }
    }

    [Fact]
    public void I2cTenBitAndProbeValidationAreExplicit()
    {
        using var fixture = Load("ohbp-v1-transfer.json");
        var info = I2cCapabilities(fixture.RootElement.GetProperty("i2c")[0].GetProperty("capabilities"));
        Assert.Throws<NotSupportedException>(() => new V1I2cTransfer(1, 0x123, [], 1, info, tenBit: true));
        info = info with { Features = (byte)(info.Features | 1 | 16) };
        var transfer = new V1I2cTransfer(1, 0x123, [], 1, info, tenBit: true);
        Assert.Equal("01002000000001002381", Convert.ToHexString(transfer.Encode()).ToLowerInvariant());
        Assert.Throws<ArgumentException>(() => new V1I2cTransfer(1, 0x123, [], 0, info, tenBit: true, readProbe: true));
    }

    [Fact]
    public void SpiRejectsFullDuplexInThreeWireModeAndCopiesRequestData()
    {
        using var fixture = Load("ohbp-v1-transfer.json");
        var vector = fixture.RootElement.GetProperty("spi")[0];
        var info = SpiCapabilities(vector.GetProperty("capabilities"));
        Assert.Throws<NotSupportedException>(() =>
            new V1SpiExchange(1, 1, 3, true, true, false, [0x9f], 1, info with { Settings = 2 }));
        byte[] source = [0x9f];
        var exchange = new V1SpiExchange(1, 1, 3, true, true, false, source, 1, info);
        source[0] = 0;
        Assert.Equal(0x9f, exchange.Encode()[11]);
    }
}
