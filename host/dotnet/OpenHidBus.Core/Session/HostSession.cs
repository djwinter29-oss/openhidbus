// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using System.Security.Cryptography;
using System.Runtime.ExceptionServices;
using OpenHidBus.Protocol;

namespace OpenHidBus.Host;

public enum SystemResetStatus : byte { Ready = 0, Rebooting = 1 }

public sealed class SessionChangedException(string message) : IOException(message);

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
    private readonly IReadOnlyList<SpiExternalSelectOwner.LifecycleAssessment> _ownerAssessments;
    private bool _used;

    internal SystemResetOutcome(DeviceIdentity priorIdentity, Exception? error, long? disconnectedAt,
        Exception? detachError, long? writeObservedAt = null, Task? cleanupCompletion = null,
        Task? lifecycleCompletion = null,
        IReadOnlyList<SpiExternalSelectOwner.LifecycleAssessment>? ownerAssessments = null)
    {
        PriorIdentity = priorIdentity;
        AcceptanceError = error;
        DisconnectedAt = disconnectedAt;
        DetachError = detachError;
        WriteObservedAt = writeObservedAt ?? Environment.TickCount64;
        CleanupCompletion = cleanupCompletion ?? Task.CompletedTask;
        LifecycleCompletion = lifecycleCompletion ?? Task.CompletedTask;
        _ownerAssessments = ownerAssessments ?? [];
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

    /// <summary>Completion of backend cleanup, including any late cleanup failure.</summary>
    public Task CleanupCompletion { get; }

    /// <summary>
    /// Completion of a late write and post-reset owner assessments. A failed
    /// or incomplete settlement assessment leaves the owners quarantined.
    /// </summary>
    public Task LifecycleCompletion { get; }

    /// <summary>
    /// Release failed post-reset assessments after independent evidence covers
    /// every retained owner. Pending session-close notifications still run.
    /// </summary>
    public void ConfirmExternalSelectRecovery(
        IReadOnlyDictionary<SpiExternalSelectOwner, SpiExternalSelectSafetyEvidence> evidence)
    {
        ArgumentNullException.ThrowIfNull(evidence);
        lock (_gate)
        {
            if (!LifecycleCompletion.IsCompleted)
                throw new InvalidOperationException("The reset lifecycle is still pending");
            SpiExternalSelectOwner.WithUnavailableHandoff(() =>
            {
                if (_ownerAssessments.Count == 0 || _ownerAssessments.Any(assessment => assessment.IsDisposed))
                    throw new InvalidOperationException("No retained reset assessments require recovery");
                if (evidence.Count != _ownerAssessments.Count
                    || _ownerAssessments.Any(assessment =>
                        !evidence.TryGetValue(assessment.Owner, out var item) || item is null
                        || !item.SelectionsInactiveAndDisarmed || !item.EarlierWorkAndOutputExcluded
                        || !item.SystemResetSettledAndEarlierWritesExcluded))
                    throw new InvalidOperationException("Independent post-reset safety and settlement evidence is required for every owner");
                for (int i = _ownerAssessments.Count - 1; i >= 0; i--)
                    _ownerAssessments[i].Dispose();
            });
        }
    }

    /// <summary>Time elapsed since the reset write returned or its wait expired.</summary>
    public TimeSpan ElapsedSinceWrite => TimeSpan.FromMilliseconds(
        Math.Max(0, Environment.TickCount64 - WriteObservedAt));

    private long WriteObservedAt { get; }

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

/// <summary>A host session with optional explicitly unverified channel I/O.</summary>
public sealed partial class HostSession : IDisposable
{
    private readonly record struct DiscoveryDeadline(TimeProvider Clock, long Started, long? OuterDeadline)
    {
        internal TimeSpan Remaining
        {
            get
            {
                TimeSpan remaining = TimeSpan.FromSeconds(10) - Clock.GetElapsedTime(Started);
                if (OuterDeadline is long deadline)
                    remaining = TimeSpan.FromTicks(Math.Min(remaining.Ticks,
                        Math.Max(0, deadline - Environment.TickCount64) * TimeSpan.TicksPerMillisecond));
                return remaining;
            }
        }
        internal bool Expired => Remaining <= TimeSpan.Zero;
    }

    private static readonly TimeSpan DefaultManagementLimit = TimeSpan.FromSeconds(3);

    private readonly IFeatureReportReader _reader;
    private readonly ManagementWorker _worker;
    private readonly TimeSpan _managementLimit;
    private readonly CooperativeOwnership? _ownership;
    private readonly AdapterInformationReader _information;
    private readonly SpiOwnerLifecycleRegistry _spiOwners;
    private readonly HashSet<int> _openedSpiChannels = [];
    private readonly long _openedAt;
    private readonly object _gate = new();
    private bool _closed;
    private int _resetOwned;
    private bool _deferReaderClose;
    private bool _trustedHistory;
    private SystemResetOutcome? _verifiedResetOutcome;
    private IUsbMetadataInspector? _usbMetadataInspector;
    private bool _acceptUnavailableUsbMetadata;
    private UsbMetadataObservation? _lastUsbMetadata;

    internal ISessionClock Clock { get; set; } = SystemSessionClock.Instance;
    private bool _invalidated;
    private bool _rebootObserved;
    private TrackedChannelSession? _channelStream;

    internal event Action<Exception>? Unavailable;

    private HostSession(IFeatureReportReader reader, ManagementWorker worker, TimeSpan managementLimit,
        long openedAt, DeviceIdentity identity, CooperativeOwnership? ownership)
    {
        _reader = reader;
        _worker = worker;
        _ownership = ownership;
        _information = new AdapterInformationReader(this);
        _spiOwners = new SpiOwnerLifecycleRegistry(this);
        Unavailable += _ => QueueSpiOwnersUnavailable();
        _managementLimit = managementLimit;
        _openedAt = openedAt;
        Identity = identity;
    }

    public DeviceIdentity Identity { get; }

    /// <summary>The last accepted inspection result, or null before inspection or after a failure.</summary>
    public UsbMetadataObservation? LastUsbMetadata
    {
        get
        {
            SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
            lock (_gate) { EnsureOpen(); return _lastUsbMetadata; }
        }
    }

    /// <summary>
    /// Enable read-only USB metadata inspection before channel I/O. Unavailable
    /// evidence requires explicit acceptance; ambiguous or invalid evidence is
    /// always rejected. The inspector remains enabled after a failed inspection.
    /// </summary>
    public UsbMetadataObservation EnableUsbMetadataInspection(
        IUsbMetadataInspector inspector, bool acceptUnavailable)
    {
        SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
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
        SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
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
        SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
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
                    channels, sequences, unavailable, Clock, QueueSpiOwnersUnavailable);
                _trustedHistory = trusted;
            }
            catch (Exception error)
            {
                _closed = true;
                QueueSpiOwnersUnavailable();
                try { CloseReader(); }
                catch (Exception cleanup) { throw new AggregateException("Channel open and cleanup failed", error, cleanup); }
                throw;
            }
        }
    }

    /// <summary>Open an I²C handle sharing this session's channel state.</summary>
    public I2cChannel I2c(int channel)
    {
        SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
        lock (_gate)
        {
            EnsureAvailable();
            var stream = _channelStream ?? throw new InvalidOperationException("Channel I/O is not enabled");
            return new I2cChannel(stream.I2c(this, channel, _trustedHistory, TimeSpan.Zero), this, channel);
        }
    }

    /// <summary>
    /// Open an SPI handle using a trusted board-wide polarity mask. Register
    /// the owner first when external selects are present.
    /// </summary>
    public SpiChannel Spi(int channel, byte boardPolarityMask, bool noExternalSelects)
    {
        SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
        lock (_gate)
        {
            EnsureAvailable();
            var stream = _channelStream ?? throw new InvalidOperationException("Channel I/O is not enabled");
            SpiExternalSelectOwner? owner = _spiOwners.GetOwner(channel);
            if (noExternalSelects && owner is not null)
                throw new InvalidOperationException("An external-select owner is registered for this channel");
            var core = stream.Spi(this, channel, _trustedHistory, TimeSpan.Zero,
                boardPolarityMask, noExternalSelects, owner);
            _openedSpiChannels.Add(channel);
            return new SpiChannel(core, this, channel);
        }
    }

    /// <summary>
    /// Register the board-specific owner of an SPI channel for lifecycle
    /// notifications and reset assessment, including for unopened channels.
    /// Retain the same owner across sessions.
    /// </summary>
    /// <remarks>
    /// Register every affected owner; unregistered boards remain the caller's responsibility
    /// under the board-wide reset authorization.
    /// </remarks>
    public void RegisterExternalSelectOwner(int channel, SpiExternalSelectOwner owner)
    {
        SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
        ArgumentNullException.ThrowIfNull(owner);
        _ = Identity.SpiDataReportId(channel);
        lock (_gate)
        {
            EnsureAvailable();
            if (Volatile.Read(ref _resetOwned) != 0)
                throw new InvalidOperationException("An adapter reset is already in progress");
            if (_openedSpiChannels.Contains(channel))
                throw new InvalidOperationException("SPI channel was already opened without external selects");
            _spiOwners.Register(channel, owner);
        }
    }

    internal void ReplaceExternalSelectOwner(int channel, SpiExternalSelectOwner? previous,
        SpiExternalSelectOwner replacement, Action apply)
    {
        lock (_gate)
        {
            EnsureAvailable();
            if (Volatile.Read(ref _resetOwned) != 0)
                throw new InvalidOperationException("An adapter reset is already in progress");
            _spiOwners.Replace(channel, previous, replacement);
            apply();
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

    internal static HostSession OpenForRediscovery(IFeatureReportReader reader, CooperativeOwnership? ownership,
        long deadline) => Open(reader, TimeProvider.System, DefaultManagementLimit, ownership, deadline);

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
        CooperativeOwnership? ownership, long? outerDeadline = null)
    {
        ArgumentNullException.ThrowIfNull(reader);
        ArgumentOutOfRangeException.ThrowIfLessThanOrEqual(managementLimit, TimeSpan.Zero);
        long openedAt = System.Diagnostics.Stopwatch.GetTimestamp();
        ManagementWorker? worker = null;
        try
        {
            worker = new ManagementWorker();
            var discovery = new DiscoveryDeadline(clock, clock.GetTimestamp(), outerDeadline);
            while (true)
            {
                var identity = DeviceIdentity.Parse(ReadFeature(worker, managementLimit, reader, 0x01, discovery));
                ValidateDeclaredReports(worker, managementLimit, reader, identity, discovery);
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
                else
                {
                    worker.Close(() => CloseOwnedReader(reader, ownership),
                        deferWhenIdle: error is ManagementCallTimeoutException);
                    if (outerDeadline is not null) worker.CleanupCompletion.GetAwaiter().GetResult();
                }
            }
            catch (Exception cleanup) { throw new AggregateException("Open and cleanup failed", error, cleanup); }
            throw;
        }
    }

    public AdapterInformation ReadInformation()
    {
        SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
        return _information.ReadInformation(null);
    }

    private AdapterInformation ReadInformation(DiscoveryDeadline? discovery) => _information.ReadInformation(discovery);

    /// <summary>Read one fresh I²C INFO snapshot from this adapter session.</summary>
    public I2cInfo ReadI2cInfo(int channel)
    {
        SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
        return _information.ReadI2cInfo(channel);
    }

    /// <summary>Read one fresh SPI INFO snapshot from this adapter session.</summary>
    public SpiInfo ReadSpiInfo(int channel)
    {
        SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
        return _information.ReadSpiInfo(channel);
    }

    internal SpiInfo ReadSpiInfo(int channel, out long clockRevision) =>
        _information.ReadSpiInfo(channel, out clockRevision);

    public SystemResetStatus ReadSystemStatus()
    {
        SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
        return _information.ReadSystemStatus();
    }

    internal SystemResetStatus ReadSystemStatusForRediscovery(long deadline) =>
        _information.ReadSystemStatus(new DiscoveryDeadline(TimeProvider.System,
            TimeProvider.System.GetTimestamp(), deadline));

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

    internal void WaitForExternalSelectCallbackDispatch()
    {
        lock (_gate) { }
    }

    internal TimeSpan ExternalSelectCallbackLimit => _managementLimit;

    private void QueueSpiOwnersUnavailable() =>
        SpiExternalSelectOwner.WithUnavailableHandoff(_spiOwners.QueueUnavailable);

    private byte[] ReadFeature(IFeatureReportReader reader, byte reportId, DiscoveryDeadline? discovery) =>
        ReadFeature(_worker, _managementLimit, reader, reportId, discovery);

    private void ValidateDeclaredReports(DeviceIdentity identity, DiscoveryDeadline? discovery) =>
        ValidateDeclaredReports(_worker, _managementLimit, _reader, identity, discovery);

    private static void ValidateDeclaredReports(ManagementWorker worker, TimeSpan limit,
        IFeatureReportReader reader, DeviceIdentity identity, DiscoveryDeadline? discovery)
    {
        CheckDiscoveryDeadline(discovery);
        if (discovery is { } deadline && deadline.Remaining < limit) limit = deadline.Remaining;
        worker.Invoke(() =>
        {
            CheckDiscoveryDeadline(discovery);
            reader.ValidateDeclaredReports(identity);
        }, limit);
        CheckDiscoveryDeadline(discovery);
    }

    private static byte[] ReadFeature(ManagementWorker worker, TimeSpan limit, IFeatureReportReader reader,
        byte reportId, DiscoveryDeadline? discovery)
    {
        CheckDiscoveryDeadline(discovery);
        if (discovery is { } deadline && deadline.Remaining < limit) limit = deadline.Remaining;
        byte[] report = worker.Invoke(() =>
        {
            CheckDiscoveryDeadline(discovery);
            return reader.ReadFeatureReport(reportId);
        }, limit);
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

    /// <summary>
    /// Request reset and optionally observe removal. A zero wait skips removal
    /// observation and defers backend cleanup; observe it through the outcome.
    /// </summary>
    public SystemResetOutcome RequestSystemReset(SystemResetAuthorization authorization, TimeSpan detachWait)
    {
        SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
        ArgumentNullException.ThrowIfNull(authorization);
        ArgumentOutOfRangeException.ThrowIfLessThan(detachWait, TimeSpan.Zero);
        ArgumentOutOfRangeException.ThrowIfGreaterThan(detachWait,
            TimeSpan.FromMilliseconds(int.MaxValue) - _managementLimit);
        if (!authorization.NoPriorResetCanArrive)
            throw new InvalidOperationException("Earlier System Reset writes have not been excluded");
        if (!authorization.BoardWideResetSafe)
            throw new InvalidOperationException("Board-wide reset safety has not been established");
        if (Interlocked.CompareExchange(ref _resetOwned, 1, 0) != 0)
            throw new InvalidOperationException("An adapter reset is already in progress");
        TrackedChannelSession.ResetAssessment? barrier = null;
        List<SpiExternalSelectOwner.LifecycleAssessment> assessments = [];
        bool assessmentsTransferred = false;
        try
        {
            SpiExternalSelectOwner[] owners;
            ISystemResetBackend backend;
            lock (_gate)
            {
                EnsureAvailable();
                if (_reader is not ISystemResetBackend resetBackend)
                    throw new NotSupportedException("This backend cannot write System Reset");
                backend = resetBackend;
                var information = ReadInformation();
                if (information.ResetStatus != SystemResetStatus.Ready)
                    throw new InvalidOperationException("Adapter is already rebooting");
                barrier = _channelStream?.BeginResetAssessment();
                owners = _spiOwners.Snapshot();
            }
            foreach (SpiExternalSelectOwner owner in owners)
            {
                SpiExternalSelectOwner.LifecycleAssessment assessment = owner.BeginLifecycleAssessment(this);
                assessments.Add(assessment);
                SpiExternalSelectSafetyEvidence evidence = assessment.NotifyAsync(SpiExternalSelectNotification.BeforeSystemReset)
                    .WaitAsync(_managementLimit).GetAwaiter().GetResult();
                if (!assessment.IsSafe || !evidence.SafeThroughoutSystemReset)
                    throw new InvalidOperationException("SPI owner did not establish reset safety");
            }

            lock (_gate)
            {
                EnsureAvailable();
                if (barrier is null)
                    SpiExternalSelectOwner.WithSystemResetHandoff(assessments, () => { });
                else
                    barrier.Commit(commit => SpiExternalSelectOwner.WithSystemResetHandoff(assessments, commit));
                byte[] report = new byte[64];
                report[0] = 0x02;
                report[1] = 0x01;
                Exception? acceptance = null;
                try { _worker.Invoke(() => backend.WriteSystemReset(report), _managementLimit); }
                catch (Exception error) { acceptance = error; }
                long writeObservedAt = Environment.TickCount64;
                long? disconnected = null;
                Exception? detach = null;
                if (acceptance is null && detachWait > TimeSpan.Zero)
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
                Task? lateWrite = (acceptance as ManagementCallTimeoutException)?.CallCompletion;
                Task lifecycle = assessments.Count == 0 ? Task.CompletedTask
                    : Task.Run(() => FinishSystemResetLifecycleAsync(assessments, lateWrite));
                foreach (SpiExternalSelectOwner owner in owners) owner.Retain(lifecycle);
                assessmentsTransferred = true;
                _deferReaderClose = detachWait == TimeSpan.Zero;
                var outcome = new SystemResetOutcome(Identity, acceptance, disconnected, detach,
                    writeObservedAt, _worker.CleanupCompletion, lifecycle, assessments);
                try { Dispose(); }
                catch (Exception error)
                {
                    outcome = new SystemResetOutcome(Identity, acceptance, disconnected,
                    detach is null ? error : new AggregateException(detach, error), writeObservedAt,
                    _worker.CleanupCompletion, lifecycle, assessments);
                }
                return outcome;
            }
        }
        finally
        {
            try
            {
                if (!assessmentsTransferred)
                    for (int i = assessments.Count - 1; i >= 0; i--)
                        assessments[i].Dispose();
            }
            finally
            {
                try { barrier?.Dispose(); }
                finally { Volatile.Write(ref _resetOwned, 0); }
            }
        }
    }

    private static async Task FinishSystemResetLifecycleAsync(
        List<SpiExternalSelectOwner.LifecycleAssessment> assessments, Task? lateWrite)
    {
        List<Exception> errors = [];
        bool allSettled = true;
        var generations = new List<long>();
        try
        {
            if (lateWrite is not null)
            {
                try { await lateWrite.ConfigureAwait(false); }
                catch (Exception error) { errors.Add(error); }
            }
            foreach (SpiExternalSelectOwner.LifecycleAssessment assessment in assessments)
            {
                long generation = assessment.Generation;
                generations.Add(generation);
                try
                {
                    SpiExternalSelectSafetyEvidence evidence = await assessment
                        .NotifyAsync(SpiExternalSelectNotification.AfterSystemReset).ConfigureAwait(false);
                    if (!evidence.SelectionsInactiveAndDisarmed || !evidence.EarlierWorkAndOutputExcluded
                        || !evidence.SystemResetSettledAndEarlierWritesExcluded)
                    {
                        allSettled = false;
                        errors.Add(new InvalidOperationException("SPI owner did not establish post-reset safety and settlement"));
                    }
                }
                catch (Exception error) { allSettled = false; errors.Add(error); }
            }
        }
        finally
        {
            if (allSettled)
            {
                SpiExternalSelectOwner.WithUnavailableHandoff(() =>
                {
                    if (assessments.Where((assessment, index) => assessment.Generation != generations[index]).Any())
                    {
                        allSettled = false;
                        errors.Add(new InvalidOperationException("SPI owner safety changed during post-reset assessment"));
                        return;
                    }
                    for (int i = assessments.Count - 1; i >= 0; i--) assessments[i].Dispose();
                });
            }
        }
        if (errors.Count != 0) throw new AggregateException("System Reset lifecycle failed", errors);
    }

    public void Dispose()
    {
        SpiExternalSelectCallbackScope.ThrowIfReentrant(this);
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

    private void CloseReader() => _ = _worker.Close(() => CloseOwnedReader(_reader, _ownership),
        deferWhenIdle: _deferReaderClose);

    internal void DisposeForRediscovery()
    {
        Exception? error = null;
        try { Dispose(); }
        catch (Exception failure) { error = failure; }
        try { _worker.CleanupCompletion.GetAwaiter().GetResult(); }
        catch (Exception cleanup)
        {
            if (!ReferenceEquals(error, cleanup))
                error = error is null ? cleanup : new AggregateException("Session and backend cleanup failed", error, cleanup);
        }
        if (error is not null) ExceptionDispatchInfo.Capture(error).Throw();
    }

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
