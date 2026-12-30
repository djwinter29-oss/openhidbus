// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Text.Json;
using OpenHidBus.Host;

namespace OpenHidBus.Cli;

internal static class DeviceInformation
{
    internal static void Write(TextWriter output, string path, AdapterInformation information)
    {
        var identity = information.Identity;
        output.WriteLine($"adapter: {JsonSerializer.Serialize(path)}");
        output.WriteLine($"board: {identity.BoardName ?? "not reported"}");
        output.WriteLine($"mcu: {identity.McuName ?? "not reported"}");
        output.WriteLine($"firmware: {identity.FirmwareVersion?.ToString() ?? "not reported"}");
        output.WriteLine("protocol: 1");
        output.WriteLine($"session_id: {identity.SessionId}");
        output.WriteLine($"I2C channels: {identity.I2cCount}");
        output.WriteLine($"SPI channels: {identity.SpiCount}");
        if (information.ResetStatus != SystemResetStatus.Ready)
            output.WriteLine("reset_status: rebooting");

        var i2c = information.I2cChannels.ToDictionary(channel => channel.Channel);
        for (int channel = 0; channel < identity.I2cCount; channel++)
        {
            if (!i2c.TryGetValue(channel, out var info))
            {
                output.WriteLine($"I2C {channel}: unavailable (invalid INFO)");
                continue;
            }
            output.WriteLine($"I2C {channel}: INFO 0x{identity.I2cInfoReportId(channel):x2}, data 0x{identity.I2cDataReportId(channel):x2}");
            output.WriteLine($"  state: {State(info.State)}; clock_hz: {info.ClockHz}; topology: 1");
            output.WriteLine($"  max_write: {info.MaxWrite}; max_read: {info.MaxRead}; max_message_size: {info.MaxMessageSize}");
            output.WriteLine($"  write_read: {Flag(info.Features, 2)}; ten_bit: {Flag(info.Features, 1)}; " +
                $"probe: {Flag(info.Features, 4)}; count_prefixed_read: {Flag(info.Features, 8)}; " +
                $"read_direction_probe: {Flag(info.Features, 16)}");
            output.WriteLine($"  stretch_ms: {info.StretchMs}; operation_ms: {info.OperationMs}");
        }

        var spi = information.SpiChannels.ToDictionary(channel => channel.Channel);
        for (int channel = 0; channel < identity.SpiCount; channel++)
        {
            if (!spi.TryGetValue(channel, out var info))
            {
                output.WriteLine($"SPI {channel}: unavailable (invalid INFO)");
                continue;
            }
            output.WriteLine($"SPI {channel}: INFO 0x{identity.SpiInfoReportId(channel):x2}, data 0x{identity.SpiDataReportId(channel):x2}");
            output.WriteLine($"  state: {State(info.State)}; clock_hz: {info.ClockHz}; min_hz: {info.MinHz}; max_hz: {info.MaxHz}");
            output.WriteLine($"  max_write: {info.MaxWrite}; max_read: {info.MaxRead}; max_exchange: {info.MaxExchange}; max_message_size: {info.MaxMessageSize}");
            output.WriteLine($"  modes_mask: 0x{info.Features >> 4:x}; lsb_first: {Flag(info.Features, 1)}; cs_count: {info.CsCount}; cs_polarity_mask: 0x{info.CsPolarityMask:x2}");
            output.WriteLine($"  settings: 0x{info.Settings:x2}; config_features: 0x{info.ConfigFeatures:x2}; " +
                $"word_delay_us: {info.WordDelayUs}; post_transfer_delay_us: {info.PostTransferDelayUs}; operation_ms: {info.OperationMs}");
        }
    }

    private static bool Flag(byte flags, int mask) => (flags & mask) != 0;
    private static string State(byte state) => state switch
    {
        0 => "ready",
        1 => "inhibited",
        2 => "resetting",
        3 => "clock not set",
        _ => $"invalid ({state})"
    };
}
