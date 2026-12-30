// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Device.Gpio;
using System.Device.Spi;

namespace OpenHidBus.Host;

/// <summary>Failure after a System.Device SPI operation returned a known channel result.</summary>
public sealed class OpenHidBusSpiException : IOException
{
    internal OpenHidBusSpiException(string message, SpiOperationResult result)
        : base(message, result.InfoError) => Result = result;

    /// <summary>The known preparation/exchange result and its INFO-check outcome.</summary>
    public SpiOperationResult Result { get; }
}

/// <summary>Opens the conservative System.Device SPI subset over an explicit host session.</summary>
public static class OpenHidBusSpi
{
    /// <summary>
    /// Opens a System.Device SPI device using the supplied trusted board-wide
    /// chip-select polarity mask.
    /// </summary>
    /// <param name="session">An open host session with bus I/O already enabled.</param>
    /// <param name="settings">The connection settings to snapshot for this device.</param>
    /// <param name="safety">
    /// Reusable trusted board assertion; retain it across sessions and pass the
    /// same instance until a caller-directed safe recovery is confirmed.
    /// </param>
    public static OpenHidBusSpiDevice Open(HostSession session, SpiConnectionSettings settings,
        OpenHidBusSpiSafety safety)
    {
        ArgumentNullException.ThrowIfNull(session);
        SpiExternalSelectCallbackScope.ThrowIfReentrant(session);
        ArgumentNullException.ThrowIfNull(settings);
        ArgumentNullException.ThrowIfNull(safety);
        safety.EnsureAvailable();
        if (settings.BusId < 0) throw new ArgumentOutOfRangeException(nameof(settings), "BusId must be nonnegative");
        if (settings.ChipSelectLine is < 0 or > 7)
            throw new ArgumentOutOfRangeException(nameof(settings), "ChipSelectLine must be in 0..7");
        if (settings.ClockFrequency <= 0)
            throw new ArgumentOutOfRangeException(nameof(settings), "ClockFrequency must be positive");
        if (settings.DataBitLength != 8)
            throw new NotSupportedException("System.Device SPI supports only eight-bit words");
        if (settings.Mode is < SpiMode.Mode0 or > SpiMode.Mode3)
            throw new ArgumentOutOfRangeException(nameof(settings), "Unknown SPI mode");
        if (settings.DataFlow is not (DataFlow.MsbFirst or DataFlow.LsbFirst))
            throw new ArgumentOutOfRangeException(nameof(settings), "Unknown SPI bit order");
        if (settings.ChipSelectLineActiveState != PinValue.Low
            && settings.ChipSelectLineActiveState != PinValue.High)
            throw new ArgumentOutOfRangeException(nameof(settings), "Unknown chip-select active state");

        SpiConnectionSettings snapshot = CloneSettings(settings);
        bool activeHigh = snapshot.ChipSelectLineActiveState == PinValue.High;
        bool trustedActiveHigh = (safety.TrustedBoardPolarityMask & (1 << snapshot.ChipSelectLine)) != 0;
        if (activeHigh != trustedActiveHigh)
            throw new ArgumentException("Chip-select active state conflicts with the trusted board mask", nameof(settings));

        SpiChannel channel = session.Spi(snapshot.BusId, safety.TrustedBoardPolarityMask, safety.NoExternalSelects);
        try { channel.RegisterSystemDeviceSafety(safety); }
        catch
        {
            channel.Dispose();
            throw;
        }
        return new OpenHidBusSpiDevice(channel, snapshot);
    }

    internal static SpiConnectionSettings CloneSettings(SpiConnectionSettings source)
    {
        var clone = new SpiConnectionSettings(source.BusId, source.ChipSelectLine)
        {
            ChipSelectLineActiveState = source.ChipSelectLineActiveState,
            ClockFrequency = source.ClockFrequency,
            DataBitLength = source.DataBitLength,
            DataFlow = source.DataFlow,
            Mode = source.Mode
        };
        return clone;
    }

}

/// <summary>System.Device SPI device with a diagnostic for its last confirmed bus rate.</summary>
public sealed class OpenHidBusSpiDevice : SpiDevice
{
    private readonly SpiChannel _channel;
    private readonly SpiConnectionSettings _settings;
    private readonly object _operationGate = new();
    private long _actualClockHz = -1;
    private int _disposed;

    internal OpenHidBusSpiDevice(SpiChannel channel, SpiConnectionSettings settings)
    {
        _channel = channel;
        _settings = settings;
    }

    public override SpiConnectionSettings ConnectionSettings => OpenHidBusSpi.CloneSettings(_settings);

    /// <summary>The most recently confirmed committed channel rate, or null until confirmed.</summary>
    public uint? ActualClockFrequencyHz
    {
        get
        {
            long value = Interlocked.Read(ref _actualClockHz);
            return value < 0 ? null : checked((uint)value);
        }
    }

    public override void Read(Span<byte> buffer)
    {
        ThrowIfDisposed();
        RequireNonEmpty(buffer.Length, nameof(buffer));
        SpiOperationResult result = Exchange([], buffer.Length, halfDuplex: true);
        result.Exchange!.ReadData.CopyTo(buffer);
    }

    public override void Write(ReadOnlySpan<byte> buffer)
    {
        ThrowIfDisposed();
        RequireNonEmpty(buffer.Length, nameof(buffer));
        _ = Exchange(buffer.ToArray(), 0, halfDuplex: true);
    }

    public override void TransferFullDuplex(ReadOnlySpan<byte> writeBuffer, Span<byte> readBuffer)
    {
        ThrowIfDisposed();
        RequireNonEmpty(writeBuffer.Length, nameof(writeBuffer));
        RequireNonEmpty(readBuffer.Length, nameof(readBuffer));
        if (writeBuffer.Length != readBuffer.Length)
            throw new ArgumentException("System.Device SPI full-duplex buffers must have equal lengths");
        SpiOperationResult result = Exchange(writeBuffer.ToArray(), readBuffer.Length, halfDuplex: false);
        result.Exchange!.ReadData.CopyTo(readBuffer);
    }

    private SpiOperationResult Exchange(byte[] write, int readLength, bool halfDuplex)
    {
        _channel.ThrowIfCallbackReentrant();
        lock (_operationGate)
        {
            var request = new SpiOperationRequest(
                Configuration: null,
                ClockCeilingHz: checked((uint)_settings.ClockFrequency),
                ChipSelect: _settings.ChipSelectLine,
                Mode: (int)_settings.Mode,
                LsbFirst: _settings.DataFlow == DataFlow.LsbFirst,
                CsHigh: _settings.ChipSelectLineActiveState == PinValue.High,
                HalfDuplex: halfDuplex,
                Fill: 0);

            SpiOperationResult result;
            try
            {
                result = _channel.ExchangeSystemDeviceAsync(request, write, readLength)
                    .GetAwaiter().GetResult();
            }
            catch
            {
                Interlocked.Exchange(ref _actualClockHz, -1);
                throw;
            }

            Interlocked.Exchange(ref _actualClockHz, result.ConfirmedClockHz is uint rate ? rate : -1);
            if (result.InfoError is not null)
                throw new OpenHidBusSpiException("SPI INFO verification failed; operation result is preserved", result);
            if (result.Configuration is { Status: not 0 } configuration)
                throw new OpenHidBusSpiException(
                    $"SPI configuration failed with OHBP status 0x{configuration.Status:x2}", result);
            if (result.Clock is { Status: not 0 } clock)
                throw new OpenHidBusSpiException(
                    $"SPI clock preparation failed with OHBP status 0x{clock.Status:x2}", result);
            if (result.Exchange is not { } exchange)
                throw new OpenHidBusSpiException("SPI exchange was not submitted", result);
            if (exchange.Status != 0)
                throw new OpenHidBusSpiException($"SPI exchange failed with OHBP status 0x{exchange.Status:x2}", result);
            return result;
        }
    }

    private void ThrowIfDisposed() => ObjectDisposedException.ThrowIf(Volatile.Read(ref _disposed) != 0, this);

    protected override void Dispose(bool disposing)
    {
        if (disposing) _channel.ThrowIfCallbackReentrant();
        if (disposing && Interlocked.Exchange(ref _disposed, 1) == 0)
            _channel.Dispose();
        base.Dispose(disposing);
    }

    private static void RequireNonEmpty(int length, string parameterName)
    {
        if (length == 0) throw new ArgumentException("Empty SPI operations are not supported", parameterName);
    }
}
