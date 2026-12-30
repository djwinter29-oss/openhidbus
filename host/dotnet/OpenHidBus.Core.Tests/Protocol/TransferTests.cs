// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text.Json;
using OpenHidBus.Protocol;

namespace OpenHidBus.Core.Tests;

public class TransferTests
{
    private static JsonDocument Load(string file) => JsonDocument.Parse(
        File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "vectors", file)));

    private static bool Flag(JsonElement element, string property) =>
        element.TryGetProperty(property, out var value) && value.GetBoolean();

    private static byte[] Bytes(JsonElement element, string property) =>
        Convert.FromHexString(element.GetProperty(property).GetString()!);

    private static I2cInfo I2cCapabilities(JsonElement caps)
    {
        using var fixture = Load("ohbp-v1-identity-info.json");
        var info = I2cInfo.Parse(Bytes(fixture.RootElement.GetProperty("i2c_info"), "report"), 0);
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

    private static SpiInfo SpiCapabilities(JsonElement caps)
    {
        using var fixture = Load("ohbp-v1-identity-info.json");
        var info = SpiInfo.Parse(Bytes(fixture.RootElement.GetProperty("spi_info"), "report"), 0);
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

    private static I2cTransfer I2c(JsonElement vector) => new(
        vector.GetProperty("seq").GetUInt16(), vector.GetProperty("address").GetInt32(),
        Bytes(vector, "write"), vector.GetProperty("read_length").GetInt32(),
        I2cCapabilities(vector.GetProperty("capabilities")),
        countPrefixed: Flag(vector, "count_prefixed"), readProbe: Flag(vector, "read_probe"));

    private static SpiExchange Spi(JsonElement vector) => new(
        vector.GetProperty("seq").GetUInt16(), vector.GetProperty("chip_select").GetInt32(),
        vector.GetProperty("mode").GetInt32(), Flag(vector, "lsb_first"), Flag(vector, "cs_high"),
        Flag(vector, "half_duplex"), Bytes(vector, "write"), vector.GetProperty("read_length").GetInt32(),
        SpiCapabilities(vector.GetProperty("capabilities")), vector.GetProperty("fill").GetByte());

    public static IEnumerable<object[]> TransferVectorNames()
    {
        using var fixture = Load("ohbp-v1-transfer.json");
        foreach (var family in new[] { "i2c", "spi" })
        foreach (var vector in fixture.RootElement.GetProperty(family).EnumerateArray())
            yield return [family, vector.GetProperty("name").GetString()!];
    }

    public static IEnumerable<object[]> InvalidResponseNames()
    {
        using var fixture = Load("ohbp-v1-transfer.json");
        foreach (var vector in fixture.RootElement.GetProperty("invalid_responses").EnumerateArray())
            yield return [vector.GetProperty("bus").GetString()!, vector.GetProperty("name").GetString()!];
    }

    [Theory]
    [MemberData(nameof(TransferVectorNames))]
    public void SharedTransferVectorsEncodeAndPreserveProgress(string family, string name)
    {
        using var fixture = Load("ohbp-v1-transfer.json");
        var vector = fixture.RootElement.GetProperty(family).EnumerateArray()
            .Single(item => item.GetProperty("name").GetString() == name);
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

    [Theory]
    [MemberData(nameof(InvalidResponseNames))]
    public void SharedInvalidResponsesAreRejected(string family, string name)
    {
        using var fixture = Load("ohbp-v1-transfer.json");
        var invalid = fixture.RootElement.GetProperty("invalid_responses").EnumerateArray()
            .Single(item => item.GetProperty("bus").GetString() == family
                && item.GetProperty("name").GetString() == name);
        string basedOn = invalid.GetProperty("based_on").GetString()!;
        var vector = fixture.RootElement.GetProperty(family).EnumerateArray()
            .Single(item => item.GetProperty("name").GetString() == basedOn);
        byte[] response = Bytes(invalid, "response");
        if (family == "i2c")
            Assert.Throws<OhbpFormatException>(() => I2c(vector).ParseResponse(response));
        else
            Assert.Throws<OhbpFormatException>(() => Spi(vector).ParseResponse(response));
    }

    [Fact]
    public void I2cTenBitAndProbeValidationAreExplicit()
    {
        using var fixture = Load("ohbp-v1-transfer.json");
        var info = I2cCapabilities(fixture.RootElement.GetProperty("i2c")[0].GetProperty("capabilities"));
        Assert.Throws<NotSupportedException>(() => new I2cTransfer(1, 0x123, [], 1, info, tenBit: true));
        info = info with { Features = (byte)(info.Features | 1 | 16) };
        var transfer = new I2cTransfer(1, 0x123, [], 1, info, tenBit: true);
        Assert.Equal("01002000000001002381", Convert.ToHexString(transfer.Encode()).ToLowerInvariant());
        Assert.Throws<ArgumentException>(() => new I2cTransfer(1, 0x123, [], 0, info, tenBit: true, readProbe: true));
    }

    [Fact]
    public void SpiRejectsFullDuplexInThreeWireModeAndCopiesRequestData()
    {
        using var fixture = Load("ohbp-v1-transfer.json");
        var vector = fixture.RootElement.GetProperty("spi")[0];
        var info = SpiCapabilities(vector.GetProperty("capabilities"));
        Assert.Throws<NotSupportedException>(() =>
            new SpiExchange(1, 1, 3, true, true, false, [0x9f], 1, info with { Settings = 2 }));
        byte[] source = [0x9f];
        var exchange = new SpiExchange(1, 1, 3, true, true, false, source, 1, info);
        source[0] = 0;
        Assert.Equal(0x9f, exchange.Encode()[11]);
    }
}
