// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol;

namespace OpenHidBus.Host;

/// <summary>An SPI handle sharing channel state and any external-select owner.</summary>
/// <remarks>
/// Unverified history can make even a successful-looking result stale.
/// Cancellation only withdraws calls waiting for handle or channel admission;
/// after admission, the operation continues and returns its tracked outcome.
/// </remarks>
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

    internal void ThrowIfCallbackReentrant() => SpiExternalSelectCallbackScope.ThrowIfReentrant(_information);

    public SpiInfo ReadInfo()
    {
        ThrowIfCallbackReentrant();
        return _lifetime.Run(() => _information.ReadSpiInfo(_channel));
    }

    /// <summary>Bind the shared board owner to an external-select-capable channel.</summary>
    public void SetExternalSelectOwner(SpiExternalSelectOwner owner)
    {
        ThrowIfCallbackReentrant();
        _lifetime.Run(() =>
        {
            _core.SetExternalSelectOwner(owner, updateRegistration: true);
            return true;
        });
    }

    public Task<ChannelControlResult> SetClockAsync(uint ceilingHz, CancellationToken cancellationToken = default)
    {
        ThrowIfCallbackReentrant();
        return _lifetime.RunAsync(async () => Convert(await _core.SetClockAsync(ceilingHz, cancellationToken).ConfigureAwait(false)), cancellationToken);
    }

    public Task<ChannelControlResult> SetConfigurationAsync(SpiConfiguration configuration, CancellationToken cancellationToken = default)
    {
        ThrowIfCallbackReentrant();
        return _lifetime.RunAsync(async () => Convert(await _core.SetConfigurationAsync(configuration, cancellationToken).ConfigureAwait(false)), cancellationToken);
    }

    /// <summary>Request a channel reset; unavailable when history is unverified.</summary>
    public Task<ChannelControlResult> ResetAsync(CancellationToken cancellationToken = default)
    {
        ThrowIfCallbackReentrant();
        return _lifetime.RunAsync(async () => Convert(await _core.ResetAsync(cancellationToken).ConfigureAwait(false)), cancellationToken);
    }

    public Task<SpiOperationResult> ExchangeAsync(SpiOperationRequest request,
        ReadOnlyMemory<byte> write, int readLength, CancellationToken cancellationToken = default)
    {
        ThrowIfCallbackReentrant();
        if (write.Length > 1022 - 11)
            throw new ArgumentOutOfRangeException(nameof(write), "SPI write exceeds the maximum OHBP message size");
        byte[] captured = write.ToArray();
        return _lifetime.RunAsync(() => _core.ExchangeAsync(request, captured, readLength, cancellationToken), cancellationToken);
    }

    /// <summary>
    /// Execute the restricted System.Device profile. Its checks and the
    /// exchange are serialized with every other operation on this channel.
    /// </summary>
    internal Task<SpiOperationResult> ExchangeSystemDeviceAsync(SpiOperationRequest request,
        ReadOnlyMemory<byte> write, int readLength)
    {
        ThrowIfCallbackReentrant();
        if (write.Length > 1022 - 11)
            throw new ArgumentOutOfRangeException(nameof(write), "SPI write exceeds the maximum OHBP message size");
        byte[] captured = write.ToArray();
        return _lifetime.RunAsync(() => _core.ExchangeSystemDeviceAsync(request, captured, readLength));
    }

    internal void RegisterSystemDeviceSafety(OpenHidBusSpiSafety safety)
    {
        ThrowIfCallbackReentrant();
        _lifetime.Run(() =>
        {
            _core.RegisterSystemDeviceSafety(safety);
            return true;
        });
    }

    /// <summary>Retry a failed INFO check without repeating the committed command.</summary>
    public Task RetryInfoCheckAsync(CancellationToken cancellationToken = default)
    {
        ThrowIfCallbackReentrant();
        return _lifetime.RunAsync(() => _core.RetryInfoCheckAsync(cancellationToken), cancellationToken);
    }

    private static ChannelControlResult Convert(TrackedChannelResult<ControlResult> result) =>
        new(result.Result, result.InfoError);

    /// <summary>Wait for this handle's admitted calls, then prevent further calls through it.</summary>
    public void Dispose()
    {
        ThrowIfCallbackReentrant();
        _lifetime.Dispose();
    }
}
