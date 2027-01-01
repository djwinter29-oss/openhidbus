// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol;

namespace OpenHidBus.Host;

/// <summary>Null configuration or ceiling uses the current validated channel value.</summary>
public sealed record SpiOperationRequest(
    SpiConfiguration? Configuration, uint? ClockCeilingHz, int ChipSelect, int Mode,
    bool LsbFirst, bool CsHigh, bool HalfDuplex, byte Fill);

public sealed record SpiOperationResult(
    ControlResult? Configuration, ControlResult? Clock, TransferResult? Exchange, Exception? InfoError)
{
    /// <summary>The clock confirmed by the operation's final validated INFO snapshot.</summary>
    public uint? ConfirmedClockHz { get; init; }
    /// <summary>The committed external-select outcome, when selection was externally coordinated.</summary>
    public SpiExternalSelectOutcome? ExternalSelectOutcome { get; init; }
}

/// <summary>Shared SPI channel preparation and external-select coordination.</summary>
internal sealed class SpiChannelCore
{
    private readonly TrackedChannelSession _session;
    private readonly HostSession _information;
    private readonly int _channel;
    private readonly byte _reportId;
    private readonly bool _trustedHistory;
    private readonly TimeSpan _deliveryAllowance;
    private readonly byte _boardPolarityMask;
    private readonly bool _noExternalSelects;
    private SpiExternalSelectOwner? _externalOwner;
    private readonly object _ownerGate = new();
    private bool _ownerSessionUnavailable;
    private readonly SemaphoreSlim _gate = new(1, 1);
    private readonly Dictionary<OpenHidBusSpiSafety, long> _systemDeviceSafety = [];
    private uint? _confirmedCeiling;
    private uint? _confirmedClock;
    private long _confirmedClockRevision;
    private bool _clockSetThisSession;
    private bool _resetSettingsBroken;
    private bool _physicalOutcomeUncertain;
    private Action? _pendingInfoCheck;
    private uint? _ceilingAfterInfoCheck;
    private uint? _clockAfterInfoCheck;
    private bool _setClockAfterInfoCheck;

    internal SpiChannelCore(TrackedChannelSession session, HostSession information, int channel,
        bool trustedHistory, TimeSpan deliveryAllowance, byte boardPolarityMask, bool noExternalSelects = true,
        SpiExternalSelectOwner? externalOwner = null)
    {
        _session = session;
        _information = information;
        _channel = channel;
        _reportId = information.Identity.SpiDataReportId(channel);
        _trustedHistory = trustedHistory;
        _deliveryAllowance = deliveryAllowance;
        _boardPolarityMask = boardPolarityMask;
        _noExternalSelects = noExternalSelects;
        _externalOwner = externalOwner;
    }

    internal void CheckOwner(HostSession information, bool trustedHistory, TimeSpan deliveryAllowance,
        byte boardPolarityMask, bool noExternalSelects = true)
    {
        if (!ReferenceEquals(_information, information) || _trustedHistory != trustedHistory
            || _deliveryAllowance != deliveryAllowance || _boardPolarityMask != boardPolarityMask
            || _noExternalSelects != noExternalSelects)
            throw new InvalidOperationException("Channel is already bound to different session options");
    }

    internal void SetExternalSelectOwner(SpiExternalSelectOwner owner, bool updateRegistration = false)
    {
        ArgumentNullException.ThrowIfNull(owner);
        SpiExternalSelectCallbackScope.ThrowIfReentrant(_information);
        _gate.Wait();
        try
        {
            if (_noExternalSelects)
                throw new InvalidOperationException("This channel was declared to have no external selects");
            lock (_ownerGate)
            {
                if (_ownerSessionUnavailable)
                    throw new InvalidOperationException("The owning session is unavailable");
                if (ReferenceEquals(_externalOwner, owner))
                {
                    if (!owner.IsSafe) throw new InvalidOperationException("The external-select owner is unsafe or busy");
                    return;
                }
                using SpiExternalSelectOwner.Operation? previous = _externalOwner?.Reserve();
                using SpiExternalSelectOwner.Operation replacement = owner.Reserve();
                void Replace()
                {
                    previous?.MarkUncertain();
                    _externalOwner = owner;
                }
                if (updateRegistration)
                    _information.ReplaceExternalSelectOwner(_channel, _externalOwner, owner, Replace);
                else
                    Replace();
            }
        }
        finally { _gate.Release(); }
    }

    internal void QueueSessionUnavailable()
    {
        lock (_ownerGate)
        {
            _ownerSessionUnavailable = true;
            _externalOwner?.QueueSessionUnavailable(_information);
        }
    }

    private SpiExternalSelectOwner.Operation? ReserveExternalOwner()
    {
        if (_noExternalSelects) return null;
        return (_externalOwner ?? throw new InvalidOperationException("An external-select owner is required")).Reserve();
    }

    internal void RegisterSystemDeviceSafety(OpenHidBusSpiSafety safety)
    {
        ArgumentNullException.ThrowIfNull(safety);
        _gate.Wait();
        try
        {
            if (!_noExternalSelects || safety.TrustedBoardPolarityMask != _boardPolarityMask || !safety.NoExternalSelects)
                throw new InvalidOperationException("System.Device safety assertion differs from the SPI channel binding");
            using OpenHidBusSpiSafety.OperationLease safetyLease = safety.EnterOperation(_information);
            if (_physicalOutcomeUncertain)
            {
                safety.MarkUncertain(_information.Identity);
                throw new InvalidOperationException(
                    "SPI safety is uncertain from earlier channel activity; safe recovery is required");
            }
            if (_systemDeviceSafety.TryGetValue(safety, out long existingGeneration)
                && existingGeneration != safetyLease.Generation)
                throw new InvalidOperationException(
                    "SPI channel belongs to an earlier safety generation and cannot be reopened after recovery");
            _systemDeviceSafety.TryAdd(safety, safetyLease.Generation);
        }
        finally { _gate.Release(); }
    }

    internal async Task RetryInfoCheckAsync(CancellationToken cancellationToken = default)
    {
        await _gate.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            using IDisposable safetyLease = await EnterSystemDeviceSafetyAsync(cancellationToken)
                .ConfigureAwait(false);
            using SpiExternalSelectOwner.Operation? externalOperation = ReserveExternalOwner();
            _session.EnsureOpen();
            if (_resetSettingsBroken)
                throw new InvalidOperationException("SPI reset did not retain settings; channel is unusable");
            Action verify = _pendingInfoCheck
                ?? throw new InvalidOperationException("No SPI INFO check is pending");
            _session.ConfirmInfo(_reportId, verify);
            _confirmedCeiling = _ceilingAfterInfoCheck;
            _confirmedClock = _clockAfterInfoCheck;
            if (_setClockAfterInfoCheck) _clockSetThisSession = true;
            _pendingInfoCheck = null;
            _ceilingAfterInfoCheck = null;
            _clockAfterInfoCheck = null;
            _setClockAfterInfoCheck = false;
        }
        finally { _gate.Release(); }
    }

    internal async Task<TrackedChannelResult<ControlResult>> ResetAsync(CancellationToken cancellationToken = default)
    {
        await _gate.WaitAsync(cancellationToken).ConfigureAwait(false);
        SpiExternalSelectOwner.LifecycleAssessment? assessment = null;
        IDisposable? handoff = null;
        bool notifyAfterReset = false;
        bool cleanupOwnsGate = false;
        try
        {
            using IDisposable safetyLease = await EnterSystemDeviceSafetyAsync(cancellationToken)
                .ConfigureAwait(false);
            _session.EnsureOpen();
            if (_resetSettingsBroken)
                throw new InvalidOperationException("SPI reset did not retain settings; channel is unusable");
            if (_pendingInfoCheck is not null)
                throw new InvalidOperationException("An SPI INFO check must be completed first");
            if (!_trustedHistory)
                throw new InvalidOperationException("Channel reset requires verified history");
            SpiInfo before = ReadInfo();
            if (before.State == 2) throw new InvalidOperationException("SPI reset is already running");
            if (before.State == 3 && _clockSetThisSession)
                throw SessionChanged("SPI clock state unexpectedly changed");
            if (before.CsPolarityMask != _boardPolarityMask)
                throw new InvalidOperationException("SPI polarity conflicts with the trusted board mask");
            if (!_noExternalSelects)
            {
                SpiExternalSelectOwner owner = _externalOwner
                    ?? throw new InvalidOperationException("An external-select owner is required");
                handoff = _session.BeginExternalSelect();
                assessment = owner.BeginLifecycleAssessment(_information);
                Task<SpiExternalSelectSafetyEvidence> beforeReset =
                    assessment.NotifyAsync(SpiExternalSelectNotification.BeforeChannelReset);
                try
                {
                    await beforeReset.WaitAsync(_information.ExternalSelectCallbackLimit).ConfigureAwait(false);
                }
                catch (TimeoutException)
                {
                    QueueAbandonedResetAssessment(owner, assessment, handoff, beforeReset);
                    assessment = null;
                    handoff = null;
                    cleanupOwnsGate = true;
                    throw;
                }
                if (!assessment.IsSafe)
                    throw new InvalidOperationException("External-select safety was not established for reset");
                assessment.MarkUncertain();
                notifyAfterReset = true;
            }
            bool clockWasSet = _clockSetThisSession;
            var result = await _session.ExchangeAsync(_reportId, sequence =>
            {
                var command = ControlRequest.Reset(sequence, ChannelFamily.Spi);
                return new EncodedChannelRequest<ControlResult>(command.Encode(),
                    response => command.ParseResponse(response));
            }, TotalWait(before), value => VerifyResetInfo(before, value, clockWasSet),
                () => _ = ReadInfo(), recoveryReset: true).ConfigureAwait(false);
            _confirmedCeiling = _confirmedClock = null;
            if (result.InfoError is not null && !_resetSettingsBroken)
            {
                _pendingInfoCheck = () => VerifyResetInfo(before, result.Result, clockWasSet);
                _ceilingAfterInfoCheck = _clockAfterInfoCheck = null;
                _setClockAfterInfoCheck = false;
            }
            return result;
        }
        catch
        {
            _confirmedCeiling = _confirmedClock = null;
            throw;
        }
        finally
        {
            if (notifyAfterReset)
                QueueChannelResetCleanup(_externalOwner!, assessment!, handoff!);
            else if (!cleanupOwnsGate)
            {
                assessment?.Dispose();
                handoff?.Dispose();
                _gate.Release();
            }
        }
    }

    private void QueueAbandonedResetAssessment(SpiExternalSelectOwner owner,
        SpiExternalSelectOwner.LifecycleAssessment assessment, IDisposable handoff, Task before)
    {
        Task cleanup = Task.Run(async () =>
        {
            try { await before.ConfigureAwait(false); }
            finally
            {
                assessment.Dispose();
                handoff.Dispose();
                _gate.Release();
            }
        });
        owner.Retain(cleanup);
    }

    private void QueueChannelResetCleanup(SpiExternalSelectOwner owner,
        SpiExternalSelectOwner.LifecycleAssessment assessment, IDisposable handoff)
    {
        Task cleanup = Task.Run(async () =>
        {
            try
            {
                await assessment.NotifyAsync(SpiExternalSelectNotification.AfterChannelReset).ConfigureAwait(false);
                if (!assessment.IsSafe)
                    throw new InvalidOperationException("External-select safety was not established after reset");
            }
            finally
            {
                assessment.Dispose();
                handoff.Dispose();
                _gate.Release();
            }
        });
        owner.Retain(cleanup);
    }

    internal async Task<TrackedChannelResult<ControlResult>> SetClockAsync(uint ceilingHz, CancellationToken cancellationToken = default)
    {
        await _gate.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            using IDisposable safetyLease = await EnterSystemDeviceSafetyAsync(cancellationToken)
                .ConfigureAwait(false);
            using SpiExternalSelectOwner.Operation? externalOperation = ReserveExternalOwner();
            _session.EnsureOpen();
            EnsureUsable();
            SpiInfo info = ReadInfo();
            EnsureClockEligible(info);
            if (info.CsPolarityMask != _boardPolarityMask)
                throw new InvalidOperationException("SPI polarity conflicts with the trusted board mask");
            _ = ControlRequest.SpiClock(1, ceilingHz, info);
            externalOperation?.MarkUncertain();
            var result = (await SetClockCoreAsync(info, ceilingHz).ConfigureAwait(false)).Result;
            if (_trustedHistory && result.InfoError is null && result.Result.Status != (byte)OhbpStatus.Internal)
                externalOperation?.Confirm(new(true, true));
            return result;
        }
        catch
        {
            _confirmedCeiling = _confirmedClock = null;
            throw;
        }
        finally { _gate.Release(); }
    }

    internal async Task<TrackedChannelResult<ControlResult>> SetConfigurationAsync(SpiConfiguration configuration, CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(configuration);
        await _gate.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            using IDisposable safetyLease = await EnterSystemDeviceSafetyAsync(cancellationToken)
                .ConfigureAwait(false);
            using SpiExternalSelectOwner.Operation? externalOperation = ReserveExternalOwner();
            _session.EnsureOpen();
            EnsureUsable();
            ValidateBoardConfiguration(configuration);
            SpiInfo info = ReadInfo();
            EnsureClockEligible(info);
            _ = ControlRequest.ConfigureSpi(1, configuration, info);
            externalOperation?.MarkUncertain();
            var result = (await SetConfigurationCoreAsync(info, configuration).ConfigureAwait(false)).Result;
            if (_trustedHistory && result.InfoError is null && result.Result.Status != (byte)OhbpStatus.Internal)
                externalOperation?.Confirm(new(true, true));
            return result;
        }
        catch
        {
            _confirmedCeiling = _confirmedClock = null;
            throw;
        }
        finally { _gate.Release(); }
    }

    internal Task<SpiOperationResult> ExchangeAsync(SpiOperationRequest request,
        ReadOnlyMemory<byte> write, int readLength, CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(request);
        return ExecuteAsync(request, write.ToArray(), readLength, cancellationToken, systemDeviceProfile: false);
    }

    internal Task<SpiOperationResult> ExchangeSystemDeviceAsync(SpiOperationRequest request,
        ReadOnlyMemory<byte> write, int readLength) =>
        ExecuteAsync(request, write.ToArray(), readLength, CancellationToken.None, systemDeviceProfile: true);

    private async Task<SpiOperationResult> ExecuteAsync(SpiOperationRequest request, byte[] write, int readLength,
        CancellationToken cancellationToken, bool systemDeviceProfile)
    {
        await _gate.WaitAsync(cancellationToken).ConfigureAwait(false);
        ControlResult? configuration = null;
        ControlResult? clock = null;
        SpiExternalSelectOwner.Operation? externalOperation = null;
        IDisposable? handoff = null;
        bool cleanupOwnsGate = false;
        try
        {
            using IDisposable safetyLease = await EnterSystemDeviceSafetyAsync(cancellationToken)
                .ConfigureAwait(false);
            externalOperation = ReserveExternalOwner();
            _session.EnsureOpen();
            EnsureUsable();
            SpiInfo info = ReadInfo();
            EnsureClockEligible(info);
            if (systemDeviceProfile) ValidateSystemDeviceProfile(info, request, write, readLength);
            SpiConfiguration requested = request.Configuration ?? new SpiConfiguration(
                info.CsPolarityMask, info.Settings, info.PostTransferDelayUs,
                info.WordDelayUs == 0xff ? (byte)0 : info.WordDelayUs);
            uint ceiling = request.ClockCeilingHz ?? info.ClockHz;
            ValidateBoardConfiguration(requested);

            _ = ControlRequest.ConfigureSpi(1, requested, info);
            _ = ControlRequest.SpiClock(1, ceiling, info);
            _ = CreateExchange(1, request, write, readLength, Configured(info, requested));

            if (!SettingsMatch(info, requested))
            {
                if (systemDeviceProfile)
                    throw new InvalidOperationException("System.Device SPI settings changed before the exchange");
                externalOperation?.MarkUncertain();
                var (configured, verified) = await SetConfigurationCoreAsync(info, requested)
                    .ConfigureAwait(false);
                configuration = configured.Result;
                if (_trustedHistory && configured.InfoError is null
                    && configured.Result.Status != (byte)OhbpStatus.Internal)
                    externalOperation?.Confirm(new(true, true));
                if (configuration.Status != 0 || configured.InfoError is not null)
                    return new SpiOperationResult(configuration, null, null, configured.InfoError)
                    {
                        ConfirmedClockHz = configured.InfoError is null
                            && (!systemDeviceProfile || _trustedHistory) ? verified?.ClockHz : null
                    };
                if (!_trustedHistory && externalOperation is not null)
                    throw new InvalidOperationException("Unverified configuration completion requires independent old-traffic evidence");
                info = verified ?? throw new InvalidOperationException("SPI configuration INFO was not verified");
            }

            if (info.State == 3 || (request.ClockCeilingHz.HasValue
                && (_confirmedCeiling != ceiling || _confirmedClock != info.ClockHz)))
            {
                externalOperation?.MarkUncertain();
                var (prepared, verified) = await SetClockCoreAsync(info, ceiling)
                    .ConfigureAwait(false);
                clock = prepared.Result;
                if (_trustedHistory && prepared.InfoError is null
                    && prepared.Result.Status != (byte)OhbpStatus.Internal)
                    externalOperation?.Confirm(new(true, true));
                if (clock.Status != 0 || prepared.InfoError is not null)
                {
                    return new SpiOperationResult(configuration, clock, null, prepared.InfoError)
                    {
                        ConfirmedClockHz = prepared.InfoError is null
                            && (!systemDeviceProfile || _trustedHistory) ? verified?.ClockHz : null
                    };
                }
                if (!_trustedHistory && externalOperation is not null)
                    throw new InvalidOperationException("Unverified clock completion requires independent old-traffic evidence");
                info = verified ?? throw new InvalidOperationException("SPI clock INFO was not verified");
            }

            SpiInfo expected = info;
            SpiExternalSelectExchange? externalExchange = null;
            SpiExternalSelectOutcome? externalOutcome = null;
            if ((expected.Settings & 1) != 0)
            {
                SpiExternalSelectOwner owner = _externalOwner
                    ?? throw new InvalidOperationException("An external-select owner is required");
                handoff = _session.BeginExternalSelect();
                externalOperation!.MarkUncertain();
                externalExchange = new SpiExternalSelectExchange(request with
                {
                    Configuration = requested,
                    ClockCeilingHz = ceiling
                }, write.Length, readLength);
                Task<SpiExternalSelectPreparation> preparation = owner.InvokeAsync(_information, () =>
                    owner.Coordinator.PrepareExchangeAsync(externalExchange, CancellationToken.None));
                try
                {
                    SpiExternalSelectPreparation assurance = await preparation
                        .WaitAsync(_information.ExternalSelectCallbackLimit).ConfigureAwait(false);
                    if (assurance is null || !assurance.IntendedSelectionEstablished
                        || !assurance.OtherSelectionsInactive || !assurance.SelectedThroughoutDataClocks
                        || !assurance.FirstEdgeRequirementSatisfied)
                        throw new InvalidOperationException("External selection or first-edge assurance is incomplete");
                }
                catch (Exception error)
                {
                    QueueExternalCleanup(owner, externalOperation, handoff, externalExchange,
                        new SpiExternalSelectOutcome.NotExecuted(error), preparation);
                    externalOperation = null;
                    handoff = null;
                    cleanupOwnsGate = true;
                    throw;
                }
            }
            TrackedChannelResult<TransferResult> exchanged;
            try
            {
                if (externalExchange is null) externalOperation?.MarkUncertain();
                exchanged = await _session.ExchangeAsync(_reportId, sequence =>
                {
                    var command = CreateExchange(sequence, request, write, readLength, expected);
                    return new EncodedChannelRequest<TransferResult>(command.Encode(),
                        response => command.ParseResponse(response));
                }, TotalWait(expected), result => VerifyRetainedInfo(expected, result.Status),
                    () => _ = ReadInfo()).ConfigureAwait(false);
            }
            catch (Exception error) when (error is CompletionUnknownException or TimeoutException)
            {
                MarkPhysicalOutcomeUncertain();
                if (externalExchange is not null)
                {
                    QueueExternalCleanup(_externalOwner!, externalOperation!, handoff!, externalExchange,
                        new SpiExternalSelectOutcome.CompletionUnknown(error));
                    externalOperation = null;
                    handoff = null;
                    cleanupOwnsGate = true;
                }
                throw;
            }
            catch (Exception error)
            {
                if (externalExchange is not null)
                {
                    QueueExternalCleanup(_externalOwner!, externalOperation!, handoff!, externalExchange,
                        new SpiExternalSelectOutcome.CompletionUnknown(error));
                    externalOperation = null;
                    handoff = null;
                    cleanupOwnsGate = true;
                }
                throw;
            }
            if (exchanged.InfoError is not null)
            {
                _pendingInfoCheck = () => VerifyRetainedInfo(expected, exchanged.Result.Status);
                _ceilingAfterInfoCheck = _clockAfterInfoCheck = null;
                _setClockAfterInfoCheck = false;
            }
            if (exchanged.Result.Status is 0x13 or 0x15)
                MarkPhysicalOutcomeUncertain();
            if (externalExchange is not null)
            {
                externalOutcome = new SpiExternalSelectOutcome.PeerResult(exchanged.Result,
                    _trustedHistory ? SpiResponseAttribution.Established : SpiResponseAttribution.Unverified);
                var callbackResult = exchanged.Result with { ReadData = exchanged.Result.ReadData.ToArray() };
                QueueExternalCleanup(_externalOwner!, externalOperation!, handoff!, externalExchange,
                    new SpiExternalSelectOutcome.PeerResult(callbackResult,
                        _trustedHistory ? SpiResponseAttribution.Established : SpiResponseAttribution.Unverified));
                externalOperation = null;
                handoff = null;
                cleanupOwnsGate = true;
            }
            else if (_trustedHistory && exchanged.Result.Status != (byte)OhbpStatus.Internal)
            {
                externalOperation?.Confirm(new SpiExternalSelectSafetyEvidence(true, true));
            }
            if (exchanged.InfoError is not null || exchanged.Result.Status is 0x0b or 0x13 or 0x14 or 0x15)
                _confirmedCeiling = _confirmedClock = null;
            return new SpiOperationResult(configuration, clock, exchanged.Result, exchanged.InfoError)
            {
                ConfirmedClockHz = exchanged.InfoError is null
                    && (!systemDeviceProfile || _trustedHistory) ? expected.ClockHz : null,
                ExternalSelectOutcome = externalOutcome
            };
        }
        catch (Exception error)
        {
            _confirmedCeiling = _confirmedClock = null;
            if ((configuration is not null || clock is not null) && ChannelPreparationException.IsOperationFailure(error))
                throw new ChannelPreparationException(configuration, clock, error);
            throw;
        }
        finally
        {
            handoff?.Dispose();
            externalOperation?.Dispose();
            if (!cleanupOwnsGate) _gate.Release();
        }
    }

    private void QueueExternalCleanup(SpiExternalSelectOwner owner,
        SpiExternalSelectOwner.Operation operation, IDisposable handoff,
        SpiExternalSelectExchange exchange, SpiExternalSelectOutcome outcome, Task? preparation = null)
    {
        Task cleanup = Task.Run(async () =>
        {
            try
            {
                if (preparation is not null)
                {
                    try { await preparation.ConfigureAwait(false); }
                    catch { /* The preparation completion retains the failure. */ }
                }
                Exception? notificationError = null;
                if (outcome is SpiExternalSelectOutcome.CompletionUnknown
                    || outcome is SpiExternalSelectOutcome.PeerResult { Result.Status: 0x13 or 0x14 or 0x15 })
                {
                    try
                    {
                        await owner.InvokeAsync(_information, () =>
                            owner.Coordinator.NotifyAsync(SpiExternalSelectNotification.Abort, CancellationToken.None))
                            .ConfigureAwait(false);
                    }
                    catch (Exception error) { notificationError = error; }
                }
                SpiExternalSelectSafetyEvidence evidence = await owner.InvokeAsync(_information, () =>
                    owner.Coordinator.FinishExchangeAsync(exchange, outcome, CancellationToken.None))
                    .ConfigureAwait(false);
                if (notificationError is not null) throw notificationError;
                operation.Confirm(evidence);
                if (!evidence.SelectionsInactiveAndDisarmed || !evidence.EarlierWorkAndOutputExcluded)
                    throw new InvalidOperationException("External-select cleanup did not establish safety");
            }
            finally
            {
                operation.Dispose();
                handoff.Dispose();
                _gate.Release();
            }
        });
        owner.Retain(cleanup);
    }

    private async Task<(TrackedChannelResult<ControlResult> Result, SpiInfo? Verified)>
        SetConfigurationCoreAsync(SpiInfo before, SpiConfiguration configuration)
    {
        SpiInfo? verified = null;
        bool clockWasSet = _clockSetThisSession;
        var result = await _session.ExchangeAsync(_reportId, sequence =>
        {
            var command = ControlRequest.ConfigureSpi(sequence, configuration, before);
            return new EncodedChannelRequest<ControlResult>(command.Encode(),
                response => command.ParseResponse(response));
        }, TotalWait(before), value =>
        {
            verified = VerifyConfigurationInfo(before, configuration, value, clockWasSet);
        }, () => _ = ReadInfo()).ConfigureAwait(false);
        if (result.Result.Status != 0 || result.InfoError is not null)
        {
            if (result.InfoError is not null)
            {
                _pendingInfoCheck = () =>
                    _ = VerifyConfigurationInfo(before, configuration, result.Result, clockWasSet);
                _ceilingAfterInfoCheck = result.Result.Status == 0 ? _confirmedCeiling : null;
                _clockAfterInfoCheck = result.Result.Status == 0 ? _confirmedClock : null;
                _setClockAfterInfoCheck = false;
            }
            _confirmedCeiling = _confirmedClock = null;
        }
        return (result, verified);
    }

    private async Task<(TrackedChannelResult<ControlResult> Result, SpiInfo? Verified)>
        SetClockCoreAsync(SpiInfo before, uint ceilingHz)
    {
        SpiInfo? verified = null;
        long clockRevision = 0;
        bool clockWasSet = _clockSetThisSession;
        var result = await _session.ExchangeAsync(_reportId, sequence =>
        {
            var command = ControlRequest.SpiClock(sequence, ceilingHz, before);
            return new EncodedChannelRequest<ControlResult>(command.Encode(),
                response => command.ParseResponse(response));
        }, TotalWait(before), value =>
        {
            verified = VerifyClockInfo(before, value, clockWasSet, out clockRevision);
        }, () => _ = ReadInfo()).ConfigureAwait(false);
        if (result.Result.Status != 0 || result.InfoError is not null)
        {
            if (result.InfoError is not null)
            {
                _pendingInfoCheck = () =>
                    _ = VerifyClockInfo(before, result.Result, clockWasSet, out _confirmedClockRevision);
                _ceilingAfterInfoCheck = result.Result.Status == 0 ? ceilingHz : null;
                _clockAfterInfoCheck = result.Result.Status == 0 ? result.Result.ClockHz : null;
                _setClockAfterInfoCheck = result.Result.Status == 0;
            }
            _confirmedCeiling = _confirmedClock = null;
        }
        else
        {
            _confirmedCeiling = ceilingHz;
            _confirmedClock = result.Result.ClockHz;
            _confirmedClockRevision = clockRevision;
            _clockSetThisSession = true;
        }
        return (result, verified);
    }

    private void EnsureUsable()
    {
        if (_resetSettingsBroken)
            throw new InvalidOperationException("SPI reset did not retain settings; channel is unusable");
        if (_physicalOutcomeUncertain)
            throw new InvalidOperationException(
                "SPI outcome is physically uncertain; exchanges and settings changes remain blocked until the caller establishes safety and opens a new verified session");
        if (_pendingInfoCheck is not null)
            throw new InvalidOperationException("An SPI INFO check must be completed first");
    }

    private void MarkPhysicalOutcomeUncertain()
    {
        _physicalOutcomeUncertain = true;
        foreach (OpenHidBusSpiSafety safety in _systemDeviceSafety.Keys)
            safety.MarkUncertain(_information.Identity);
    }

    private async ValueTask<IDisposable> EnterSystemDeviceSafetyAsync(CancellationToken cancellationToken)
    {
        List<IDisposable> leases = [];
        try
        {
            foreach ((OpenHidBusSpiSafety safety, long generation) in _systemDeviceSafety
                         .OrderBy(value => value.Key.LockOrder))
                leases.Add(await safety.EnterOperationAsync(cancellationToken, generation).ConfigureAwait(false));
            return new CompositeLease(leases);
        }
        catch
        {
            for (int i = leases.Count - 1; i >= 0; i--)
                leases[i].Dispose();
            throw;
        }
    }

    private sealed class CompositeLease(List<IDisposable> leases) : IDisposable
    {
        private List<IDisposable>? _leases = leases;

        public void Dispose()
        {
            List<IDisposable>? leases = Interlocked.Exchange(ref _leases, null);
            if (leases is null) return;
            for (int i = leases.Count - 1; i >= 0; i--)
                leases[i].Dispose();
        }
    }

    private void ValidateSystemDeviceProfile(SpiInfo info, SpiOperationRequest request,
        ReadOnlySpan<byte> write, int readLength)
    {
        if (request.Configuration is not null || request.ClockCeilingHz is not > 0)
            throw new InvalidOperationException("System.Device SPI requires an explicit positive clock ceiling and immutable channel settings");
        if (info.CsPolarityMask != _boardPolarityMask)
            throw new InvalidOperationException("SPI polarity differs from the trusted board-wide mask");
        if ((info.Settings & 0x01) != 0)
            throw new NotSupportedException("System.Device SPI requires automatic chip select");
        if ((info.Settings & 0x02) != 0)
            throw new NotSupportedException("System.Device SPI requires four-wire mode");
        if (info.PostTransferDelayUs != 0 || info.WordDelayUs is not (0 or 0xff))
            throw new NotSupportedException("System.Device SPI requires zero configured delays");
        if (request.ChipSelect < 0 || request.ChipSelect >= info.CsCount)
            throw new ArgumentOutOfRangeException(nameof(request.ChipSelect));
        bool trustedActiveHigh = (_boardPolarityMask & (1 << request.ChipSelect)) != 0;
        bool infoActiveHigh = (info.CsPolarityMask & (1 << request.ChipSelect)) != 0;
        if (request.CsHigh != trustedActiveHigh || infoActiveHigh != request.CsHigh)
            throw new ArgumentException("Chip-select polarity conflicts with the trusted board mask");
        if (request.Mode is < 0 or > 3 || (info.Features & (0x10 << request.Mode)) == 0)
            throw new NotSupportedException("SPI mode is not supported");
        if (request.LsbFirst && (info.Features & 0x01) == 0)
            throw new NotSupportedException("LSB-first SPI is not supported");
        if (request.Fill != 0)
            throw new NotSupportedException("System.Device SPI reads use a zero fill byte");
        if (write.IsEmpty && readLength == 0)
            throw new ArgumentException("System.Device SPI operations must have exactly one active direction or full duplex");
        if (!write.IsEmpty && readLength > 0
            && (request.HalfDuplex || write.Length != readLength))
            throw new ArgumentException("System.Device full-duplex transfers require equal lengths");
        if ((write.IsEmpty || readLength == 0) && !request.HalfDuplex)
            throw new ArgumentException("System.Device read and write operations use half-duplex mode");
    }

    private void ValidateBoardConfiguration(SpiConfiguration configuration)
    {
        if (configuration.CsPolarityMask != _boardPolarityMask)
            throw new ArgumentException("SPI polarity conflicts with the trusted board mask", nameof(configuration));
        if ((configuration.Settings & 1) != 0 && _noExternalSelects)
            throw new NotSupportedException("This channel was declared to have no external selects");
    }

    private void EnsureClockEligible(SpiInfo info)
    {
        if (info.State is 1 or 2)
            throw new InvalidOperationException("SPI channel is inhibited or resetting");
        if (_clockSetThisSession && info.State == 3)
            throw SessionChanged("SPI clock state unexpectedly changed");
    }

    private void VerifyResetInfo(SpiInfo before, ControlResult result, bool clockWasSet)
    {
        SpiInfo snapshot = ReadInfo();
        if (snapshot.State == 3 && clockWasSet)
            throw SessionChanged("SPI clock state unexpectedly changed");
        if (result.Status != 0)
        {
            if (snapshot.State != 1) throw new IOException("SPI INFO does not confirm the inhibited channel");
            return;
        }
        if (!SameSettings(snapshot, before))
        {
            _resetSettingsBroken = true;
            throw new IOException("SPI reset did not retain its settings; channel is unusable");
        }
        if (snapshot.State is not (0 or 3) || snapshot.ClockHz != before.ClockHz
            || (before.State == 3 && snapshot.State != 3))
            throw new IOException("SPI INFO does not confirm the reset state and retained clock");
    }

    private SpiInfo VerifyConfigurationInfo(SpiInfo before, SpiConfiguration configuration,
        ControlResult result, bool clockWasSet)
    {
        SpiInfo snapshot = ReadInfo();
        if (snapshot.State == 3 && clockWasSet)
            throw SessionChanged("SPI clock state unexpectedly changed");
        if (result.Status != 0 && snapshot.State == 1) return snapshot;
        if (result.Status == 0x15)
            throw new IOException("SPI INFO does not confirm the inhibited channel");
        SpiInfo expected = result.Status == 0 ? Configured(before, configuration) : before;
        if (snapshot.State != before.State || snapshot.ClockHz != before.ClockHz
            || !SameSettings(snapshot, expected))
            throw new IOException("SPI INFO does not confirm retained or accepted configuration");
        return snapshot;
    }

    private SpiInfo VerifyClockInfo(SpiInfo before, ControlResult result, bool clockWasSet,
        out long clockRevision)
    {
        SpiInfo snapshot = ReadInfo(out clockRevision);
        if (snapshot.State == 3 && (clockWasSet || result.Status == 0))
            throw SessionChanged("SPI clock state unexpectedly changed");
        if (result.Status != 0 && snapshot.State == 1) return snapshot;
        if (result.Status == 0x15)
            throw new IOException("SPI INFO does not confirm the inhibited channel");
        byte expectedState = result.Status == 0 ? (byte)0 : before.State;
        uint? expectedClock = result.Status == 0 ? result.ClockHz : before.ClockHz;
        if (snapshot.State != expectedState || snapshot.ClockHz != expectedClock || !SameSettings(snapshot, before))
            throw new IOException("SPI INFO does not confirm the clock and settings");
        return snapshot;
    }

    private void VerifyRetainedInfo(SpiInfo expected, byte status)
    {
        SpiInfo snapshot = ReadInfo();
        if (snapshot.State == 3) throw SessionChanged("SPI clock state unexpectedly changed");
        if (snapshot.State == 1) return;
        if (status == 0x15)
            throw new IOException("SPI INFO does not confirm the inhibited channel");
        if (snapshot.State != 0 || snapshot.ClockHz != expected.ClockHz || !SameSettings(snapshot, expected))
            throw new IOException("SPI INFO does not confirm channel readiness and settings");
    }

    private SpiInfo ReadInfo() => ReadInfo(out _);

    private SpiInfo ReadInfo(out long clockRevision)
    {
        SpiInfo info = _information.ReadSpiInfo(_channel, out clockRevision);
        if (_confirmedClockRevision != clockRevision)
            _confirmedCeiling = _confirmedClock = null;
        return info;
    }

    private SessionChangedException SessionChanged(string message) => _information.InvalidateSession(message);

    private TimeSpan TotalWait(SpiInfo info) =>
        TimeSpan.FromMilliseconds(info.OperationMs)
        + _session.ResponseAllowance(info.MaxMessageSize, _deliveryAllowance) + TimeSpan.FromSeconds(30);

    private static SpiInfo Configured(SpiInfo info, SpiConfiguration config) => info with
    {
        CsPolarityMask = config.CsPolarityMask,
        Settings = config.Settings,
        PostTransferDelayUs = config.PostTransferDelayUs,
        WordDelayUs = (info.ConfigFeatures & 16) != 0 ? config.WordDelayUs : (byte)0xff
    };

    private static bool SettingsMatch(SpiInfo info, SpiConfiguration config) =>
        SameSettings(info, Configured(info, config));

    private static bool SameSettings(SpiInfo left, SpiInfo right) =>
        left.CsPolarityMask == right.CsPolarityMask && left.Settings == right.Settings
        && left.PostTransferDelayUs == right.PostTransferDelayUs && left.WordDelayUs == right.WordDelayUs;

    private static SpiExchange CreateExchange(ushort sequence, SpiOperationRequest request,
        byte[] write, int readLength, SpiInfo info) =>
        new(sequence, request.ChipSelect, request.Mode, request.LsbFirst, request.CsHigh,
            request.HalfDuplex, write, readLength, info, request.Fill);
}
