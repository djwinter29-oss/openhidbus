// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Collections.ObjectModel;
using System.Security.Cryptography;
using OpenHidBus.Protocol;

namespace OpenHidBus.Host;

public enum SystemResetStatus : byte { Ready = 0, Rebooting = 1 }

public sealed class SessionChangedException(string message) : IOException(message);

public sealed record UnavailableChannel(int Channel, string Reason);

/// <summary>Caller assertions required before an adapter-wide System Reset.</summary>
/// <param name="NoPriorResetCanArrive">No earlier System Reset write can still arrive.</param>
/// <param name="BoardWideResetSafe">
/// Board-specific safety covers every affected channel, including unopened SPI
/// channels and their external-select owners.
/// </param>
public sealed record SystemResetAuthorization(bool NoPriorResetCanArrive, bool BoardWideResetSafe);

/// <summary>
/// Result of one System Reset write. A completed write confirms acceptance,
/// not completion; the session that issued it is closed either way.
/// </summary>
public sealed class SystemResetOutcome
{
    private readonly object _gate = new();
    private bool _used;

    internal SystemResetOutcome(DeviceIdentity priorIdentity, Exception? error, long? disconnectedAt,
        Exception? detachError)
    {
        PriorIdentity = priorIdentity;
        AcceptanceError = error;
        DisconnectedAt = disconnectedAt;
        DetachError = detachError;
    }

    /// <summary>Identity of the session that issued the write.</summary>
    public DeviceIdentity PriorIdentity { get; }

    /// <summary>True when the write's status stage completed.</summary>
    public bool Accepted => AcceptanceError is null;

    /// <summary>Why acceptance is unknown. Do not repeat the write automatically.</summary>
    public Exception? AcceptanceError { get; }

    /// <summary>True when the backend observed removal of the old HID interface.</summary>
    public bool DisconnectObserved => DisconnectedAt is not null;

    /// <summary>A failure while waiting for removal, reported separately.</summary>
    public Exception? DetachError { get; }

    internal long? DisconnectedAt { get; }

    internal void Claim()
    {
        lock (_gate)
        {
            if (_used) throw new InvalidOperationException("Restart evidence was already used");
            _used = true;
        }
    }
}

/// <summary>Feature snapshots collected sequentially, not one atomic adapter snapshot.</summary>
public sealed record AdapterInformation(
    DeviceIdentity Identity,
    IReadOnlyList<I2cInfo> I2cChannels,
    IReadOnlyList<SpiInfo> SpiChannels,
    IReadOnlyList<UnavailableChannel> UnavailableI2c,
    IReadOnlyList<UnavailableChannel> UnavailableSpi,
    SystemResetStatus ResetStatus);

/// <summary>A host session with optional explicitly unverified channel I/O.</summary>
public sealed class HostSession : IDisposable
{
    private readonly record struct DiscoveryDeadline(TimeProvider Clock, long Started)
    {
        internal TimeSpan Remaining => TimeSpan.FromSeconds(10) - Clock.GetElapsedTime(Started);
        internal bool Expired => Remaining <= TimeSpan.Zero;
    }

    private static readonly TimeSpan DefaultManagementLimit = TimeSpan.FromSeconds(3);

    private readonly IFeatureReportReader _reader;
    private readonly ManagementWorker _worker;
    private readonly TimeSpan _managementLimit;
    private readonly CooperativeOwnership? _ownership;
    private readonly long _openedAt;
    private readonly object _gate = new();
    private bool _closed;
    private bool _resetOwned;
    private bool _trustedHistory;
    private SystemResetOutcome? _verifiedResetOutcome;
    private IUsbMetadataInspector? _usbMetadataInspector;
    private bool _acceptUnavailableUsbMetadata;
    private UsbMetadataObservation? _lastUsbMetadata;

    internal ISessionClock Clock { get; set; } = SystemSessionClock.Instance;
    private bool _invalidated;
    private bool _rebootObserved;
    private readonly bool[] _readyClockObserved = new bool[32];
    private readonly (uint? Clock, long Revision)[] _spiClockObservations = new (uint?, long)[16];
    private TrackedChannelSession? _channelStream;

    internal event Action<Exception>? Unavailable;

    private HostSession(IFeatureReportReader reader, ManagementWorker worker, TimeSpan managementLimit,
        long openedAt, DeviceIdentity identity, CooperativeOwnership? ownership)
    {
        _reader = reader;
        _worker = worker;
        _ownership = ownership;
        _managementLimit = managementLimit;
        _openedAt = openedAt;
        Identity = identity;
    }

    public DeviceIdentity Identity { get; }

    /// <summary>The last accepted inspection result, or null before inspection or after a failure.</summary>
    public UsbMetadataObservation? LastUsbMetadata
    {
        get { lock (_gate) { EnsureOpen(); return _lastUsbMetadata; } }
    }

    /// <summary>
    /// Enable read-only USB metadata inspection before channel I/O. Unavailable
    /// evidence requires explicit acceptance; ambiguous or invalid evidence is
    /// always rejected. The inspector remains enabled after a failed inspection.
    /// </summary>
    public UsbMetadataObservation EnableUsbMetadataInspection(
        IUsbMetadataInspector inspector, bool acceptUnavailable)
    {
        ArgumentNullException.ThrowIfNull(inspector);
        lock (_gate)
        {
            EnsureAvailable();
            if (_channelStream is not null)
                throw new InvalidOperationException("USB metadata inspection must be enabled before channel I/O");
            if (_usbMetadataInspector is not null)
                throw new InvalidOperationException("USB metadata inspection is already enabled");
            _acceptUnavailableUsbMetadata = acceptUnavailable;
            Volatile.Write(ref _usbMetadataInspector, inspector);
            return InspectUsbMetadata();
        }
    }

    internal void RevalidateUsbMetadata()
    {
        if (Volatile.Read(ref _usbMetadataInspector) is null) return;
        lock (_gate)
        {
            EnsureAvailable();
            if (_usbMetadataInspector is not null) _ = InspectUsbMetadata();
        }
    }

    private UsbMetadataObservation InspectUsbMetadata()
    {
        IUsbMetadataInspector inspector = _usbMetadataInspector
            ?? throw new InvalidOperationException("USB metadata inspection is not enabled");
        _lastUsbMetadata = null;
        UsbMetadataObservation observation = _worker.Invoke(() => inspector.Inspect(_reader), _managementLimit);
        UsbMetadataObservation validated = UsbMetadataValidation.Check(observation, _acceptUnavailableUsbMetadata);
        _lastUsbMetadata = validated;
        return validated;
    }

    internal void WithVerifiedResetHistory(SystemResetOutcome outcome, Action action)
    {
        lock (_gate)
        {
            if (_closed || _invalidated || _rebootObserved || !_trustedHistory || _channelStream is null
                || !ReferenceEquals(_verifiedResetOutcome, outcome))
                throw new InvalidOperationException("Safe SPI recovery requires the verified returning session for this reset");
            _channelStream.WithHealthyAdmission(action);
        }
    }

    /// <summary>
    /// Enable channel I/O with explicitly unverified earlier traffic. Responses,
    /// including successful-looking ones, may be stale. No reset is performed.
    /// The caller must prevent competing access to the interface.
    /// </summary>
    public void EnableUnverifiedBusIo() => EnableBusIo(trusted: false, verify: null);

    /// <summary>
    /// Enable channel I/O with verified fresh history after a System Reset.
    /// Requires an accepted write, observed removal of the old interface, a
    /// session opened afterwards whose identity matches apart from a changed
    /// session ID, Ready status and every valid channel in its initial
    /// clock-not-set state. Missing or contradicted evidence is rejected; the
    /// policy is never silently downgraded. Identity is not authenticated.
    /// </summary>
    public void EnableBusIoAfterSystemReset(SystemResetOutcome outcome)
    {
        ArgumentNullException.ThrowIfNull(outcome);
        if (!outcome.Accepted)
            throw new InvalidOperationException("Reset acceptance is unknown; restart cannot be confirmed");
        if (outcome.DisconnectedAt is not long disconnected)
            throw new InvalidOperationException("Removal of the old interface was not observed; old Output is not excluded");
        if (_openedAt <= disconnected)
            throw new InvalidOperationException("Session was opened before the old interface was removed");
        var prior = outcome.PriorIdentity;
        if (Identity with { SessionId = prior.SessionId } != prior)
            throw new InvalidOperationException("Returning adapter identity does not match the reset adapter");
        if (Identity.SessionId == prior.SessionId)
            throw new InvalidOperationException("Session ID did not change; restart is not confirmed");
        EnableBusIo(trusted: true, verify: information =>
        {
            if (information.I2cChannels.Any(channel => channel.State != 3)
                || information.SpiChannels.Any(channel => channel.State != 3))
                throw new InvalidOperationException("Channel state contradicts a fresh restart");
            outcome.Claim();
            _verifiedResetOutcome = outcome;
        });
    }

    private void EnableBusIo(bool trusted, Action<AdapterInformation>? verify)
    {
        lock (_gate)
        {
            EnsureAvailable();
            if (_channelStream is not null)
                throw new InvalidOperationException("Channel I/O is already enabled");
            if (_reader is not IHostBackend backend)
                throw new NotSupportedException("This backend does not provide tracked channel I/O");
            if (_usbMetadataInspector is not null) _ = InspectUsbMetadata();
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
            verify?.Invoke(information);
            var sequences = channels.ToDictionary(channel => channel.ReportId,
                _ => (ushort)RandomNumberGenerator.GetInt32(1, ushort.MaxValue + 1));
            var unavailable = information.UnavailableI2c.Select(channel => Identity.I2cDataReportId(channel.Channel))
                .Concat(information.UnavailableSpi.Select(channel => Identity.SpiDataReportId(channel.Channel)));
            try
            {
                _channelStream = new TrackedChannelSession(new HostBackendAdapter(backend),
                    channels, sequences, unavailable, Clock);
                _trustedHistory = trusted;
            }
            catch (Exception error)
            {
                _closed = true;
                try { CloseReader(); }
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
            EnsureAvailable();
            var stream = _channelStream ?? throw new InvalidOperationException("Channel I/O is not enabled");
            return new I2cChannel(stream.I2c(this, channel, _trustedHistory, TimeSpan.Zero), this, channel);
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
            EnsureAvailable();
            var stream = _channelStream ?? throw new InvalidOperationException("Channel I/O is not enabled");
            return new SpiChannel(stream.Spi(this, channel, _trustedHistory, TimeSpan.Zero,
                boardPolarityMask, noExternalSelects), this, channel);
        }
    }

    /// <summary>
    /// Takes ownership of the reader, including on failure. The caller must prevent competing access.
    /// This read-only open does not prove that earlier requests or responses are absent.
    /// </summary>
    public static HostSession Open(IFeatureReportReader reader) =>
        Open(reader, TimeProvider.System, DefaultManagementLimit);

    /// <summary>
    /// Open with an already acquired cooperative guard. Acquire the guard
    /// before opening the reader. The guard remains attached until backend
    /// disposal, including when a management call outlives its deadline.
    /// </summary>
    public static HostSession Open(IFeatureReportReader reader, CooperativeOwnership ownership)
    {
        ArgumentNullException.ThrowIfNull(reader);
        ArgumentNullException.ThrowIfNull(ownership);
        try { ownership.Attach(); }
        catch (Exception error)
        {
            try { reader.Dispose(); }
            catch (Exception cleanup) { throw new AggregateException("Ownership attachment and reader cleanup failed", error, cleanup); }
            throw;
        }
        return OpenAttached(reader, ownership);
    }

    internal static HostSession OpenAttached(IFeatureReportReader reader, CooperativeOwnership ownership) =>
        Open(reader, TimeProvider.System, DefaultManagementLimit, ownership);

    internal static HostSession Open(IFeatureReportReader reader, TimeProvider clock) =>
        Open(reader, clock, DefaultManagementLimit);

    /// <remarks>
    /// Each Feature call runs on one reserved worker with an independent
    /// deadline. A late call is retained with its handle; the reader is
    /// disposed only after it returns.
    /// </remarks>
    internal static HostSession Open(IFeatureReportReader reader, TimeProvider clock, TimeSpan managementLimit) =>
        Open(reader, clock, managementLimit, null);

    private static HostSession Open(IFeatureReportReader reader, TimeProvider clock, TimeSpan managementLimit,
        CooperativeOwnership? ownership)
    {
        ArgumentNullException.ThrowIfNull(reader);
        ArgumentOutOfRangeException.ThrowIfLessThanOrEqual(managementLimit, TimeSpan.Zero);
        long openedAt = System.Diagnostics.Stopwatch.GetTimestamp();
        ManagementWorker? worker = null;
        try
        {
            worker = new ManagementWorker();
            var discovery = new DiscoveryDeadline(clock, clock.GetTimestamp());
            while (true)
            {
                var identity = DeviceIdentity.Parse(ReadFeature(worker, managementLimit, reader, 0x01, discovery));
                reader.ValidateDeclaredReports(identity);
                CheckDiscoveryDeadline(discovery);
                var session = new HostSession(reader, worker, managementLimit, openedAt, identity, ownership);
                try
                {
                    session.ReadInformation(discovery);
                    return session;
                }
                catch (SessionChangedException)
                {
                    CheckDiscoveryDeadline(discovery);
                    Thread.Sleep(TimeSpan.FromMilliseconds(10));
                }
            }
        }
        catch (Exception error)
        {
            try
            {
                if (worker is null) CloseOwnedReader(reader, ownership);
                else worker.Close(() => CloseOwnedReader(reader, ownership));
            }
            catch (Exception cleanup) { throw new AggregateException("Open and cleanup failed", error, cleanup); }
            throw;
        }
    }

    public AdapterInformation ReadInformation() => ReadInformation(null);

    private AdapterInformation ReadInformation(DiscoveryDeadline? discovery)
    {
        lock (_gate)
        {
            EnsureOpen();
            var identity = DeviceIdentity.Parse(ReadFeature(_reader, 0x01, discovery));
            EnsureSession(identity.SessionId);
            if (identity.I2cCount != Identity.I2cCount || identity.SpiCount != Identity.SpiCount)
                throw InvalidateSession("Adapter channel declarations changed; rediscovery is required");
            CheckDiscoveryDeadline(discovery);
            _reader.ValidateDeclaredReports(identity);
            CheckDiscoveryDeadline(discovery);
            var i2c = new List<I2cInfo>();
            var spi = new List<SpiInfo>();
            var badI2c = new List<UnavailableChannel>();
            var badSpi = new List<UnavailableChannel>();
            for (int channel = 0; channel < identity.I2cCount; channel++)
            {
                I2cInfo info;
                try { info = ReadI2cInfoCore(identity, channel, discovery); }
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
                try { info = ReadSpiInfoCore(identity, channel, discovery); }
                catch (OhbpFormatException error)
                {
                    badSpi.Add(new UnavailableChannel(channel, error.Message));
                    continue;
                }
                spi.Add(info);
            }
            SystemResetStatus status = ReadStatus(discovery);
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

    internal SpiInfo ReadSpiInfo(int channel, out long clockRevision)
    {
        lock (_gate)
        {
            EnsureOpen();
            var info = ReadSpiInfoCore(Identity, channel);
            clockRevision = _spiClockObservations[channel].Revision;
            return info;
        }
    }

    private I2cInfo ReadI2cInfoCore(DeviceIdentity identity, int channel, DiscoveryDeadline? discovery = null)
    {
        var info = I2cInfo.Parse(ReadFeature(_reader, identity.I2cInfoReportId(channel), discovery), channel);
        EnsureSession(info.SessionId);
        ObserveClockState(channel, info.State);
        return info;
    }

    private SpiInfo ReadSpiInfoCore(DeviceIdentity identity, int channel, DiscoveryDeadline? discovery = null)
    {
        var info = SpiInfo.Parse(ReadFeature(_reader, identity.SpiInfoReportId(channel), discovery), channel);
        EnsureSession(info.SessionId);
        ObserveClockState(16 + channel, info.State);
        uint? readyClock = info.State == 0 ? info.ClockHz : null;
        ref var observation = ref _spiClockObservations[channel];
        if (observation.Clock != readyClock)
            observation = (readyClock, observation.Revision + 1);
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

    private SystemResetStatus ReadStatus(DiscoveryDeadline? discovery = null)
    {
        byte[] report = ReadFeature(_reader, 0x02, discovery);
        if (report.Length != 64 || report[0] != 0x02 || report[1] > 1
            || report.AsSpan(2).IndexOfAnyExcept((byte)0) >= 0)
            throw new OhbpFormatException("Invalid System Reset status report");
        var status = (SystemResetStatus)report[1];
        if (status == SystemResetStatus.Rebooting && !_rebootObserved)
        {
            _rebootObserved = true;
            Unavailable?.Invoke(new SessionChangedException("Adapter is rebooting; rediscovery is required"));
        }
        return status;
    }

    private void EnsureSession(ushort sessionId)
    {
        if (sessionId != Identity.SessionId)
            throw InvalidateSession("Adapter session changed; rediscovery is required");
    }

    private void ObserveClockState(int channelIndex, byte state)
    {
        if (state == 3 && _readyClockObserved[channelIndex])
            throw InvalidateSession("Adapter clock state unexpectedly changed; rediscovery is required");
        if (state == 0) _readyClockObserved[channelIndex] = true;
    }

    internal SessionChangedException InvalidateSession(string message)
    {
        lock (_gate)
        {
            var error = new SessionChangedException(message);
            _invalidated = true;
            Unavailable?.Invoke(error);
            return error;
        }
    }

    internal void EnsureAvailable()
    {
        lock (_gate)
        {
            EnsureOpen();
            if (_rebootObserved)
                throw new SessionChangedException("Adapter reboot observed; rediscovery is required");
        }
    }

    private byte[] ReadFeature(IFeatureReportReader reader, byte reportId, DiscoveryDeadline? discovery) =>
        ReadFeature(_worker, _managementLimit, reader, reportId, discovery);

    private static byte[] ReadFeature(ManagementWorker worker, TimeSpan limit, IFeatureReportReader reader,
        byte reportId, DiscoveryDeadline? discovery)
    {
        CheckDiscoveryDeadline(discovery);
        if (discovery is { } deadline && deadline.Remaining < limit) limit = deadline.Remaining;
        byte[] report = worker.Invoke(() => reader.ReadFeatureReport(reportId), limit);
        CheckDiscoveryDeadline(discovery);
        return report;
    }

    private static void CheckDiscoveryDeadline(DiscoveryDeadline? discovery)
    {
        if (discovery is { Expired: true })
            throw new TimeoutException("Adapter discovery expired");
    }

    private void EnsureOpen()
    {
        ObjectDisposedException.ThrowIf(_closed, this);
        if (_invalidated)
            throw new InvalidOperationException("Session was invalidated; rediscovery is required");
    }

    private static ReadOnlyCollection<T> ReadOnly<T>(List<T> items) => items.AsReadOnly();

    /// <summary>
    /// Re-read Identity, every channel INFO and System Reset status after an
    /// observed resume. A session change, unexpected clock state or reboot
    /// invalidates the session; any failure leaves Output blocked.
    /// </summary>
    internal void RevalidateAfterResume()
    {
        lock (_gate)
        {
            EnsureAvailable();
            if (ReadInformation().ResetStatus != SystemResetStatus.Ready)
                throw new SessionChangedException("Adapter is rebooting; rediscovery is required");
        }
    }

    /// <summary>
    /// Explicitly request a whole-adapter reboot. Refusals before the write
    /// leave this session open. Once a write is attempted the session is
    /// closed and channel Output stays fenced, even if acceptance is unknown.
    /// The write is never repeated. Outstanding channel work stays completion
    /// unknown. Confirm the returning adapter and exclude old traffic before
    /// channel use; see <see cref="EnableBusIoAfterSystemReset"/>.
    /// </summary>
    public SystemResetOutcome RequestSystemReset(SystemResetAuthorization authorization) =>
        RequestSystemReset(authorization, TimeSpan.FromSeconds(5));

    internal SystemResetOutcome RequestSystemReset(SystemResetAuthorization authorization, TimeSpan detachWait)
    {
        ArgumentNullException.ThrowIfNull(authorization);
        if (!authorization.NoPriorResetCanArrive)
            throw new InvalidOperationException("Earlier System Reset writes have not been excluded");
        if (!authorization.BoardWideResetSafe)
            throw new InvalidOperationException("Board-wide reset safety has not been established");
        lock (_gate)
        {
            EnsureAvailable();
            if (_resetOwned) throw new InvalidOperationException("An adapter reset is already in progress");
            if (_reader is not ISystemResetBackend backend)
                throw new NotSupportedException("This backend cannot write System Reset");
            _resetOwned = true;
            try
            {
                var information = ReadInformation();
                if (information.ResetStatus != SystemResetStatus.Ready)
                    throw new InvalidOperationException("Adapter is already rebooting");
                _channelStream?.BeginResetBarrier();
            }
            catch
            {
                _resetOwned = false;
                throw;
            }
            byte[] report = new byte[64];
            report[0] = 0x02;
            report[1] = 0x01;
            Exception? acceptance = null;
            try { _worker.Invoke(() => backend.WriteSystemReset(report), _managementLimit); }
            catch (Exception error) { acceptance = error; }
            long? disconnected = null;
            Exception? detach = null;
            if (acceptance is null)
            {
                try
                {
                    if (_worker.Invoke(() => backend.WaitForDisconnect(detachWait), detachWait + _managementLimit))
                        disconnected = System.Diagnostics.Stopwatch.GetTimestamp();
                }
                catch (Exception error) { detach = error; }
            }
            _rebootObserved = true;
            _invalidated = true;
            Unavailable?.Invoke(new SessionChangedException("System Reset requested; rediscovery is required"));
            var outcome = new SystemResetOutcome(Identity, acceptance, disconnected, detach);
            try { Dispose(); }
            catch (Exception error) { outcome = new SystemResetOutcome(Identity, acceptance, disconnected,
                detach is null ? error : new AggregateException(detach, error)); }
            return outcome;
        }
    }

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
                try { CloseReader(); }
                catch (Exception cleanup) { throw new AggregateException("Channel and backend cleanup failed", error, cleanup); }
                throw;
            }
            CloseReader();
        }
    }

    private void CloseReader() => _ = _worker.Close(() => CloseOwnedReader(_reader, _ownership));

    private static void CloseOwnedReader(IFeatureReportReader reader, CooperativeOwnership? ownership)
    {
        try { reader.Dispose(); }
        catch (Exception error)
        {
            try { ownership?.Detach(); }
            catch (Exception cleanup) { throw new AggregateException("Backend and ownership cleanup failed", error, cleanup); }
            throw;
        }
        ownership?.Detach();
    }
}
