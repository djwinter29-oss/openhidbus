// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Device.I2c;

namespace OpenHidBus.Host;

/// <summary>Failure after a channel returned a known I²C operation result.</summary>
public sealed class OpenHidBusI2cException : IOException
{
    internal OpenHidBusI2cException(string message, I2cOperationResult result)
        : base(message, result.InfoError) => Result = result;

    /// <summary>Preserved peer result, preparation and any INFO-check failure.</summary>
    public I2cOperationResult Result { get; }
}

/// <summary>Creates a System.Device I²C device over an explicitly opened host session.</summary>
public static class OpenHidBusI2c
{
    /// <summary>
    /// Opens a seven-bit System.Device I²C device on the channel selected by
    /// <see cref="I2cConnectionSettings.BusId"/>.
    /// </summary>
    /// <remarks>
    /// The session must already have bus I/O enabled. This adapter owns only
    /// its channel handle; the caller retains ownership of <paramref name="session"/>.
    /// </remarks>
    public static I2cDevice Open(HostSession session, I2cConnectionSettings settings, uint frequencyHz)
    {
        ArgumentNullException.ThrowIfNull(session);
        ArgumentNullException.ThrowIfNull(settings);
        if (settings.BusId < 0) throw new ArgumentOutOfRangeException(nameof(settings), "BusId must be nonnegative");
        if (settings.DeviceAddress is < 0x08 or > 0x77)
            throw new ArgumentOutOfRangeException(nameof(settings), "DeviceAddress must be a non-reserved seven-bit address");
        if (frequencyHz is 0 or > 1_000_000)
            throw new ArgumentOutOfRangeException(nameof(frequencyHz));

        I2cConnectionSettings snapshot = new(settings.BusId, settings.DeviceAddress);
        I2cChannel channel = session.I2c(snapshot.BusId);
        return new Device(channel, snapshot, frequencyHz);
    }

    private sealed class Device(I2cChannel channel, I2cConnectionSettings settings, uint frequencyHz) : I2cDevice
    {
        private readonly I2cChannel _channel = channel;
        private readonly I2cConnectionSettings _settings = settings;
        private readonly uint _frequencyHz = frequencyHz;
        private int _disposed;

        public override I2cConnectionSettings ConnectionSettings =>
            new(_settings.BusId, _settings.DeviceAddress);

        public override void Read(Span<byte> buffer)
        {
            ThrowIfDisposed();
            RequireNonEmpty(buffer.Length, nameof(buffer));
            I2cOperationResult result = Transfer([], buffer.Length);
            result.Transfer!.ReadData.CopyTo(buffer);
        }

        public override void Write(ReadOnlySpan<byte> buffer)
        {
            ThrowIfDisposed();
            RequireNonEmpty(buffer.Length, nameof(buffer));
            _ = Transfer(buffer.ToArray(), 0);
        }

        public override void WriteRead(ReadOnlySpan<byte> writeBuffer, Span<byte> readBuffer)
        {
            ThrowIfDisposed();
            RequireNonEmpty(writeBuffer.Length, nameof(writeBuffer));
            RequireNonEmpty(readBuffer.Length, nameof(readBuffer));
            I2cOperationResult result = Transfer(writeBuffer.ToArray(), readBuffer.Length);
            result.Transfer!.ReadData.CopyTo(readBuffer);
        }

        private I2cOperationResult Transfer(byte[] write, int readLength)
        {
            I2cOperationResult result = _channel
                .TransferAsync(_settings.DeviceAddress, write, readLength, _frequencyHz)
                .GetAwaiter().GetResult();

            if (result.InfoError is not null)
                throw new OpenHidBusI2cException("I²C INFO verification failed after a known operation result", result);
            if (result.ClockPreparation is { Status: not 0 } clock)
                throw new OpenHidBusI2cException($"I²C clock preparation failed with OHBP status 0x{clock.Status:x2}", result);
            if (result.Transfer is not { } transfer)
                throw new OpenHidBusI2cException("I²C transfer was not submitted", result);
            if (transfer.Status != 0)
                throw new OpenHidBusI2cException($"I²C transfer failed with OHBP status 0x{transfer.Status:x2}", result);
            return result;
        }

        private void ThrowIfDisposed() => ObjectDisposedException.ThrowIf(Volatile.Read(ref _disposed) != 0, this);

        protected override void Dispose(bool disposing)
        {
            if (disposing && Interlocked.Exchange(ref _disposed, 1) == 0)
                _channel.Dispose();
            base.Dispose(disposing);
        }

        private static void RequireNonEmpty(int length, string parameterName)
        {
            if (length == 0) throw new ArgumentException("Empty I²C phases are not supported", parameterName);
        }
    }
}
