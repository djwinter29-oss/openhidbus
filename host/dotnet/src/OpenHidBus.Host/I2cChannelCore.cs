// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol.V1;

namespace OpenHidBus.Host;

public sealed record I2cOperationResult(
    ControlResult? ClockPreparation, TransferResult? Transfer, Exception? InfoError);

/// <summary>Rate-bound I²C operations for an internally tracked session.</summary>
internal sealed class I2cChannelCore
{
    private enum Form { Transfer, Counted, WriteProbe, ReadProbe }

    private readonly TrackedChannelSession _session;
    private readonly HostSession _information;
    private readonly int _channel;
    private readonly byte _reportId;
    private readonly bool _trustedHistory;
    private readonly TimeSpan _deliveryAllowance;
    private readonly SemaphoreSlim _gate = new(1, 1);
    private uint? _confirmedClock;
    private bool _clockSetThisSession;
    private Action? _pendingInfoCheck;
    private uint? _clockAfterInfoCheck;
    private bool _setClockAfterInfoCheck;

    internal I2cChannelCore(TrackedChannelSession session, HostSession information, int channel,
        bool trustedHistory, TimeSpan deliveryAllowance)
    {
        _session = session;
        _information = information;
        _channel = channel;
        _reportId = information.Identity.I2cDataReportId(channel);
        _trustedHistory = trustedHistory;
        _deliveryAllowance = deliveryAllowance;
    }

    internal void CheckOwner(HostSession information, bool trustedHistory, TimeSpan deliveryAllowance)
    {
        if (!ReferenceEquals(_information, information) || _trustedHistory != trustedHistory
            || _deliveryAllowance != deliveryAllowance)
            throw new InvalidOperationException("Channel is already bound to different session options");
    }

    internal Task<I2cOperationResult> TransferAsync(int address, ReadOnlyMemory<byte> write, int readLength,
        uint? rateHz = null, bool tenBit = false)
    {
        if (write.IsEmpty && readLength == 0)
            throw new ArgumentException("Use an explicit probe for an empty transfer");
        return ExecuteAsync(Form.Transfer, address, write.ToArray(), readLength, rateHz, tenBit);
    }

    internal Task<I2cOperationResult> ReadCountedAsync(int address, ReadOnlyMemory<byte> write,
        uint? rateHz = null, bool tenBit = false) =>
        ExecuteAsync(Form.Counted, address, write.ToArray(), 0, rateHz, tenBit);

    internal Task<I2cOperationResult> ProbeWriteAsync(int address, uint? rateHz = null) =>
        ExecuteAsync(Form.WriteProbe, address, [], 0, rateHz, false);

    internal Task<I2cOperationResult> ProbeReadAsync(int address, uint? rateHz = null) =>
        ExecuteAsync(Form.ReadProbe, address, [], 0, rateHz, false);

    internal async Task<TrackedChannelResult<ControlResult>> SetClockAsync(uint rateHz)
    {
        ValidateRate(rateHz);
        await _gate.WaitAsync().ConfigureAwait(false);
        try
        {
            _session.EnsureOpen();
            EnsureNoPendingInfo();
            I2cInfo info = ReadInfo();
            EnsureClockEligible(info);
            return (await SetClockCoreAsync(info, rateHz).ConfigureAwait(false)).Result;
        }
        catch
        {
            _confirmedClock = null;
            throw;
        }
        finally { _gate.Release(); }
    }

    internal async Task RetryInfoCheckAsync()
    {
        await _gate.WaitAsync().ConfigureAwait(false);
        try
        {
            _session.EnsureOpen();
            Action verify = _pendingInfoCheck
                ?? throw new InvalidOperationException("No I2C INFO check is pending");
            _session.ConfirmInfo(_reportId, verify);
            _confirmedClock = _clockAfterInfoCheck;
            if (_setClockAfterInfoCheck) _clockSetThisSession = true;
            _clockAfterInfoCheck = null;
            _setClockAfterInfoCheck = false;
            _pendingInfoCheck = null;
        }
        finally { _gate.Release(); }
    }

    internal async Task<TrackedChannelResult<ControlResult>> ResetAsync()
    {
        await _gate.WaitAsync().ConfigureAwait(false);
        try
        {
            _session.EnsureOpen();
            EnsureNoPendingInfo();
            if (!_trustedHistory)
                throw new InvalidOperationException("Channel reset requires verified history");
            I2cInfo before = ReadInfo();
            if (before.State == 2) throw new InvalidOperationException("I2C reset is already running");
            if (before.State == 3 && _clockSetThisSession)
                throw SessionChanged("I2C clock state unexpectedly changed");
            bool clockWasSet = _clockSetThisSession;
            var result = await _session.ExchangeAsync(_reportId, sequence =>
            {
                var command = ControlRequest.Reset(sequence, ChannelFamily.I2c);
                return new EncodedChannelRequest<ControlResult>(command.Encode(),
                    response => command.ParseResponse(response));
            }, TotalWait(before), value => VerifyResetInfo(before, value, clockWasSet),
                () => _ = ReadInfo(), recoveryReset: true).ConfigureAwait(false);
            _confirmedClock = null;
            if (result.InfoError is not null)
            {
                _pendingInfoCheck = () => VerifyResetInfo(before, result.Result, clockWasSet);
                _clockAfterInfoCheck = null;
                _setClockAfterInfoCheck = false;
            }
            return result;
        }
        catch
        {
            _confirmedClock = null;
            throw;
        }
        finally { _gate.Release(); }
    }

    private async Task<I2cOperationResult> ExecuteAsync(Form form, int address, byte[] write,
        int readLength, uint? rateHz, bool tenBit)
    {
        if (rateHz.HasValue) ValidateRate(rateHz.Value);
        await _gate.WaitAsync().ConfigureAwait(false);
        try
        {
            _session.EnsureOpen();
            EnsureNoPendingInfo();
            I2cInfo info = ReadInfo();
            EnsureClockEligible(info);
            uint rate = rateHz ?? info.ClockHz;
            ValidateRate(rate);

            int capacity = form == Form.Counted ? Math.Min(256, (int)info.MaxRead) : readLength;
            _ = CreateTransfer(1, address, write, capacity, info, tenBit, form);
            ControlResult? preparation = null;
            if (!_trustedHistory || _confirmedClock != rate || info.State == 3 || info.ClockHz != rate)
            {
                var (clock, verified) = await SetClockCoreAsync(info, rate).ConfigureAwait(false);
                preparation = clock.Result;
                if (preparation.Status != 0 || clock.InfoError is not null)
                    return new I2cOperationResult(preparation, null, clock.InfoError);
                info = verified ?? throw new InvalidOperationException("Clock INFO was not verified");
                capacity = form == Form.Counted ? Math.Min(256, (int)info.MaxRead) : readLength;
            }

            var transfer = await _session.ExchangeAsync(_reportId, sequence =>
            {
                var request = CreateTransfer(sequence, address, write, capacity, info, tenBit, form);
                return new EncodedChannelRequest<TransferResult>(request.Encode(),
                    response => request.ParseResponse(response));
            }, TotalWait(info), result =>
            {
                VerifyTransferInfo(rate, result.Status);
            }, () => _ = ReadInfo()).ConfigureAwait(false);
            if (transfer.InfoError is not null || transfer.Result.Status is 0x0b or 0x13 or 0x14 or 0x15)
                _confirmedClock = null;
            if (transfer.InfoError is not null)
            {
                _pendingInfoCheck = () => VerifyTransferInfo(rate, transfer.Result.Status);
                _clockAfterInfoCheck = null;
                _setClockAfterInfoCheck = false;
            }
            return new I2cOperationResult(preparation, transfer.Result, transfer.InfoError);
        }
        catch
        {
            _confirmedClock = null;
            throw;
        }
        finally { _gate.Release(); }
    }

    private async Task<(TrackedChannelResult<ControlResult> Result, I2cInfo? Verified)>
        SetClockCoreAsync(I2cInfo before, uint rateHz)
    {
        I2cInfo? verified = null;
        bool clockWasSet = _clockSetThisSession;
        var clock = await _session.ExchangeAsync(_reportId, sequence =>
        {
            var request = ControlRequest.I2cClock(sequence, rateHz);
            return new EncodedChannelRequest<ControlResult>(request.Encode(),
                response => request.ParseResponse(response));
        }, TotalWait(before), result =>
        {
            verified = VerifyClockInfo(before, result, clockWasSet);
        }, () => _ = ReadInfo()).ConfigureAwait(false);
        if (clock.Result.Status != 0 || clock.InfoError is not null)
        {
            _confirmedClock = null;
            if (clock.InfoError is not null)
            {
                _pendingInfoCheck = () => _ = VerifyClockInfo(before, clock.Result, clockWasSet);
                _clockAfterInfoCheck = clock.Result.Status == 0 ? rateHz : null;
                _setClockAfterInfoCheck = clock.Result.Status == 0;
            }
        }
        else
        {
            _confirmedClock = rateHz;
            _clockSetThisSession = true;
        }
        return (clock, verified);
    }

    private static void ValidateRate(uint rateHz)
    {
        if (rateHz is 0 or > 1_000_000) throw new ArgumentOutOfRangeException(nameof(rateHz));
    }

    private void EnsureNoPendingInfo()
    {
        if (_pendingInfoCheck is not null)
            throw new InvalidOperationException("An I2C INFO check must be completed first");
    }

    private void EnsureClockEligible(I2cInfo info)
    {
        if (info.State is 1 or 2)
            throw new InvalidOperationException("I2C channel is inhibited or resetting");
        if (_clockSetThisSession && info.State == 3)
            throw SessionChanged("I2C clock state unexpectedly changed");
    }

    private void VerifyResetInfo(I2cInfo before, ControlResult result, bool clockWasSet)
    {
        I2cInfo snapshot = ReadInfo();
        if (snapshot.State == 3 && clockWasSet)
            throw SessionChanged("I2C clock state unexpectedly changed");
        if (result.Status != 0)
        {
            if (snapshot.State != 1) throw new IOException("I2C INFO does not confirm the inhibited channel");
            return;
        }
        if (snapshot.State is not (0 or 3) || snapshot.ClockHz != before.ClockHz
            || (before.State == 3 && snapshot.State != 3))
            throw new IOException("I2C INFO does not confirm the reset state and retained clock");
    }

    private I2cInfo VerifyClockInfo(I2cInfo before, ControlResult result, bool clockWasSet)
    {
        I2cInfo snapshot = ReadInfo();
        if (snapshot.State == 3 && (clockWasSet || result.Status == 0))
            throw SessionChanged("I2C clock state unexpectedly changed");
        if (result.Status != 0 && snapshot.State == 1) return snapshot;
        if (result.Status == 0x15
            || (result.Status != 0 && (snapshot.State != before.State || snapshot.ClockHz != before.ClockHz)))
            throw new IOException("I2C INFO does not confirm the retained clock");
        if (result.Status == 0 && (snapshot.State != 0 || snapshot.ClockHz != result.ClockHz))
            throw new IOException("I2C INFO does not confirm the clock command");
        return snapshot;
    }

    private void VerifyTransferInfo(uint rateHz, byte status)
    {
        I2cInfo snapshot = ReadInfo();
        if (snapshot.State == 3) throw SessionChanged("I2C clock state unexpectedly changed");
        if (snapshot.State == 1) return;
        if (status == 0x15)
            throw new IOException("I2C INFO does not confirm the inhibited channel");
        if (snapshot.State != 0 || snapshot.ClockHz != rateHz)
            throw new IOException("I2C INFO does not confirm channel readiness");
    }

    private I2cInfo ReadInfo()
    {
        try { return _information.ReadI2cInfo(_channel); }
        catch (SessionChangedException error)
        {
            _session.Invalidate(error);
            throw;
        }
    }

    private SessionChangedException SessionChanged(string message)
    {
        var error = new SessionChangedException(message);
        _session.Invalidate(error);
        return error;
    }

    private TimeSpan TotalWait(I2cInfo info) =>
        TimeSpan.FromMilliseconds(info.OperationMs)
        + _session.ResponseAllowance(info.MaxMessageSize, _deliveryAllowance) + TimeSpan.FromSeconds(30);

    private static I2cTransfer CreateTransfer(ushort sequence, int address, byte[] write,
        int readLength, I2cInfo info, bool tenBit, Form form) =>
        new(sequence, address, write, readLength, info, tenBit,
            countPrefixed: form == Form.Counted, readProbe: form == Form.ReadProbe);
}
