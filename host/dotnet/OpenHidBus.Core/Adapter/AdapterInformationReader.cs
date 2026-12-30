// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

using OpenHidBus.Protocol;

namespace OpenHidBus.Host;

public sealed partial class HostSession
{
    private sealed class AdapterInformationReader(HostSession session)
    {
        private readonly bool[] _readyClockObserved = new bool[32];
        private readonly (uint? Clock, long Revision)[] _spiClockObservations = new (uint?, long)[16];

        internal AdapterInformation ReadInformation(DiscoveryDeadline? discovery)
        {
            lock (session._gate)
            {
                session.EnsureOpen();
                var identity = DeviceIdentity.Parse(session.ReadFeature(session._reader, 0x01, discovery));
                EnsureSession(identity.SessionId);
                if (identity.I2cCount != session.Identity.I2cCount || identity.SpiCount != session.Identity.SpiCount)
                    throw session.InvalidateSession("Adapter channel declarations changed; rediscovery is required");
                CheckDiscoveryDeadline(discovery);
                session._reader.ValidateDeclaredReports(identity);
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
                return new AdapterInformation(identity, i2c.AsReadOnly(), spi.AsReadOnly(),
                    badI2c.AsReadOnly(), badSpi.AsReadOnly(), status);
            }
        }

        internal I2cInfo ReadI2cInfo(int channel)
        {
            lock (session._gate)
            {
                session.EnsureOpen();
                return ReadI2cInfoCore(session.Identity, channel);
            }
        }

        internal SpiInfo ReadSpiInfo(int channel)
        {
            lock (session._gate)
            {
                session.EnsureOpen();
                return ReadSpiInfoCore(session.Identity, channel);
            }
        }

        internal SpiInfo ReadSpiInfo(int channel, out long clockRevision)
        {
            lock (session._gate)
            {
                session.EnsureOpen();
                var info = ReadSpiInfoCore(session.Identity, channel);
                clockRevision = _spiClockObservations[channel].Revision;
                return info;
            }
        }

        internal SystemResetStatus ReadSystemStatus()
        {
            lock (session._gate)
            {
                session.EnsureOpen();
                return ReadStatus();
            }
        }

        private I2cInfo ReadI2cInfoCore(DeviceIdentity identity, int channel, DiscoveryDeadline? discovery = null)
        {
            var info = I2cInfo.Parse(
                session.ReadFeature(session._reader, identity.I2cInfoReportId(channel), discovery), channel);
            EnsureSession(info.SessionId);
            ObserveClockState(channel, info.State);
            return info;
        }

        private SpiInfo ReadSpiInfoCore(DeviceIdentity identity, int channel, DiscoveryDeadline? discovery = null)
        {
            var info = SpiInfo.Parse(
                session.ReadFeature(session._reader, identity.SpiInfoReportId(channel), discovery), channel);
            EnsureSession(info.SessionId);
            ObserveClockState(16 + channel, info.State);
            uint? readyClock = info.State == 0 ? info.ClockHz : null;
            ref var observation = ref _spiClockObservations[channel];
            if (observation.Clock != readyClock)
                observation = (readyClock, observation.Revision + 1);
            return info;
        }

        private SystemResetStatus ReadStatus(DiscoveryDeadline? discovery = null)
        {
            byte[] report = session.ReadFeature(session._reader, 0x02, discovery);
            if (report.Length != 64 || report[0] != 0x02 || report[1] > 1
                || report.AsSpan(2).IndexOfAnyExcept((byte)0) >= 0)
                throw new OhbpFormatException("Invalid System Reset status report");
            var status = (SystemResetStatus)report[1];
            if (status == SystemResetStatus.Rebooting && !session._rebootObserved)
            {
                session._rebootObserved = true;
                session.Unavailable?.Invoke(new SessionChangedException("Adapter is rebooting; rediscovery is required"));
            }
            return status;
        }

        private void EnsureSession(ushort sessionId)
        {
            if (sessionId != session.Identity.SessionId)
                throw session.InvalidateSession("Adapter session changed; rediscovery is required");
        }

        private void ObserveClockState(int channelIndex, byte state)
        {
            if (state == 3 && _readyClockObserved[channelIndex])
                throw session.InvalidateSession("Adapter clock state unexpectedly changed; rediscovery is required");
            if (state == 0) _readyClockObserved[channelIndex] = true;
        }
    }
}
