// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol.V1;

namespace OpenHidBus.Host;

/// <summary>An SPI handle for a channel declared to have no external selects.</summary>
/// <remarks>Unverified history can make even a successful-looking result stale.</remarks>
public sealed class SpiChannel : IDisposable
{
    private readonly SpiChannelCore _core;
    private readonly HostSession _information;
    private readonly int _channel;
    private readonly ChannelHandleLifetime _lifetime = new();

    internal SpiChannel(SpiChannelCore core, HostSession information, int channel)
    {
        _core = core;
        _information = information;
        _channel = channel;
    }

    public SpiInfo ReadInfo() => _lifetime.Run(() => _information.ReadSpiInfo(_channel));

    public Task<ChannelControlResult> SetClockAsync(uint ceilingHz) =>
        _lifetime.RunAsync(async () => Convert(await _core.SetClockAsync(ceilingHz).ConfigureAwait(false)));

    public Task<ChannelControlResult> SetConfigurationAsync(SpiConfiguration configuration) =>
        _lifetime.RunAsync(async () => Convert(await _core.SetConfigurationAsync(configuration).ConfigureAwait(false)));

    /// <summary>Request a channel reset; unavailable when history is unverified.</summary>
    public Task<ChannelControlResult> ResetAsync() =>
        _lifetime.RunAsync(async () => Convert(await _core.ResetAsync().ConfigureAwait(false)));

    public Task<SpiOperationResult> ExchangeAsync(SpiOperationRequest request,
        ReadOnlyMemory<byte> write, int readLength)
    {
        if (write.Length > 1022 - 11)
            throw new ArgumentOutOfRangeException(nameof(write), "SPI write exceeds the maximum OHBP message size");
        byte[] captured = write.ToArray();
        return _lifetime.RunAsync(() => _core.ExchangeAsync(request, captured, readLength));
    }

    /// <summary>Retry a failed INFO check without repeating the committed command.</summary>
    public Task RetryInfoCheckAsync() => _lifetime.RunAsync(_core.RetryInfoCheckAsync);

    private static ChannelControlResult Convert(TrackedChannelResult<ControlResult> result) =>
        new(result.Result, result.InfoError);

    /// <summary>Wait for this handle's admitted calls, then prevent further calls through it.</summary>
    public void Dispose() => _lifetime.Dispose();
}
