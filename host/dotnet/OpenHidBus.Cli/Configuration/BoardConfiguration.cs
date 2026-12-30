// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Globalization;
using System.Text;
using System.Text.Json;

namespace OpenHidBus.Cli;

internal sealed record SpiBoardSettings(byte? PolarityMask, bool NoExternalSelects);

internal sealed class BoardConfiguration
{
    private const int MaximumBytes = 64 * 1024;
    internal string? Device { get; }
    internal IReadOnlyDictionary<int, uint> I2cRates { get; }
    internal IReadOnlyDictionary<int, SpiBoardSettings> Spi { get; }

    private BoardConfiguration(string? device, Dictionary<int, uint> i2c, Dictionary<int, SpiBoardSettings> spi)
    {
        Device = device;
        I2cRates = i2c;
        Spi = spi;
    }

    internal static BoardConfiguration Load(string path)
    {
        using var source = File.OpenRead(path);
        using var reader = new BinaryReader(source);
        return Parse(reader.ReadBytes(MaximumBytes + 1));
    }

    internal static BoardConfiguration Parse(ReadOnlySpan<byte> content)
    {
        if (content.Length > MaximumBytes)
            throw new ArgumentException("Configuration file is larger than 64 KiB");
        try
        {
            string text = new UTF8Encoding(false, true).GetString(content);
            using var document = JsonDocument.Parse(text, new JsonDocumentOptions { MaxDepth = 32 });
            JsonElement root = document.RootElement;
            CheckObject(root, "configuration", "version", "device", "i2c", "spi");
            if (!root.TryGetProperty("version", out var version) || Integer(version, 1, 1, "configuration version") != 1)
                throw new ArgumentException("Configuration version must be 1");

            string? device = null;
            if (root.TryGetProperty("device", out var path) && path.ValueKind != JsonValueKind.Null)
            {
                if (path.ValueKind != JsonValueKind.String)
                    throw new ArgumentException("Configuration device must be a nonempty path");
                device = path.GetString();
                if (string.IsNullOrEmpty(device) || device.Contains('\0'))
                    throw new ArgumentException("Configuration device must be a nonempty path");
            }

            var i2c = new Dictionary<int, uint>();
            if (root.TryGetProperty("i2c", out var i2cObject))
            {
                CheckChannels(i2cObject, "I2C");
                foreach (var channel in i2cObject.EnumerateObject())
                {
                    CheckObject(channel.Value, "I2C channel", "rate_hz");
                    if (!channel.Value.TryGetProperty("rate_hz", out var rate))
                        throw new ArgumentException("I2C channel requires rate_hz");
                    i2c.Add(Channel(channel.Name), (uint)Integer(rate, 1, 1_000_000, "I2C rate"));
                }
            }

            var spi = new Dictionary<int, SpiBoardSettings>();
            if (root.TryGetProperty("spi", out var spiObject))
            {
                CheckChannels(spiObject, "SPI");
                foreach (var channel in spiObject.EnumerateObject())
                {
                    CheckObject(channel.Value, "SPI channel", "polarity_mask", "external_selects");
                    bool hasMask = channel.Value.TryGetProperty("polarity_mask", out var mask);
                    bool hasExternal = channel.Value.TryGetProperty("external_selects", out var external);
                    if (!hasMask && !hasExternal) throw new ArgumentException("SPI channel has no settings");
                    byte? polarity = hasMask ? (byte)Integer(mask, 0, 255, "SPI polarity mask") : null;
                    if (hasExternal && (external.ValueKind != JsonValueKind.String || external.GetString() != "none"))
                        throw new ArgumentException("SPI external_selects must be none");
                    spi.Add(Channel(channel.Name), new SpiBoardSettings(polarity, hasExternal));
                }
            }
            if ((i2c.Count != 0 || spi.Count != 0) && device is null)
                throw new ArgumentException("Board settings require a configuration device path");
            return new BoardConfiguration(device, i2c, spi);
        }
        catch (JsonException error)
        {
            throw new ArgumentException("Invalid configuration JSON", error);
        }
        catch (DecoderFallbackException error)
        {
            throw new ArgumentException("Configuration must be UTF-8", error);
        }
    }

    internal uint? I2cRate(int channel, uint? requested, bool confirmBoard)
    {
        if (requested is not null || !I2cRates.TryGetValue(channel, out uint saved)) return requested;
        if (!confirmBoard) throw new ArgumentException("Saved board settings require --confirm-board");
        return saved;
    }

    internal void ValidateAdapter(string selectedPath, string? systemPath, int i2cCount, int spiCount,
        Func<int, int> spiSelectCount, IEnumerable<int> noExternalSelects)
    {
        if (Device is not null && Device != selectedPath && Device != systemPath)
            throw new ArgumentException("Configuration device does not match the selected adapter");
        if (I2cRates.Keys.Any(channel => channel >= i2cCount))
            throw new ArgumentException("Configuration references an unadvertised I2C channel");
        if (Spi.Keys.Any(channel => channel >= spiCount))
            throw new ArgumentException("Configuration references an unadvertised SPI channel");
        if (noExternalSelects.Any(channel => channel >= spiCount))
            throw new ArgumentException("External-select declaration references an unadvertised SPI channel");
        foreach (var (channel, settings) in Spi)
        {
            if (settings.PolarityMask is byte mask && (mask >> spiSelectCount(channel)) != 0)
                throw new ArgumentException("Configuration SPI polarity mask exceeds channel select count");
        }
    }

    private static void CheckObject(JsonElement value, string name, params string[] allowed)
    {
        if (value.ValueKind != JsonValueKind.Object) throw new ArgumentException($"{name} must be an object");
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var property in value.EnumerateObject())
        {
            if (!seen.Add(property.Name)) throw new ArgumentException("Duplicate configuration key");
            if (!allowed.Contains(property.Name, StringComparer.Ordinal))
                throw new ArgumentException($"{name} contains unknown keys");
        }
    }

    private static void CheckChannels(JsonElement value, string name)
    {
        if (value.ValueKind != JsonValueKind.Object) throw new ArgumentException($"{name} must be an object");
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var property in value.EnumerateObject())
        {
            if (!seen.Add(property.Name)) throw new ArgumentException("Duplicate configuration key");
            _ = Channel(property.Name);
        }
    }

    private static int Channel(string name)
    {
        if (!int.TryParse(name, NumberStyles.None, CultureInfo.InvariantCulture, out int channel)
            || channel is < 0 or > 15 || name != channel.ToString(CultureInfo.InvariantCulture))
            throw new ArgumentException("Configuration channel keys must be canonical decimal numbers from 0 to 15");
        return channel;
    }

    private static int Integer(JsonElement value, int minimum, int maximum, string name)
    {
        if (value.ValueKind != JsonValueKind.Number || !value.TryGetInt32(out int result)
            || result < minimum || result > maximum)
            throw new ArgumentException($"{name} must be an integer between {minimum} and {maximum}");
        return result;
    }
}
