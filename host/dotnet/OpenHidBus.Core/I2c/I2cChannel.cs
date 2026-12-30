// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol;

namespace OpenHidBus.Host;

/// <summary>A peer control result and the outcome of its required INFO check.</summary>
public sealed record ChannelControlResult(ControlResult Result, Exception? InfoError);

/// <summary>Bus work failed after the peer committed one or more preparation commands.</summary>
public sealed class ChannelPreparationException : IOException
{
    internal ChannelPreparationException(ControlResult? configuration, ControlResult? clock, Exception cause)
        : base("Channel operation failed after settings were committed", cause)
    {
        Configuration = configuration;
        Clock = clock;
    }

    public ControlResult? Configuration { get; }
    public ControlResult? Clock { get; }

    internal static bool IsOperationFailure(Exception error) =>
        error is IOException or InvalidOperationException or ArgumentException
            or NotSupportedException or Protocol.OhbpFormatException;
}

/// <summary>An I²C handle sharing rate preparation and state with its session.</summary>
/// <remarks>
/// Unverified history can make even a successful-looking result stale.
/// Cancellation only withdraws calls waiting for handle or channel admission;
/// after admission, the operation continues and returns its tracked outcome.
/// </remarks>
public sealed class I2cChannel : IDisposable
{
    private readonly I2cChannelCore _core;
    private readonly HostSession _information;
    private readonly int _channel;
    private readonly ChannelHandleLifetime _lifetime;

    internal I2cChannel(I2cChannelCore core, HostSession information, int channel)
    {
        _core = core;
        _information = information;
        _channel = channel;
        _lifetime = new ChannelHandleLifetime(information);
    }

    public I2cInfo ReadInfo() => _lifetime.Run(() => _information.ReadI2cInfo(_channel));

    public Task<ChannelControlResult> SetClockAsync(uint rateHz, CancellationToken cancellationToken = default) =>
        _lifetime.RunAsync(async () => Convert(await _core.SetClockAsync(rateHz, cancellationToken).ConfigureAwait(false)), cancellationToken);

    /// <summary>Request a channel reset; unavailable when history is unverified.</summary>
    public Task<ChannelControlResult> ResetAsync(CancellationToken cancellationToken = default) =>
        _lifetime.RunAsync(async () => Convert(await _core.ResetAsync(cancellationToken).ConfigureAwait(false)), cancellationToken);

    public Task<I2cOperationResult> TransferAsync(int address, ReadOnlyMemory<byte> write, int readLength,
        uint? rateHz = null, bool tenBit = false, CancellationToken cancellationToken = default)
    {
        byte[] captured = CaptureWrite(write);
        return _lifetime.RunAsync(() => _core.TransferAsync(address, captured, readLength, rateHz, tenBit, cancellationToken), cancellationToken);
    }

    public Task<I2cOperationResult> ReadCountedAsync(int address, ReadOnlyMemory<byte> write,
        uint? rateHz = null, bool tenBit = false, CancellationToken cancellationToken = default)
    {
        byte[] captured = CaptureWrite(write);
        return _lifetime.RunAsync(() => _core.ReadCountedAsync(address, captured, rateHz, tenBit, cancellationToken), cancellationToken);
    }

    public Task<I2cOperationResult> ProbeWriteAsync(int address, uint? rateHz = null, CancellationToken cancellationToken = default) =>
        _lifetime.RunAsync(() => _core.ProbeWriteAsync(address, rateHz, cancellationToken), cancellationToken);

    public Task<I2cOperationResult> ProbeReadAsync(int address, uint? rateHz = null, CancellationToken cancellationToken = default) =>
        _lifetime.RunAsync(() => _core.ProbeReadAsync(address, rateHz, cancellationToken), cancellationToken);

    /// <summary>Retry a failed INFO check without repeating the committed command.</summary>
    public Task RetryInfoCheckAsync(CancellationToken cancellationToken = default) =>
        _lifetime.RunAsync(() => _core.RetryInfoCheckAsync(cancellationToken), cancellationToken);

    private static ChannelControlResult Convert(TrackedChannelResult<ControlResult> result) =>
        new(result.Result, result.InfoError);

    private static byte[] CaptureWrite(ReadOnlyMemory<byte> write)
    {
        if (write.Length > 1022 - 10)
            throw new ArgumentOutOfRangeException(nameof(write), "I2C write exceeds the maximum OHBP message size");
        return write.ToArray();
    }

    /// <summary>Wait for this handle's admitted calls, then prevent further calls through it.</summary>
    public void Dispose() => _lifetime.Dispose();
}
