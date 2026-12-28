// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Collections.ObjectModel;
using System.Security.Cryptography;
using OpenHidBus.Protocol;
using OpenHidBus.Protocol.V1;
using DeviceIdentity = OpenHidBus.Protocol.V1.DeviceIdentity;
using I2cInfo = OpenHidBus.Protocol.V1.I2cInfo;
using SpiInfo = OpenHidBus.Protocol.V1.SpiInfo;

namespace OpenHidBus.Host;

public enum SystemResetStatus : byte { Ready = 0, Rebooting = 1 }

public sealed class SessionChangedException(string message) : IOException(message);

public sealed record UnavailableChannel(int Channel, string Reason);

/// <summary>Feature snapshots collected sequentially, not one atomic adapter snapshot.</summary>
public sealed record AdapterInformation(
    DeviceIdentity Identity,
    IReadOnlyList<I2cInfo> I2cChannels,
    IReadOnlyList<SpiInfo> SpiChannels,
    IReadOnlyList<UnavailableChannel> UnavailableI2c,
    IReadOnlyList<UnavailableChannel> UnavailableSpi,
    SystemResetStatus ResetStatus);

/// <summary>A v1 host session with optional explicitly unverified channel I/O.</summary>
public sealed class HostSession : IDisposable
{
    private readonly IFeatureReportReader _reader;
    private readonly object _gate = new();
    private bool _closed;
    private bool _invalidated;
    private TrackedChannelSession? _channelStream;

    internal event Action<Exception>? Unavailable;

    private HostSession(IFeatureReportReader reader, DeviceIdentity identity)
    {
        _reader = reader;
        Identity = identity;
    }

    public DeviceIdentity Identity { get; }

    /// <summary>
    /// Enable channel I/O with explicitly unverified earlier traffic. Responses,
    /// including successful-looking ones, may be stale. No reset is performed.
    /// The caller must prevent competing access to the interface.
    /// </summary>
    public void EnableUnverifiedBusIo()
    {
        lock (_gate)
        {
            EnsureOpen();
            if (_channelStream is not null)
                throw new InvalidOperationException("Channel I/O is already enabled");
            if (_reader is not IHostBackend backend)
                throw new NotSupportedException("This backend does not provide tracked channel I/O");
            backend.ValidateUsbInterface();
            AdapterInformation information = ReadInformation();
            if (information.ResetStatus != SystemResetStatus.Ready)
                throw new InvalidOperationException("Adapter is rebooting");
            var channels = new List<(byte ReportId, int MaxMessageSize)>();
            foreach (var channel in information.I2cChannels)
                channels.Add((Identity.I2cDataReportId(channel.Channel), channel.MaxMessageSize));
            foreach (var channel in information.SpiChannels)
                channels.Add((Identity.SpiDataReportId(channel.Channel), channel.MaxMessageSize));
            if (channels.Count == 0)
                throw new InvalidOperationException("No valid channel INFO is available");
            var sequences = channels.ToDictionary(channel => channel.ReportId,
                _ => (ushort)RandomNumberGenerator.GetInt32(1, ushort.MaxValue + 1));
            try { _channelStream = new TrackedChannelSession(new HostBackendAdapter(backend), channels, sequences); }
            catch (Exception error)
            {
                _closed = true;
                try { _reader.Dispose(); }
                catch (Exception cleanup) { throw new AggregateException("Channel open and cleanup failed", error, cleanup); }
                throw;
            }
        }
    }

    /// <summary>Open an I²C handle sharing this session's channel state.</summary>
    public I2cChannel I2c(int channel)
    {
        lock (_gate)
        {
            EnsureOpen();
            var stream = _channelStream ?? throw new InvalidOperationException("Channel I/O is not enabled");
            return new I2cChannel(stream.I2c(this, channel, false, TimeSpan.Zero), this, channel);
        }
    }

    /// <summary>
    /// Open an SPI handle using a trusted board-wide polarity mask. The caller
    /// must explicitly declare that the channel has no external selects.
    /// </summary>
    public SpiChannel Spi(int channel, byte boardPolarityMask, bool noExternalSelects)
    {
        lock (_gate)
        {
            EnsureOpen();
            var stream = _channelStream ?? throw new InvalidOperationException("Channel I/O is not enabled");
            return new SpiChannel(stream.Spi(this, channel, false, TimeSpan.Zero,
                boardPolarityMask, noExternalSelects), this, channel);
        }
    }

    /// <summary>
    /// Takes ownership of the reader, including on failure. The caller must prevent competing access.
    /// This read-only open does not prove that earlier requests or responses are absent.
    /// </summary>
    public static HostSession Open(IFeatureReportReader reader)
    {
        ArgumentNullException.ThrowIfNull(reader);
        try
        {
            var identity = DeviceIdentity.Parse(reader.ReadFeatureReport(0x01));
            reader.ValidateDeclaredReports(identity);
            var session = new HostSession(reader, identity);
            session.ReadInformation();
            return session;
        }
        catch (Exception error)
        {
            try { reader.Dispose(); }
            catch (Exception cleanup) { throw new AggregateException("Open and cleanup failed", error, cleanup); }
            throw;
        }
    }

    public AdapterInformation ReadInformation()
    {
        lock (_gate)
        {
            EnsureOpen();
            var identity = DeviceIdentity.Parse(_reader.ReadFeatureReport(0x01));
            EnsureSession(identity.SessionId);
            _reader.ValidateDeclaredReports(identity);
            var i2c = new List<I2cInfo>();
            var spi = new List<SpiInfo>();
            var badI2c = new List<UnavailableChannel>();
            var badSpi = new List<UnavailableChannel>();
            for (int channel = 0; channel < identity.I2cCount; channel++)
            {
                I2cInfo info;
                try { info = ReadI2cInfoCore(identity, channel); }
                catch (OhbpFormatException error)
                {
                    badI2c.Add(new UnavailableChannel(channel, error.Message));
                    continue;
                }
                i2c.Add(info);
            }
            for (int channel = 0; channel < identity.SpiCount; channel++)
            {
                SpiInfo info;
                try { info = ReadSpiInfoCore(identity, channel); }
                catch (OhbpFormatException error)
                {
                    badSpi.Add(new UnavailableChannel(channel, error.Message));
                    continue;
                }
                spi.Add(info);
            }
            SystemResetStatus status = ReadStatus();
            return new AdapterInformation(identity, ReadOnly(i2c), ReadOnly(spi),
                ReadOnly(badI2c), ReadOnly(badSpi), status);
        }
    }

    /// <summary>Read one fresh I²C INFO snapshot from this adapter session.</summary>
    public I2cInfo ReadI2cInfo(int channel)
    {
        lock (_gate)
        {
            EnsureOpen();
            return ReadI2cInfoCore(Identity, channel);
        }
    }

    /// <summary>Read one fresh SPI INFO snapshot from this adapter session.</summary>
    public SpiInfo ReadSpiInfo(int channel)
    {
        lock (_gate)
        {
            EnsureOpen();
            return ReadSpiInfoCore(Identity, channel);
        }
    }

    private I2cInfo ReadI2cInfoCore(DeviceIdentity identity, int channel)
    {
        var info = I2cInfo.Parse(_reader.ReadFeatureReport(identity.I2cInfoReportId(channel)), channel);
        EnsureSession(info.SessionId);
        return info;
    }

    private SpiInfo ReadSpiInfoCore(DeviceIdentity identity, int channel)
    {
        var info = SpiInfo.Parse(_reader.ReadFeatureReport(identity.SpiInfoReportId(channel)), channel);
        EnsureSession(info.SessionId);
        return info;
    }

    public SystemResetStatus ReadSystemStatus()
    {
        lock (_gate)
        {
            EnsureOpen();
            return ReadStatus();
        }
    }

    private SystemResetStatus ReadStatus()
    {
        byte[] report = _reader.ReadFeatureReport(0x02);
        if (report.Length != 64 || report[0] != 0x02 || report[1] > 1
            || report.AsSpan(2).IndexOfAnyExcept((byte)0) >= 0)
            throw new OhbpFormatException("Invalid System Reset status report");
        return (SystemResetStatus)report[1];
    }

    private void EnsureSession(ushort sessionId)
    {
        if (sessionId != Identity.SessionId)
        {
            _invalidated = true;
            var error = new SessionChangedException("Adapter session changed; rediscovery is required");
            Unavailable?.Invoke(error);
            throw error;
        }
    }

    internal void EnsureAvailable()
    {
        lock (_gate) { EnsureOpen(); }
    }

    private void EnsureOpen()
    {
        ObjectDisposedException.ThrowIf(_closed, this);
        if (_invalidated)
            throw new InvalidOperationException("Session was invalidated; rediscovery is required");
    }

    private static ReadOnlyCollection<T> ReadOnly<T>(List<T> items) => items.AsReadOnly();

    public void Dispose()
    {
        lock (_gate)
        {
            if (_closed) return;
            _closed = true;
            Unavailable?.Invoke(new ObjectDisposedException(nameof(HostSession)));
            try { _channelStream?.Dispose(); }
            catch (Exception error)
            {
                try { _reader.Dispose(); }
                catch (Exception cleanup) { throw new AggregateException("Channel and backend cleanup failed", error, cleanup); }
                throw;
            }
            _reader.Dispose();
        }
    }
}
