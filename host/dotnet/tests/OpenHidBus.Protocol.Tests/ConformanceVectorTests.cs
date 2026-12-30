// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text.Json;
using OpenHidBus.Protocol;

namespace OpenHidBus.Protocol.Tests;

/// <summary>Runs this codec, written from the specification, against the shared vectors.</summary>
public class ConformanceVectorTests
{
    private static readonly JsonElement Corpus = Load();

    private static readonly Dictionary<string, (string Info, byte ReportId)> Fixtures = new()
    {
        ["i2c"] = ("i2c-info", 0x20),
        ["i2c1"] = ("i2c1-info", 0x22),
        ["spi"] = ("spi-info", 0x40),
        ["spi1"] = ("spi1-info", 0x42),
    };

    private static JsonElement Load()
    {
        for (var dir = new DirectoryInfo(AppContext.BaseDirectory); dir != null; dir = dir.Parent)
        {
            var path = Path.Combine(dir.FullName, "tests", "conformance", "ohbp-development.json");
            if (File.Exists(path))
                return JsonDocument.Parse(File.ReadAllText(path)).RootElement;
        }
        throw new FileNotFoundException("tests/conformance/ohbp-development.json not found");
    }

    private static IEnumerable<JsonElement> Section(string name) => Corpus.GetProperty(name).EnumerateArray();

    private static JsonElement Case(string section, string name) =>
        Section(section).Single(c => c.GetProperty("name").GetString() == name);

    private static string? Str(JsonElement c, string key) =>
        c.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;

    private static byte[] Hex(string hex) => Convert.FromHexString(hex);

    public static TheoryData<string> Names(string section)
    {
        var data = new TheoryData<string>();
        foreach (var c in Section(section))
            data.Add(c.GetProperty("name").GetString()!);
        return data;
    }

    public static TheoryData<string> FeatureCases() => Names("feature_cases");
    public static TheoryData<string> FeatureWrites() => Names("feature_writes");
    public static TheoryData<string> I2cCases() => Names("i2c_cases");
    public static TheoryData<string> SpiCases() => Names("spi_cases");

    private static void ParseFeature(string fixture, byte[] report, bool newerMinor)
    {
        if (fixture.StartsWith("adapter", StringComparison.Ordinal))
            DeviceIdentity.Parse(report);
        else if (fixture.StartsWith("i2c", StringComparison.Ordinal))
            I2cInfo.Parse(report, Fixtures[fixture].ReportId, newerMinor: newerMinor);
        else
            SpiInfo.Parse(report, Fixtures[fixture].ReportId, newerMinor: newerMinor);
    }

    private static byte[] InfoReport(JsonElement c)
    {
        string name = Str(c, "info") ?? Fixtures[Str(c, "fixture")!].Info;
        return Hex(Str(Case("feature_cases", name), "report")!);
    }

    [Theory]
    [MemberData(nameof(FeatureCases))]
    public void FeatureReport(string name)
    {
        var c = Case("feature_cases", name);
        var report = Hex(Str(c, "report")!);
        bool newer = c.TryGetProperty("newer_minor", out var n) && n.GetBoolean();
        string fixture = Str(c, "fixture")!;
        if (Str(c, "expected") == "accept")
            ParseFeature(fixture, report, newer);
        else
            Assert.Throws<OhbpFormatException>(() => ParseFeature(fixture, report, newer));
    }

    [Theory]
    [MemberData(nameof(FeatureWrites))]
    public void FeatureWrite(string name)
    {
        var c = Case("feature_writes", name);
        var info = InfoReport(c);
        var report = Hex(Str(c, "report")!);
        bool accepted = Str(c, "fixture")!.StartsWith("i2c", StringComparison.Ordinal)
            ? I2cInfo.Parse(info, info[0]).AcceptsWrite(report)
            : SpiInfo.Parse(info, info[0]).AcceptsWrite(report);
        Assert.Equal(Str(c, "expected") == "accept", accepted);
    }

    [Theory]
    [MemberData(nameof(I2cCases))]
    public void I2cDataReport(string name) => RunDataCase("i2c_cases", name, isI2c: true);

    [Theory]
    [MemberData(nameof(SpiCases))]
    public void SpiDataReport(string name) => RunDataCase("spi_cases", name, isI2c: false);

    private static void RunDataCase(string section, string name, bool isI2c)
    {
        var c = Case(section, name);
        var info = InfoReport(c);
        var output = Hex(Str(c, "output")!);
        ulong lastId = c.TryGetProperty("last_id", out var l) ? l.GetUInt64() : 0;
        var decision = isI2c
            ? I2cTransfer.Evaluate(I2cInfo.Parse(info, info[0]), lastId, output)
            : SpiExchange.Evaluate(SpiInfo.Parse(info, info[0]), lastId, output);
        string? input = Str(c, "input");
        int busEvents = c.GetProperty("bus").GetArrayLength();

        if (input is null)
        {
            Assert.Equal(DeviceAction.Discard, decision.Action);
            return;
        }
        var response = Hex(input);
        Assert.NotEqual(DeviceAction.Discard, decision.Action);
        if (decision.Action == DeviceAction.Respond)
        {
            Assert.Equal(0, busEvents);
            var expected = isI2c
                ? I2cTransfer.ErrorResponse(output, decision.Status)
                : SpiExchange.ErrorResponse(output, decision.Status);
            Assert.Equal(Convert.ToHexString(expected), Convert.ToHexString(response));
        }
        else
        {
            Assert.True(busEvents > 0, "An executed request must describe its bus activity");
        }
        if (isI2c)
            I2cTransfer.ValidateResponse(output, response);
        else
            SpiExchange.ValidateResponse(output, response);
    }
}
