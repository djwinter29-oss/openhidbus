// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

use crate::{Error, FeatureReader, HostSession};
use openhidbus_protocol::{
    ChannelFamily, ControlRequest, ControlResult, Frames, I2cInfo, I2cRead, I2cTransfer,
    Reassembler, SpiConfiguration, SpiExchange, SpiInfo, SpiOptions,
};
use std::{io, time::Duration};

#[cfg(target_os = "linux")]
fn total_time() -> Duration {
    let time = rustix::time::clock_gettime(rustix::time::ClockId::Boottime);
    Duration::new(
        u64::try_from(time.tv_sec).expect("CLOCK_BOOTTIME is nonnegative"),
        u32::try_from(time.tv_nsec).expect("CLOCK_BOOTTIME nanoseconds are nonnegative"),
    )
}

#[cfg(target_os = "linux")]
pub(super) struct TotalDeadline(Duration);

#[cfg(not(target_os = "linux"))]
pub(super) struct TotalDeadline(std::time::Instant);

impl TotalDeadline {
    pub(super) fn new(allowance: Duration) -> Self {
        #[cfg(target_os = "linux")]
        {
            Self(total_time() + allowance)
        }
        #[cfg(not(target_os = "linux"))]
        {
            Self(std::time::Instant::now() + allowance)
        }
    }

    pub(super) fn remaining(&self) -> Option<Duration> {
        #[cfg(target_os = "linux")]
        {
            self.0
                .checked_sub(total_time())
                .filter(|value| !value.is_zero())
        }
        #[cfg(not(target_os = "linux"))]
        {
            self.0
                .checked_duration_since(std::time::Instant::now())
                .filter(|value| !value.is_zero())
        }
    }
}

#[cfg(all(test, target_os = "linux"))]
mod time_tests {
    use super::*;

    #[test]
    fn total_deadline_rejects_the_cutoff_and_accepts_future_time() {
        assert!(TotalDeadline(total_time()).remaining().is_none());
        assert!(
            TotalDeadline::new(Duration::from_secs(1))
                .remaining()
                .is_some()
        );
    }
}

/// A pending Input report prevents the supplied Output from being submitted.
pub enum StartOutcome {
    Input(Vec<u8>),
    Started,
    /// No Output was submitted; the host may attempt the handoff again.
    NotReady,
}

/// Ordered events from the active interrupt stream.
pub enum BackendEvent {
    Input(Vec<u8>),
    /// The report was delivered exactly once and cannot arrive again.
    /// If Input was already observed, this indicates whether the current or a
    /// stale END could have completed the request before that observation.
    OutputComplete {
        could_precede_input: bool,
    },
}

/// Upper bound on the adapter's interrupt polling interval required by the
/// protocol. HID APIs hide endpoint descriptors, so wait allowances use this
/// bound rather than a value read from the opened interface.
const REPORT_INTERVAL: Duration = Duration::from_millis(1);

/// Report transport with an atomic Input-versus-Output handoff.
///
/// The backend continuously reads Input, reports known loss and disconnect,
/// and preserves observed event order. `start_output` must not block and must
/// atomically return an already observed Input or `NotReady` without
/// submitting the supplied report, or initiate exactly one submission and
/// return `Started`. Later Input and the terminal result are returned through
/// `next_event`. Only one Output is outstanding. Successful completion
/// guarantees exactly-once delivery with no later arrival; errors make no
/// delivery claim. On timeout the backend continues tracking unresolved
/// submissions until terminal or closed. Each `next_event` call returns within
/// the requested duration.
///
/// Feature reads must be safe while the stream is active. These are backend
/// obligations; implementing this trait does not establish hardware evidence.
pub trait ChannelBackend: FeatureReader {
    /// Start the continuous Input stream.
    fn start_channel_input(&mut self) -> io::Result<()>;
    fn start_output(&mut self, report: &[u8; 64]) -> io::Result<StartOutcome>;
    fn next_event(&mut self, timeout: Duration) -> io::Result<Option<BackendEvent>>;
    /// Whether successive Output reports are established to arrive in
    /// submission order and at most once. Without that evidence the session
    /// rejects fragmented requests before any Output.
    fn ordered_fragment_delivery(&self) -> bool {
        false
    }
    /// Check for pending Output, observed Input or a known stream failure.
    /// A successful check alone does not exclude old host-buffered traffic.
    fn check_handover(&mut self) -> io::Result<()> {
        Err(io::Error::new(
            io::ErrorKind::Unsupported,
            "backend cannot check handover",
        ))
    }
}

#[derive(Debug)]
pub enum StreamError {
    Session(Error),
    Validation(openhidbus_protocol::Error),
    Blocked(&'static str),
    CompletionUnknown {
        cause: StreamFailure,
        delivery: OutputDelivery,
        info_error: Option<Box<Error>>,
    },
    AfterClock {
        clock: ControlResult,
        cause: Box<StreamError>,
    },
    AfterSpiPreparation {
        configuration: Option<ControlResult>,
        clock: Option<ControlResult>,
        cause: Box<StreamError>,
    },
}

#[derive(Debug)]
pub enum StreamFailure {
    Ordering(&'static str),
    Timeout,
    OutputSubmission(io::Error),
    Transport(io::Error),
    InvalidInput(openhidbus_protocol::Error),
    InvalidResponse(openhidbus_protocol::Error),
}

impl From<&'static str> for StreamFailure {
    fn from(reason: &'static str) -> Self {
        Self::Ordering(reason)
    }
}

impl core::fmt::Display for StreamFailure {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        match self {
            Self::Ordering(reason) => f.write_str(reason),
            Self::Timeout => f.write_str("total wait expired"),
            Self::OutputSubmission(error) => write!(f, "Output submission failed: {error}"),
            Self::Transport(error) => write!(f, "channel transport failed: {error}"),
            Self::InvalidInput(error) => write!(f, "invalid Input: {error}"),
            Self::InvalidResponse(error) => write!(f, "invalid response: {error}"),
        }
    }
}

impl std::error::Error for StreamFailure {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Self::OutputSubmission(error) | Self::Transport(error) => Some(error),
            Self::InvalidInput(error) | Self::InvalidResponse(error) => Some(error),
            Self::Ordering(_) | Self::Timeout => None,
        }
    }
}

/// Evidence for the current request, not for traffic from earlier owners.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum OutputDelivery {
    NotSubmitted,
    PartialMayHaveArrived,
    EndMayHaveArrived,
    EndDelivered,
}

impl core::fmt::Display for StreamError {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        match self {
            Self::Session(error) => write!(f, "{error}"),
            Self::Validation(error) => write!(f, "{error}"),
            Self::Blocked(reason) => f.write_str(reason),
            Self::CompletionUnknown {
                cause,
                delivery,
                info_error: None,
            } => write!(f, "completion unknown ({delivery:?}): {cause}"),
            Self::CompletionUnknown {
                cause,
                delivery,
                info_error: Some(info),
            } => write!(
                f,
                "completion unknown ({delivery:?}): {cause}; INFO read failed: {info}"
            ),
            Self::AfterClock { clock, cause } => write!(
                f,
                "clock command returned status {}; subsequent operation: {cause}",
                clock.status
            ),
            Self::AfterSpiPreparation { cause, .. } => write!(
                f,
                "SPI preparation completed in part; subsequent operation: {cause}"
            ),
        }
    }
}

impl std::error::Error for StreamError {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Self::Session(error) => Some(error),
            Self::Validation(error) => Some(error),
            Self::AfterClock { cause, .. } => Some(cause.as_ref()),
            Self::AfterSpiPreparation { cause, .. } => Some(cause.as_ref()),
            Self::CompletionUnknown { cause, .. } => Some(cause),
            _ => None,
        }
    }
}
impl From<Error> for StreamError {
    fn from(error: Error) -> Self {
        Self::Session(error)
    }
}
impl From<openhidbus_protocol::Error> for StreamError {
    fn from(error: openhidbus_protocol::Error) -> Self {
        Self::Validation(error)
    }
}

/// A conservatively serialized channel stream.
///
/// With unverified history matching responses, including OK, may be stale.
/// Uncertain traffic quarantines the channel stream. Requests are not retried.
pub struct TrackedSession<B: ChannelBackend> {
    session: HostSession<B>,
    previous: [u16; 32],
    quarantined: bool,
    input_quarantined: [bool; 32],
    pending: [Option<I2cPending>; 16],
    spi_pending: [Option<SpiPending>; 16],
    spi_ceiling: [Option<(u32, u32)>; 16],
    spi_polarities: [Option<u8>; 16],
    spi_reset_mismatch: [bool; 16],
    requires_reset: [bool; 32],
    verified_history: bool,
    clock_set: [bool; 32],
    delivery: OutputDelivery,
}

#[derive(Clone, Copy)]
enum I2cPending {
    Clock(u32),
    Fault { clock_was_set: bool },
    Reset { clock: u32, clock_was_set: bool },
    ResetFailed { clock: u32, clock_was_set: bool },
}

/// Caller-supplied evidence for a new session, not inferred from an open handle.
pub struct FreshSessionEvidence {
    /// A new session was established and no channel request has been sent in it.
    pub new_session_without_requests: bool,
    /// No earlier work can still execute, no reset is pending, and no old
    /// request, reset write, or mistakable Input can still arrive.
    pub no_old_traffic: bool,
}

/// Caller-supplied evidence for resuming an existing session after handover.
pub struct HandoverEvidence {
    /// The intended physical board and session are unchanged, and no other
    /// owner has sent requests or reset the adapter since the handover.
    pub same_board_and_exclusive: bool,
    /// Earlier requests, reset writes and mistakable Input cannot still arrive.
    pub no_old_traffic: bool,
}

/// Opaque, single-use, in-process channel history. This does not itself prove
/// that buffered traffic is absent or authenticate the returning board.
pub struct Handover {
    identity: openhidbus_protocol::DeviceIdentity,
    previous: [u16; 32],
    pending: [Option<I2cPending>; 16],
    spi_pending: [Option<SpiPending>; 16],
    spi_ceiling: [Option<(u32, u32)>; 16],
    spi_polarities: [Option<u8>; 16],
    spi_reset_mismatch: [bool; 16],
    requires_reset: [bool; 32],
    clock_set: [bool; 32],
    snapshots: HandoverSnapshots,
    invalidated: bool,
}

/// A failed handover keeps the original session and its restrictions.
pub struct HandoverFailure<B: ChannelBackend> {
    pub session: Box<TrackedSession<B>>,
    pub error: StreamError,
}

impl<B: ChannelBackend> core::fmt::Debug for HandoverFailure<B> {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.debug_struct("HandoverFailure")
            .field("error", &self.error)
            .finish_non_exhaustive()
    }
}

/// A failed import returns the token. A contradictory observation or a failed
/// stream check invalidates it and prevents later imports.
pub struct HandoverImportFailure {
    pub handover: Box<Handover>,
    pub error: StreamError,
}

impl core::fmt::Debug for HandoverImportFailure {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.debug_struct("HandoverImportFailure")
            .field("error", &self.error)
            .finish_non_exhaustive()
    }
}

#[derive(Clone, Copy)]
enum Channel {
    I2c(u8),
    Spi(u8),
}

#[derive(Clone, Copy)]
enum SpiPending {
    Configuration {
        config: SpiConfiguration,
        state: u8,
        clock: u32,
    },
    Clock {
        config: SpiConfiguration,
        clock: u32,
        ceiling: u32,
    },
    Fault {
        config: SpiConfiguration,
        clock: u32,
        clock_was_set: bool,
    },
    Reset {
        settings: SpiResetSettings,
        clock: u32,
        clock_was_set: bool,
    },
    ResetFailed {
        settings: SpiResetSettings,
        clock: u32,
        clock_was_set: bool,
    },
}

#[derive(Clone, Copy)]
enum SpiControl {
    Configuration(SpiConfiguration),
    Clock(u32),
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct SpiResetSettings {
    polarity: u8,
    settings: u8,
    post_delay: u16,
    word_delay: u8,
}

#[derive(Clone, Copy)]
struct I2cHandoverSnapshot {
    state: u8,
    clock: u32,
}

#[derive(Clone, Copy)]
struct SpiHandoverSnapshot {
    state: u8,
    clock: u32,
    settings: SpiResetSettings,
}

struct HandoverSnapshots {
    i2c: [Option<I2cHandoverSnapshot>; 16],
    spi: [Option<SpiHandoverSnapshot>; 16],
}

impl From<&SpiInfo> for SpiResetSettings {
    fn from(info: &SpiInfo) -> Self {
        Self {
            polarity: info.cs_polarity_mask,
            settings: info.settings,
            post_delay: info.post_transfer_delay_us,
            word_delay: info.word_delay_us,
        }
    }
}

impl<B: ChannelBackend + crate::SystemResetWriter> TrackedSession<B> {
    /// Consume this session before explicitly requesting an adapter reboot.
    /// Prior or pending channel Output can still arrive; the caller must
    /// exclude it before using the returning adapter.
    pub fn request_system_reset(
        mut self,
        authorization: crate::SystemResetAuthorization,
    ) -> Result<crate::SystemResetOutcome, crate::ResetFailure<Self>> {
        match self.session.perform_system_reset(authorization) {
            Ok(outcome) => Ok(outcome),
            Err(error) => Err(crate::ResetFailure {
                session: Box::new(self),
                error,
            }),
        }
    }
}

impl<B: ChannelBackend> TrackedSession<B> {
    /// Enable unverified channel I/O. `previous` supplies the initial sequence
    /// per I²C channel followed by each SPI channel; it is not proof of history.
    /// The caller must not discard a known outstanding INFO check or channel
    /// restriction when taking over. This API cannot import those checks; in
    /// that case do not use it in the same session.
    pub fn unverified(
        mut session: HostSession<B>,
        previous: [u16; 32],
    ) -> Result<Self, StreamError> {
        if session.reboot_observed {
            return Err(Error::SessionChanged.into());
        }
        if session.read_system_status()? != openhidbus_protocol::SystemStatus::Ready {
            return Err(StreamError::Blocked("adapter is rebooting"));
        }

        session
            .reader
            .start_channel_input()
            .map_err(|error| StreamError::Session(Error::Transport(error)))?;
        Ok(Self {
            session,
            previous,
            quarantined: false,
            input_quarantined: [false; 32],
            pending: [None; 16],
            spi_pending: [None; 16],
            spi_ceiling: [None; 16],
            spi_polarities: [None; 16],
            spi_reset_mismatch: [false; 16],
            requires_reset: [false; 32],
            verified_history: false,
            clock_set: [false; 32],
            delivery: OutputDelivery::NotSubmitted,
        })
    }

    /// Start tracking a caller-proven fresh session. The caller must exclusively
    /// own the interface and independently establish the stated evidence;
    /// identity, an empty queue, quiet time and opening a handle are not proof.
    /// Earlier unresolved physical outcomes remain unknown.
    pub fn fresh_with_evidence(
        session: HostSession<B>,
        evidence: FreshSessionEvidence,
    ) -> Result<Self, StreamError> {
        if !evidence.new_session_without_requests || !evidence.no_old_traffic {
            return Err(StreamError::Blocked("fresh session evidence is incomplete"));
        }
        let mut tracked = Self::unverified(session, [0; 32])?;
        let information = tracked.session.read_information()?;
        if information.system_status != openhidbus_protocol::SystemStatus::Ready {
            return Err(StreamError::Blocked("adapter is rebooting"));
        }
        for info in information.i2c {
            if !matches!(info?.state, 1 | 3) {
                return Err(StreamError::Blocked(
                    "I2C state contradicts fresh session evidence",
                ));
            }
        }
        for info in information.spi {
            if !matches!(info?.state, 1 | 3) {
                return Err(StreamError::Blocked(
                    "SPI state contradicts fresh session evidence",
                ));
            }
        }
        tracked.verified_history = true;
        Ok(tracked)
    }

    fn validate_handover_information(&mut self) -> Result<HandoverSnapshots, StreamError> {
        let information = self.information()?;
        if information.system_status != openhidbus_protocol::SystemStatus::Ready {
            return Err(StreamError::Blocked("adapter is rebooting"));
        }
        let mut snapshots = HandoverSnapshots {
            i2c: [None; 16],
            spi: [None; 16],
        };
        for (index, info) in information.i2c.into_iter().enumerate() {
            let info = info?;
            if info.state == 2 {
                return Err(StreamError::Blocked("an I2C channel is resetting"));
            }
            snapshots.i2c[index] = Some(I2cHandoverSnapshot {
                state: info.state,
                clock: info.clock_hz,
            });
        }
        for (index, info) in information.spi.into_iter().enumerate() {
            let info = info?;
            if info.state == 2 {
                return Err(StreamError::Blocked("an SPI channel is resetting"));
            }
            snapshots.spi[index] = Some(SpiHandoverSnapshot {
                state: info.state,
                clock: info.clock_hz,
                settings: SpiResetSettings::from(&info),
            });
        }
        Ok(snapshots)
    }

    /// Close this synchronized session and preserve its channel history in an
    /// opaque in-process token. A subsequent owner must independently exclude
    /// old buffered traffic and confirm the same physical board and session.
    pub fn handover(mut self) -> Result<Handover, HandoverFailure<B>> {
        let check =
            if !self.verified_history || self.quarantined || self.input_quarantined.contains(&true)
            {
                Err(StreamError::Blocked(
                    "handover requires synchronized verified history",
                ))
            } else {
                self.validate_handover_information().and_then(|snapshots| {
                    self.session
                        .reader
                        .check_handover()
                        .map(|()| snapshots)
                        .map_err(|error| StreamError::Session(Error::Transport(error)))
                })
            };
        let snapshots = match check {
            Ok(snapshots) => snapshots,
            Err(error) => {
                return Err(HandoverFailure {
                    session: Box::new(self),
                    error,
                });
            }
        };
        let handover = Handover {
            identity: self.session.identity.clone(),
            previous: self.previous,
            pending: self.pending,
            spi_pending: self.spi_pending,
            spi_ceiling: self.spi_ceiling,
            spi_polarities: self.spi_polarities,
            spi_reset_mismatch: self.spi_reset_mismatch,
            requires_reset: self.requires_reset,
            clock_set: self.clock_set,
            snapshots,
            invalidated: false,
        };
        drop(self);
        Ok(handover)
    }

    /// Resume a trusted in-process handover. Evidence is supplied by the
    /// caller; opening a handle or matching Identity does not establish it.
    pub fn from_handover(
        session: HostSession<B>,
        mut handover: Handover,
        evidence: HandoverEvidence,
    ) -> Result<Self, HandoverImportFailure> {
        let attempt = (|| {
            if !evidence.same_board_and_exclusive || !evidence.no_old_traffic {
                return Err(StreamError::Blocked("handover evidence is incomplete"));
            }
            if handover.invalidated {
                return Err(StreamError::Blocked("handover history is invalidated"));
            }
            if session.identity != handover.identity {
                return Err(StreamError::Session(Error::SessionChanged));
            }
            let mut tracked = Self::unverified(session, handover.previous)?;
            tracked.pending = handover.pending;
            tracked.spi_pending = handover.spi_pending;
            tracked.spi_ceiling = handover.spi_ceiling;
            tracked.spi_polarities = handover.spi_polarities;
            tracked.spi_reset_mismatch = handover.spi_reset_mismatch;
            tracked.requires_reset = handover.requires_reset;
            tracked.clock_set = handover.clock_set;
            tracked.verified_history = true;
            let current = match tracked.validate_handover_information() {
                Err(error @ StreamError::Session(Error::SessionChanged)) => {
                    handover.invalidated = true;
                    return Err(error);
                }
                result => result?,
            };
            for index in 0..16 {
                if let (Some(previous), Some(now)) =
                    (handover.snapshots.i2c[index], current.i2c[index])
                    && (previous.clock != now.clock || (previous.state == 1 && now.state != 1))
                {
                    handover.invalidated = true;
                    return Err(StreamError::Blocked(
                        "I2C state or clock changed during handover",
                    ));
                }
                if let (Some(previous), Some(now)) =
                    (handover.snapshots.spi[index], current.spi[index])
                    && (previous.clock != now.clock
                        || previous.settings != now.settings
                        || (previous.state == 1 && now.state != 1))
                {
                    handover.invalidated = true;
                    return Err(StreamError::Blocked(
                        "SPI state or settings changed during handover",
                    ));
                }
            }
            if let Err(error) = tracked.session.reader.check_handover() {
                handover.invalidated = true;
                return Err(StreamError::Session(Error::Transport(error)));
            }
            Ok(tracked)
        })();
        attempt.map_err(|error| HandoverImportFailure {
            handover: Box::new(handover),
            error,
        })
    }

    pub fn information(&mut self) -> Result<crate::AdapterInformation, Error> {
        let information = self.session.read_information()?;
        if information.system_status == openhidbus_protocol::SystemStatus::Rebooting {
            self.session.invalidated = true;
            return Ok(information);
        }
        for (index, info) in information.i2c.iter().enumerate() {
            if let Ok(info) = info {
                self.check_history_state(index, info.state)?;
            }
        }
        for (index, info) in information.spi.iter().enumerate() {
            if let Ok(info) = info {
                self.observe_spi_clock(index, info)?;
            }
        }
        Ok(information)
    }

    pub fn i2c(&mut self, channel: u8) -> Result<I2cChannel<'_, B>, StreamError> {
        self.session.identity.i2c_info_id(channel)?;
        if self.quarantined {
            return Err(StreamError::Blocked("channel stream is quarantined"));
        }
        Ok(I2cChannel {
            session: self,
            channel,
        })
    }

    /// Create an automatic-select SPI handle using caller-supplied board facts.
    pub fn spi(
        &mut self,
        channel: u8,
        safety: SpiBoardSafety,
    ) -> Result<SpiChannel<'_, B>, StreamError> {
        self.session.identity.spi_info_id(channel)?;
        if self.quarantined {
            return Err(StreamError::Blocked("channel stream is quarantined"));
        }
        if !safety.no_external_selects {
            return Err(StreamError::Blocked(
                "external selects require a coordinator, which is not implemented",
            ));
        }
        let info = self.session.read_spi_info(channel)?;
        if (u16::from(safety.polarity_mask) >> info.cs_count) != 0 {
            return Err(StreamError::Blocked(
                "board polarity mask exceeds the advertised select count",
            ));
        }
        let existing = &mut self.spi_polarities[usize::from(channel)];
        if existing.is_some_and(|mask| mask != safety.polarity_mask) {
            return Err(StreamError::Blocked(
                "board polarity conflicts with the channel's existing mask",
            ));
        }
        *existing = Some(safety.polarity_mask);
        Ok(SpiChannel {
            session: self,
            channel,
            safety,
        })
    }

    fn sequence(&mut self, channel: usize) -> u16 {
        let next = self.previous[channel].wrapping_add(1);
        self.previous[channel] = if next == 0 { 1 } else { next };
        self.previous[channel]
    }

    fn check_history_state(&mut self, channel: usize, state: u8) -> Result<(), Error> {
        if (state == 3 && self.clock_set[channel])
            || (self.verified_history && state == 0 && !self.clock_set[channel])
        {
            self.session.invalidated = true;
            return Err(Error::SessionChanged);
        }
        if state == 0 {
            self.clock_set[channel] = true;
        }
        Ok(())
    }

    fn observe_spi_clock(&mut self, channel: usize, info: &SpiInfo) -> Result<(), Error> {
        self.check_history_state(16 + channel, info.state)?;
        if self.spi_ceiling[channel].is_some_and(|(_, clock)| clock != info.clock_hz)
            || info.state != 0
        {
            self.spi_ceiling[channel] = None;
        }
        Ok(())
    }

    fn unknown(&mut self, channel: Channel, cause: impl Into<StreamFailure>) -> StreamError {
        self.quarantined = true;
        self.diagnose_unknown(channel, cause)
    }

    fn input_unknown(&mut self, channel: Channel, cause: impl Into<StreamFailure>) -> StreamError {
        let index = match channel {
            Channel::I2c(index) => usize::from(index),
            Channel::Spi(index) => 16 + usize::from(index),
        };
        self.input_quarantined[index] = true;
        self.diagnose_unknown(channel, cause)
    }

    fn diagnose_unknown(
        &mut self,
        channel: Channel,
        cause: impl Into<StreamFailure>,
    ) -> StreamError {
        let info_error = match channel {
            Channel::I2c(index) => self.session.read_i2c_info(index).map(|_| ()),
            Channel::Spi(index) => self.session.read_spi_info(index).map(|_| ()),
        }
        .err()
        .map(Box::new);
        StreamError::CompletionUnknown {
            cause: cause.into(),
            delivery: self.delivery,
            info_error,
        }
    }

    /// Identify unsolicited Input by the report IDs declared for this interface.
    fn quarantine_unsolicited_input(&mut self, report: &[u8]) -> bool {
        let Some(&id) = report.first() else {
            return false;
        };
        let identity = &self.session.identity;
        for (offset, base) in [
            (0, identity.i2c_info_id(0).ok()),
            (16, identity.spi_info_id(0).ok()),
        ] {
            let Some(number) = base.and_then(|base| id.checked_sub(base + 1)) else {
                continue;
            };
            if number % 2 != 0 {
                continue;
            }
            let channel = number / 2;
            let advertised = if offset == 0 {
                channel < identity.i2c_count
            } else {
                channel < identity.spi_count
            };
            if advertised {
                self.input_quarantined[offset + usize::from(channel)] = true;
                return true;
            }
        }
        false
    }

    fn exchange(
        &mut self,
        channel: Channel,
        max_message_size: u16,
        operation_ms: u16,
        request: &[u8],
        validate: impl Fn(&[u8]) -> Result<(), openhidbus_protocol::Error>,
    ) -> Result<Vec<u8>, StreamError> {
        self.session
            .check_session(self.session.identity.session_id)?;
        if self.quarantined {
            return Err(StreamError::Blocked("channel stream is quarantined"));
        }
        let (report_id, channel_index) = match channel {
            Channel::I2c(index) => (
                self.session.identity.i2c_info_id(index)? + 1,
                usize::from(index),
            ),
            Channel::Spi(index) => (
                self.session.identity.spi_info_id(index)? + 1,
                16 + usize::from(index),
            ),
        };
        if self.input_quarantined[channel_index] {
            return Err(StreamError::Blocked(
                "channel quarantined after unexpected Input",
            ));
        }
        let maximum = usize::from(max_message_size);
        let frames: Vec<_> = Frames::new(report_id, request, maximum)?.collect();
        if frames.len() > 1 && !self.session.reader.ordered_fragment_delivery() {
            return Err(StreamError::Blocked(
                "backend does not establish ordered delivery for fragmented Output",
            ));
        }
        let max_frames = maximum.div_ceil(60) as u32;
        let channel_count =
            u32::from(self.session.identity.i2c_count) + u32::from(self.session.identity.spi_count);
        let allowance = REPORT_INTERVAL * (max_frames * (channel_count + 1))
            + Duration::from_millis(u64::from(operation_ms) + 100)
            + Duration::from_secs(30);
        let deadline = TotalDeadline::new(allowance);
        let mut storage = [0; 1022];
        let mut reassembler = Reassembler::new(report_id, maximum, &mut storage)?;
        let mut response: Option<Vec<u8>> = None;
        self.delivery = OutputDelivery::NotSubmitted;
        for (index, frame) in frames.iter().enumerate() {
            let end = index + 1 == frames.len();
            loop {
                if deadline.remaining().is_none() {
                    return Err(self.unknown(channel, StreamFailure::Timeout));
                }
                match self.session.reader.start_output(frame) {
                    Ok(StartOutcome::Started) => {
                        self.delivery = if end {
                            OutputDelivery::EndMayHaveArrived
                        } else {
                            OutputDelivery::PartialMayHaveArrived
                        };
                        break;
                    }
                    Ok(StartOutcome::Input(report)) => {
                        if report.first() == Some(&report_id) {
                            return Err(
                                self.input_unknown(channel, "Input observed before Output handoff")
                            );
                        }
                        if !self.quarantine_unsolicited_input(&report) {
                            return Err(self.unknown(channel, "Input report cannot be attributed"));
                        }
                    }
                    Ok(StartOutcome::NotReady) => {
                        std::thread::sleep(Duration::from_micros(100));
                    }
                    Err(error) => {
                        self.delivery = if end {
                            OutputDelivery::EndMayHaveArrived
                        } else {
                            OutputDelivery::PartialMayHaveArrived
                        };
                        return Err(self.unknown(channel, StreamFailure::OutputSubmission(error)));
                    }
                }
            }
            let mut observed_input = false;
            loop {
                let remaining = match deadline.remaining() {
                    Some(value) => value,
                    _ => return Err(self.unknown(channel, StreamFailure::Timeout)),
                };
                let event = match self
                    .session
                    .reader
                    .next_event(remaining.min(Duration::from_millis(10)))
                {
                    Ok(Some(event)) => event,
                    Ok(None) => continue,
                    Err(error) => {
                        return Err(self.unknown(channel, StreamFailure::Transport(error)));
                    }
                };
                if deadline.remaining().is_none() {
                    if end && matches!(event, BackendEvent::OutputComplete { .. }) {
                        self.delivery = OutputDelivery::EndDelivered;
                    }
                    return Err(self.unknown(channel, StreamFailure::Timeout));
                }
                match event {
                    BackendEvent::OutputComplete {
                        could_precede_input,
                    } => {
                        if end {
                            self.delivery = OutputDelivery::EndDelivered;
                        }
                        if observed_input && !could_precede_input {
                            return Err(self
                                .unknown(channel, "response predates any possible END delivery"));
                        }
                        break;
                    }
                    BackendEvent::Input(report) => {
                        if report.first() != Some(&report_id) {
                            if self.quarantine_unsolicited_input(&report) {
                                continue;
                            }
                            return Err(self.unknown(channel, "Input report cannot be attributed"));
                        }
                        if !end || response.is_some() {
                            return Err(self.unknown(
                                channel,
                                "unexpected Input before END or after a response",
                            ));
                        }
                        observed_input = true;
                        match reassembler.feed(&report) {
                            Ok(Some(bytes)) => {
                                if let Err(error) = validate(bytes) {
                                    return Err(self
                                        .unknown(channel, StreamFailure::InvalidResponse(error)));
                                }
                                response = Some(bytes.to_vec());
                            }
                            Ok(None) => {}
                            Err(error) => {
                                return Err(
                                    self.unknown(channel, StreamFailure::InvalidInput(error))
                                );
                            }
                        }
                    }
                }
            }
        }
        if let Some(response) = response {
            return Ok(response);
        }
        loop {
            let remaining = match deadline.remaining() {
                Some(value) => value,
                _ => return Err(self.unknown(channel, StreamFailure::Timeout)),
            };
            let event = self
                .session
                .reader
                .next_event(remaining.min(Duration::from_millis(10)));
            if deadline.remaining().is_none() {
                return Err(self.unknown(channel, StreamFailure::Timeout));
            }
            match event {
                Ok(Some(BackendEvent::Input(report))) => {
                    if report.first() != Some(&report_id) {
                        if self.quarantine_unsolicited_input(&report) {
                            continue;
                        }
                        return Err(self.unknown(channel, "Input report cannot be attributed"));
                    }
                    match reassembler.feed(&report) {
                        Ok(Some(bytes)) => {
                            if let Err(error) = validate(bytes) {
                                return Err(self.input_unknown(
                                    channel,
                                    StreamFailure::InvalidResponse(error),
                                ));
                            }
                            return Ok(bytes.to_vec());
                        }
                        Ok(None) => {}
                        Err(error) => {
                            return Err(
                                self.input_unknown(channel, StreamFailure::InvalidInput(error))
                            );
                        }
                    }
                }
                Ok(Some(BackendEvent::OutputComplete { .. })) => {
                    return Err(self.unknown(channel, "unexpected Output completion"));
                }
                Ok(None) => continue,
                Err(error) => {
                    return Err(self.unknown(channel, StreamFailure::Transport(error)));
                }
            }
        }
    }
}

/// A clock response is present only if a clock command was sent.
#[derive(Debug)]
pub struct I2cOperationResult {
    pub clock: Option<ControlResult>,
    pub transfer: Option<BusTransferResult>,
    pub info_error: Option<Error>,
}

/// A reset response and its separate post-command INFO check.
#[derive(Debug)]
pub struct ChannelResetResult {
    pub response: ControlResult,
    pub info_error: Option<Error>,
}

/// A clock response and its separate post-command INFO check.
#[derive(Debug)]
pub struct ClockResult {
    pub response: ControlResult,
    pub info_error: Option<Error>,
}

#[derive(Debug, Eq, PartialEq)]
pub struct BusTransferResult {
    pub status: u8,
    pub write_count: Option<u16>,
    pub read_data: Vec<u8>,
}

/// One handle borrowing the session; one request at a time is admitted.
pub struct I2cChannel<'a, B: ChannelBackend> {
    session: &'a mut TrackedSession<B>,
    channel: u8,
}

impl<B: ChannelBackend> I2cChannel<'_, B> {
    /// Read a snapshot; this does not satisfy a pending post-command check.
    pub fn read_info(&mut self) -> Result<openhidbus_protocol::I2cInfo, Error> {
        let info = self.session.session.read_i2c_info(self.channel)?;
        self.session
            .check_history_state(usize::from(self.channel), info.state)?;
        Ok(info)
    }

    /// Perform one transaction. Nonempty write and read are one combined transfer.
    /// This explicitly unverified history may produce a stale matching result.
    /// A `None` rate uses the current validated channel clock.
    pub fn transfer(
        &mut self,
        address: u16,
        ten_bit: bool,
        write: &[u8],
        read: I2cRead,
        rate_hz: impl Into<Option<u32>>,
    ) -> Result<I2cOperationResult, StreamError> {
        if write.is_empty() && read == I2cRead::Bytes(0) {
            return Err(StreamError::Blocked(
                "use an explicit write-direction probe",
            ));
        }
        self.transfer_inner(address, ten_bit, write, read, rate_hz.into())
    }

    pub fn read(
        &mut self,
        address: u16,
        ten_bit: bool,
        length: u16,
        rate_hz: impl Into<Option<u32>>,
    ) -> Result<I2cOperationResult, StreamError> {
        self.transfer(address, ten_bit, &[], I2cRead::Bytes(length), rate_hz)
    }

    pub fn write(
        &mut self,
        address: u16,
        ten_bit: bool,
        bytes: &[u8],
        rate_hz: impl Into<Option<u32>>,
    ) -> Result<I2cOperationResult, StreamError> {
        self.transfer(address, ten_bit, bytes, I2cRead::Bytes(0), rate_hz)
    }

    /// One combined transaction; neither phase is retried or split.
    pub fn write_read(
        &mut self,
        address: u16,
        ten_bit: bool,
        bytes: &[u8],
        length: u16,
        rate_hz: impl Into<Option<u32>>,
    ) -> Result<I2cOperationResult, StreamError> {
        if bytes.is_empty() || length == 0 {
            return Err(StreamError::Blocked(
                "combined I2C requires a nonempty write and read",
            ));
        }
        self.transfer(address, ten_bit, bytes, I2cRead::Bytes(length), rate_hz)
    }
}

/// Caller-supplied board facts; neither INFO nor the host can verify these.
#[derive(Clone, Copy, Debug)]
pub struct SpiBoardSafety {
    pub polarity_mask: u8,
    /// True only when no external selects can affect this channel.
    pub no_external_selects: bool,
}

/// Peer results have unverified attribution. In particular, `INTERNAL` does
/// not establish that clocks have stopped or that a physical outcome is known.
#[derive(Debug)]
pub struct SpiOperationResult {
    pub configuration: Option<ControlResult>,
    pub clock: Option<ControlResult>,
    pub transfer: Option<BusTransferResult>,
    pub info_error: Option<Error>,
}

/// An SPI control response and its separate post-command INFO check.
#[derive(Debug)]
pub struct SpiControlResult {
    pub response: ControlResult,
    pub info_error: Option<Error>,
}

/// Automatic-select SPI, with caller-asserted board-wide polarity and no external selects.
pub struct SpiChannel<'a, B: ChannelBackend> {
    session: &'a mut TrackedSession<B>,
    channel: u8,
    safety: SpiBoardSafety,
}

fn spi_configuration(info: &SpiInfo) -> SpiConfiguration {
    SpiConfiguration {
        cs_polarity_mask: info.cs_polarity_mask,
        settings: info.settings,
        post_transfer_delay_us: info.post_transfer_delay_us,
        word_delay_us: if info.word_delay_us == 0xff {
            0
        } else {
            info.word_delay_us
        },
    }
}

impl<B: ChannelBackend> SpiChannel<'_, B> {
    /// Read a snapshot; this does not satisfy a pending post-command check.
    pub fn read_info(&mut self) -> Result<SpiInfo, Error> {
        let info = self.session.session.read_spi_info(self.channel)?;
        self.session
            .observe_spi_clock(usize::from(self.channel), &info)?;
        Ok(info)
    }

    fn check_info(&mut self) -> Result<SpiInfo, Error> {
        let pending = self.session.spi_pending[usize::from(self.channel)].ok_or(
            Error::InvalidReport(openhidbus_protocol::Error("no INFO check is pending")),
        )?;
        let info = self.read_info()?;
        if let SpiPending::Reset {
            settings,
            clock,
            clock_was_set,
        }
        | SpiPending::ResetFailed {
            settings,
            clock,
            clock_was_set,
        } = pending
        {
            if info.state == 3 && clock_was_set {
                self.session.session.invalidated = true;
                return Err(Error::SessionChanged);
            }
            if SpiResetSettings::from(&info) != settings {
                if matches!(pending, SpiPending::Reset { .. }) {
                    self.session.spi_reset_mismatch[usize::from(self.channel)] = true;
                    self.session.requires_reset[16 + usize::from(self.channel)] = true;
                }
                return Err(Error::InvalidReport(openhidbus_protocol::Error(
                    "SPI reset INFO settings mismatch",
                )));
            }
            let expected_state = if matches!(pending, SpiPending::ResetFailed { .. }) {
                1
            } else if clock_was_set {
                0
            } else {
                3
            };
            if info.state != expected_state || info.clock_hz != clock {
                return Err(Error::InvalidReport(openhidbus_protocol::Error(
                    "SPI reset INFO state or clock mismatch",
                )));
            }
            self.session.spi_pending[usize::from(self.channel)] = None;
            if matches!(pending, SpiPending::Reset { .. }) {
                self.session.requires_reset[16 + usize::from(self.channel)] = false;
            }
            return Ok(info);
        }
        let (config, clock, expected_state, clock_was_set) = match pending {
            SpiPending::Configuration {
                config,
                state,
                clock,
            } => (config, clock, Some(state), state != 3),
            SpiPending::Clock { config, clock, .. } => (config, clock, Some(0), true),
            SpiPending::Fault {
                config,
                clock,
                clock_was_set,
            } => (config, clock, None, clock_was_set),
            SpiPending::Reset { .. } | SpiPending::ResetFailed { .. } => unreachable!(),
        };
        if info.state == 3 && clock_was_set {
            self.session.session.invalidated = true;
            return Err(Error::SessionChanged);
        }
        if spi_configuration(&info) != config
            || info.clock_hz != clock
            || expected_state.is_some_and(|state| state != info.state)
        {
            return Err(Error::InvalidReport(openhidbus_protocol::Error(
                "SPI INFO does not match the committed or retained settings",
            )));
        }
        if let SpiPending::Clock { ceiling, clock, .. } = pending {
            self.session.spi_ceiling[usize::from(self.channel)] = Some((ceiling, clock));
        }
        self.session.spi_pending[usize::from(self.channel)] = None;
        Ok(info)
    }

    /// Retry the outstanding INFO check without sending the committed command again.
    pub fn retry_info_check(&mut self) -> Result<(), Error> {
        if self.session.spi_reset_mismatch[usize::from(self.channel)] {
            return Err(Error::Blocked(
                "SPI reset settings mismatch prohibits reuse in this session",
            ));
        }
        self.check_info().map(|_| ())
    }

    /// Explicitly reset a synchronized SPI channel. The caller must establish
    /// that reset and any resulting pin changes are safe for the attached board.
    pub fn reset(&mut self, safe_to_attempt: bool) -> Result<ChannelResetResult, StreamError> {
        let channel = usize::from(self.channel);
        let index = 16 + channel;
        if !self.session.verified_history {
            return Err(StreamError::Blocked(
                "SPI reset requires verified session history",
            ));
        }
        if !safe_to_attempt {
            return Err(StreamError::Blocked(
                "SPI reset safety has not been established",
            ));
        }
        if self.session.spi_reset_mismatch[channel] {
            return Err(StreamError::Blocked(
                "SPI reset settings mismatch prohibits reuse in this session",
            ));
        }
        if self.session.spi_pending[channel].is_some() {
            return Err(StreamError::Blocked(
                "an SPI INFO check must be completed first",
            ));
        }
        let info = self.session.session.read_spi_info(self.channel)?;
        if info.cs_polarity_mask != self.safety.polarity_mask {
            return Err(StreamError::Blocked(
                "SPI reset conflicts with the trusted board polarity",
            ));
        }
        let clock_was_set = self.session.clock_set[index];
        self.session.check_history_state(index, info.state)?;
        if info.state == 2 {
            return Err(StreamError::Blocked("SPI channel is resetting"));
        }
        let seq = self.session.sequence(index);
        let command = ControlRequest::reset(seq, ChannelFamily::Spi)?;
        let mut bytes = [0; 10];
        let length = command.encode(&mut bytes)?;
        let response = self.session.exchange(
            Channel::Spi(self.channel),
            info.max_message_size,
            info.operation_ms,
            &bytes[..length],
            |data| command.parse_response(data).map(|_| ()),
        )?;
        let response = command.parse_response(&response)?;
        let info_error = if response.status == 0 || matches!(response.status, 0x13..=0x15) {
            if response.status != 0 {
                self.session.requires_reset[index] = true;
            }
            let settings = SpiResetSettings::from(&info);
            self.session.spi_pending[channel] = Some(if response.status == 0 {
                SpiPending::Reset {
                    settings,
                    clock: info.clock_hz,
                    clock_was_set,
                }
            } else {
                SpiPending::ResetFailed {
                    settings,
                    clock: info.clock_hz,
                    clock_was_set,
                }
            });
            self.check_info().err()
        } else {
            None
        };
        Ok(ChannelResetResult {
            response,
            info_error,
        })
    }

    fn eligible_info(&mut self) -> Result<SpiInfo, StreamError> {
        if self.session.requires_reset[16 + usize::from(self.channel)] {
            return Err(StreamError::Blocked(
                "SPI channel requires a verified reset",
            ));
        }
        if self.session.spi_pending[usize::from(self.channel)].is_some() {
            return Err(StreamError::Blocked(
                "an SPI INFO check must be completed first",
            ));
        }
        let info = self.read_info()?;
        if matches!(info.state, 1 | 2) {
            return Err(StreamError::Blocked(
                "SPI channel is inhibited or resetting",
            ));
        }
        Ok(info)
    }

    fn validate_configuration(&self, configuration: SpiConfiguration) -> Result<(), StreamError> {
        if configuration.cs_polarity_mask != self.safety.polarity_mask {
            return Err(StreamError::Blocked(
                "SPI configuration conflicts with the trusted board polarity",
            ));
        }
        Ok(())
    }

    fn execute_control(
        &mut self,
        info: &SpiInfo,
        control: SpiControl,
    ) -> Result<(SpiControlResult, Option<SpiInfo>), StreamError> {
        let index = 16 + usize::from(self.channel);
        if matches!(control, SpiControl::Clock(_)) {
            self.session.spi_ceiling[usize::from(self.channel)] = None;
        }
        let seq = self.session.sequence(index);
        let command = match control {
            SpiControl::Configuration(configuration) => {
                ControlRequest::configure_spi(seq, configuration, info)?
            }
            SpiControl::Clock(ceiling_hz) => ControlRequest::spi_clock(seq, ceiling_hz, info)?,
        };
        let mut bytes = [0; 15];
        let length = command.encode(&mut bytes)?;
        let response = self.session.exchange(
            Channel::Spi(self.channel),
            info.max_message_size,
            info.operation_ms,
            &bytes[..length],
            |data| command.parse_response(data).map(|_| ()),
        )?;
        let response = command.parse_response(&response)?;
        if matches!(control, SpiControl::Clock(_)) && response.status == 0 {
            self.session.clock_set[index] = true;
        }
        if response.status == 0x15 {
            self.session.requires_reset[index] = true;
        }
        if response.status != 0 && !matches!(response.status, 0x13..=0x15) {
            return Ok((
                SpiControlResult {
                    response,
                    info_error: None,
                },
                None,
            ));
        }
        self.session.spi_pending[usize::from(self.channel)] = Some(if response.status != 0 {
            SpiPending::Fault {
                config: spi_configuration(info),
                clock: info.clock_hz,
                clock_was_set: info.state != 3,
            }
        } else {
            match control {
                SpiControl::Configuration(config) => SpiPending::Configuration {
                    config,
                    state: info.state,
                    clock: info.clock_hz,
                },
                SpiControl::Clock(ceiling) => SpiPending::Clock {
                    config: spi_configuration(info),
                    clock: response
                        .clock_hz
                        .ok_or_else(|| StreamError::AfterSpiPreparation {
                            configuration: None,
                            clock: Some(response),
                            cause: Box::new(StreamError::Blocked(
                                "successful SPI clock response has no clock",
                            )),
                        })?,
                    ceiling,
                },
            }
        });
        Ok(match self.check_info() {
            Ok(after) => (
                SpiControlResult {
                    response,
                    info_error: None,
                },
                Some(after),
            ),
            Err(error) => (
                SpiControlResult {
                    response,
                    info_error: Some(error),
                },
                None,
            ),
        })
    }

    /// Set all SPI configuration fields once. A later exchange still captures
    /// and checks its own configuration; this call does not reserve settings.
    pub fn set_config(
        &mut self,
        configuration: SpiConfiguration,
    ) -> Result<SpiControlResult, StreamError> {
        self.validate_configuration(configuration)?;
        let info = self.eligible_info()?;
        let _ = ControlRequest::configure_spi(1, configuration, &info)?;
        self.execute_control(&info, SpiControl::Configuration(configuration))
            .map(|(result, _)| result)
    }

    /// Set the clock once. A later exchange checks whether it can reuse this clock.
    pub fn set_clock(&mut self, ceiling_hz: u32) -> Result<SpiControlResult, StreamError> {
        let info = self.eligible_info()?;
        if info.cs_polarity_mask != self.safety.polarity_mask {
            return Err(StreamError::Blocked(
                "SPI clock conflicts with trusted board polarity",
            ));
        }
        let _ = ControlRequest::spi_clock(1, ceiling_hz, &info)?;
        self.execute_control(&info, SpiControl::Clock(ceiling_hz))
            .map(|(result, _)| result)
    }

    pub fn read(
        &mut self,
        configuration: impl Into<Option<SpiConfiguration>>,
        ceiling_hz: impl Into<Option<u32>>,
        options: SpiOptions,
        length: u16,
    ) -> Result<SpiOperationResult, StreamError> {
        self.exchange(configuration, ceiling_hz, options, &[], length)
    }

    pub fn write(
        &mut self,
        configuration: impl Into<Option<SpiConfiguration>>,
        ceiling_hz: impl Into<Option<u32>>,
        options: SpiOptions,
        bytes: &[u8],
    ) -> Result<SpiOperationResult, StreamError> {
        self.exchange(configuration, ceiling_hz, options, bytes, 0)
    }

    /// Perform one full-duplex exchange with equal write and read lengths.
    pub fn transfer(
        &mut self,
        configuration: impl Into<Option<SpiConfiguration>>,
        ceiling_hz: impl Into<Option<u32>>,
        options: SpiOptions,
        bytes: &[u8],
    ) -> Result<SpiOperationResult, StreamError> {
        if options.half_duplex {
            return Err(StreamError::Blocked("SPI transfer requires full duplex"));
        }
        let length = u16::try_from(bytes.len())
            .map_err(|_| StreamError::Blocked("SPI transfer exceeds the representable length"))?;
        self.exchange(configuration, ceiling_hz, options, bytes, length)
    }

    /// Replace the completed read prefix in place; preserve untouched bytes on partial progress.
    pub fn transfer_in_place(
        &mut self,
        configuration: impl Into<Option<SpiConfiguration>>,
        ceiling_hz: impl Into<Option<u32>>,
        options: SpiOptions,
        bytes: &mut [u8],
    ) -> Result<SpiOperationResult, StreamError> {
        if bytes.len() > usize::from(u16::MAX) {
            return Err(StreamError::Blocked(
                "SPI transfer exceeds the representable length",
            ));
        }
        let write = bytes.to_vec();
        let outcome = self.transfer(configuration, ceiling_hz, options, &write)?;
        if let Some(result) = &outcome.transfer {
            bytes[..result.read_data.len()].copy_from_slice(&result.read_data);
        }
        Ok(outcome)
    }

    /// Perform one automatic-select exchange. A matching result may be stale.
    /// `configuration` is captured with this exchange, not reserved separately.
    /// `None` configuration or ceiling preserves the current settings or clock.
    pub fn exchange(
        &mut self,
        configuration: impl Into<Option<SpiConfiguration>>,
        ceiling_hz: impl Into<Option<u32>>,
        options: SpiOptions,
        write: &[u8],
        read: u16,
    ) -> Result<SpiOperationResult, StreamError> {
        let mut info = self.eligible_info()?;
        let configuration = configuration
            .into()
            .unwrap_or_else(|| spi_configuration(&info));
        let requested_ceiling = ceiling_hz.into();
        let ceiling_hz = requested_ceiling.unwrap_or(info.clock_hz);
        self.validate_configuration(configuration)?;
        if configuration.settings & 1 != 0 {
            return Err(StreamError::Blocked(
                "external-select exchanges are not implemented",
            ));
        }
        // Validate the entire requested exchange before sending any preparation.
        let _ = ControlRequest::configure_spi(1, configuration, &info)?;
        let _ = ControlRequest::spi_clock(1, ceiling_hz, &info)?;
        let mut planned = info.clone();
        planned.cs_polarity_mask = configuration.cs_polarity_mask;
        planned.settings = configuration.settings;
        let _ = SpiExchange::new(1, options, write, read, &planned)?;
        let mut outcome = SpiOperationResult {
            configuration: None,
            clock: None,
            transfer: None,
            info_error: None,
        };

        if spi_configuration(&info) != configuration {
            let (result, after) =
                self.execute_control(&info, SpiControl::Configuration(configuration))?;
            outcome.configuration = Some(result.response);
            outcome.info_error = result.info_error;
            if result.response.status != 0 || outcome.info_error.is_some() {
                return Ok(outcome);
            }
            info = after.ok_or_else(|| StreamError::AfterSpiPreparation {
                configuration: outcome.configuration,
                clock: None,
                cause: Box::new(StreamError::Blocked(
                    "SPI configuration INFO is unavailable",
                )),
            })?;
        }

        if info.state != 0
            || requested_ceiling.is_some_and(|ceiling| {
                self.session.spi_ceiling[usize::from(self.channel)]
                    != Some((ceiling, info.clock_hz))
            })
        {
            let (result, after) = self
                .execute_control(&info, SpiControl::Clock(ceiling_hz))
                .map_err(|cause| match outcome.configuration {
                    Some(configuration) => StreamError::AfterSpiPreparation {
                        configuration: Some(configuration),
                        clock: None,
                        cause: Box::new(cause),
                    },
                    None => cause,
                })?;
            outcome.clock = Some(result.response);
            outcome.info_error = result.info_error;
            if result.response.status != 0 || outcome.info_error.is_some() {
                return Ok(outcome);
            }
            info = after.ok_or_else(|| StreamError::AfterSpiPreparation {
                configuration: outcome.configuration,
                clock: outcome.clock,
                cause: Box::new(StreamError::Blocked("SPI clock INFO is unavailable")),
            })?;
        }

        let preparation_error = |cause: StreamError| {
            if outcome.configuration.is_none() && outcome.clock.is_none() {
                return cause;
            }
            StreamError::AfterSpiPreparation {
                configuration: outcome.configuration,
                clock: outcome.clock,
                cause: Box::new(cause),
            }
        };
        let seq = self.session.sequence(16 + usize::from(self.channel));
        let transfer = SpiExchange::new(seq, options, write, read, &info)
            .map_err(|error| preparation_error(error.into()))?;
        let mut bytes = [0; 1022];
        let length = transfer
            .encode(&mut bytes)
            .map_err(|error| preparation_error(error.into()))?;
        let response = self
            .session
            .exchange(
                Channel::Spi(self.channel),
                info.max_message_size,
                info.operation_ms,
                &bytes[..length],
                |data| transfer.parse_response(data).map(|_| ()),
            )
            .map_err(preparation_error)?;
        let parsed = transfer
            .parse_response(&response)
            .map_err(|error| preparation_error(error.into()))?;
        if parsed.status == 0x15 {
            self.session.requires_reset[16 + usize::from(self.channel)] = true;
        }
        if parsed.status == 0x0b {
            self.session.session.invalidated = true;
        }
        outcome.transfer = Some(BusTransferResult {
            status: parsed.status,
            write_count: parsed.write_count,
            read_data: parsed.read_data.to_vec(),
        });
        if matches!(parsed.status, 0x13..=0x15) {
            self.session.spi_pending[usize::from(self.channel)] = Some(SpiPending::Fault {
                config: spi_configuration(&info),
                clock: info.clock_hz,
                clock_was_set: true,
            });
            if let Err(error) = self.check_info() {
                outcome.info_error = Some(error);
            }
        }
        Ok(outcome)
    }
}
impl<B: ChannelBackend> I2cChannel<'_, B> {
    /// Send an address-only write probe. It can affect the addressed target.
    pub fn probe_write(
        &mut self,
        address: u16,
        rate_hz: impl Into<Option<u32>>,
    ) -> Result<I2cOperationResult, StreamError> {
        self.transfer_inner(address, false, &[], I2cRead::Bytes(0), rate_hz.into())
    }

    /// Send an address-only read-direction probe. It can affect the target or
    /// leave the bus busy; it is not retried automatically.
    pub fn probe_read(
        &mut self,
        address: u16,
        rate_hz: impl Into<Option<u32>>,
    ) -> Result<I2cOperationResult, StreamError> {
        self.transfer_inner(address, false, &[], I2cRead::Probe, rate_hz.into())
    }

    /// Read a count-prefixed response in one transaction, optionally preceded
    /// by a write phase. The returned data includes the count byte.
    pub fn read_counted(
        &mut self,
        address: u16,
        ten_bit: bool,
        write: &[u8],
        rate_hz: impl Into<Option<u32>>,
    ) -> Result<I2cOperationResult, StreamError> {
        self.transfer_inner(
            address,
            ten_bit,
            write,
            I2cRead::CountPrefixed,
            rate_hz.into(),
        )
    }

    /// Retry the outstanding INFO check without sending the committed command again.
    pub fn retry_info_check(&mut self) -> Result<(), Error> {
        self.check_info().map(|_| ())
    }

    fn check_info(&mut self) -> Result<I2cInfo, Error> {
        let pending = self.session.pending[usize::from(self.channel)].ok_or(
            Error::InvalidReport(openhidbus_protocol::Error("no INFO check is pending")),
        )?;
        let info = self.session.session.read_i2c_info(self.channel)?;
        let clock_was_set = match pending {
            I2cPending::Clock(_) => true,
            I2cPending::Fault { clock_was_set }
            | I2cPending::Reset { clock_was_set, .. }
            | I2cPending::ResetFailed { clock_was_set, .. } => clock_was_set,
        };
        if info.state == 3 && clock_was_set {
            self.session.session.invalidated = true;
            return Err(Error::SessionChanged);
        }
        if let I2cPending::Clock(rate) = pending
            && (info.state != 0 || info.clock_hz != rate)
        {
            return Err(Error::InvalidReport(openhidbus_protocol::Error(
                "I2C clock INFO mismatch",
            )));
        }
        match pending {
            I2cPending::Reset {
                clock,
                clock_was_set,
            } => {
                if info.clock_hz != clock || info.state != if clock_was_set { 0 } else { 3 } {
                    return Err(Error::InvalidReport(openhidbus_protocol::Error(
                        "I2C reset INFO mismatch",
                    )));
                }
                self.session.requires_reset[usize::from(self.channel)] = false;
            }
            I2cPending::ResetFailed { clock, .. } if info.state != 1 || info.clock_hz != clock => {
                return Err(Error::InvalidReport(openhidbus_protocol::Error(
                    "failed I2C reset INFO mismatch",
                )));
            }
            _ => {}
        }
        self.session.pending[usize::from(self.channel)] = None;
        Ok(info)
    }

    /// Explicitly reset a synchronized I2C channel. Unverified history cannot
    /// establish whether a matching reset response is stale, so it is rejected.
    pub fn reset(&mut self) -> Result<ChannelResetResult, StreamError> {
        let index = usize::from(self.channel);
        if !self.session.verified_history {
            return Err(StreamError::Blocked(
                "I2C reset requires verified session history",
            ));
        }
        if self.session.pending[index].is_some() {
            return Err(StreamError::Blocked(
                "an I2C INFO check must be completed first",
            ));
        }
        let info = self.session.session.read_i2c_info(self.channel)?;
        let clock_was_set = self.session.clock_set[index];
        self.session.check_history_state(index, info.state)?;
        if info.state == 2 {
            return Err(StreamError::Blocked("I2C channel is resetting"));
        }
        let seq = self.session.sequence(index);
        let command = ControlRequest::reset(seq, ChannelFamily::I2c)?;
        let mut bytes = [0; 10];
        let length = command.encode(&mut bytes)?;
        let response = self.session.exchange(
            Channel::I2c(self.channel),
            info.max_message_size,
            info.operation_ms,
            &bytes[..length],
            |data| command.parse_response(data).map(|_| ()),
        )?;
        let response = command.parse_response(&response)?;
        let info_error = if response.status == 0 || matches!(response.status, 0x13..=0x15) {
            if response.status != 0 {
                self.session.requires_reset[index] = true;
            }
            self.session.pending[index] = Some(if response.status == 0 {
                I2cPending::Reset {
                    clock: info.clock_hz,
                    clock_was_set,
                }
            } else {
                I2cPending::ResetFailed {
                    clock: info.clock_hz,
                    clock_was_set,
                }
            });
            self.retry_info_check().err()
        } else {
            None
        };
        Ok(ChannelResetResult {
            response,
            info_error,
        })
    }

    fn eligible_info(&mut self) -> Result<I2cInfo, StreamError> {
        if self.session.requires_reset[usize::from(self.channel)] {
            return Err(StreamError::Blocked(
                "I2C channel requires a verified reset",
            ));
        }
        if self.session.pending[usize::from(self.channel)].is_some() {
            return Err(StreamError::Blocked(
                "an I2C INFO check must be completed first",
            ));
        }
        let info = self.read_info()?;
        if matches!(info.state, 1 | 2) {
            return Err(StreamError::Blocked(
                "I2C channel is inhibited or resetting",
            ));
        }
        Ok(info)
    }

    /// Set the clock once and check INFO. This does not reserve the rate for a
    /// subsequent transaction; each transaction checks the current rate.
    pub fn set_clock(&mut self, rate_hz: u32) -> Result<ClockResult, StreamError> {
        let info = self.eligible_info()?;
        self.set_clock_checked(rate_hz, &info)
            .map(|(result, _)| result)
    }

    fn set_clock_checked(
        &mut self,
        rate_hz: u32,
        info: &I2cInfo,
    ) -> Result<(ClockResult, Option<I2cInfo>), StreamError> {
        let _ = ControlRequest::i2c_clock(1, rate_hz)?;
        let seq = self.session.sequence(usize::from(self.channel));
        let clock = ControlRequest::i2c_clock(seq, rate_hz)?;
        let mut command = [0; 14];
        let length = clock.encode(&mut command)?;
        let response = self.session.exchange(
            Channel::I2c(self.channel),
            info.max_message_size,
            info.operation_ms,
            &command[..length],
            |bytes| clock.parse_response(bytes).map(|_| ()),
        )?;
        let result = clock.parse_response(&response)?;
        if result.status == 0 {
            self.session.clock_set[usize::from(self.channel)] = true;
        }
        if result.status == 0x15 {
            self.session.requires_reset[usize::from(self.channel)] = true;
        }
        if result.status != 0 && !matches!(result.status, 0x13..=0x15) {
            return Ok((
                ClockResult {
                    response: result,
                    info_error: None,
                },
                None,
            ));
        }
        self.session.pending[usize::from(self.channel)] = Some(if result.status == 0 {
            I2cPending::Clock(rate_hz)
        } else {
            I2cPending::Fault {
                clock_was_set: info.state != 3,
            }
        });
        Ok(match self.check_info() {
            Ok(after) => (
                ClockResult {
                    response: result,
                    info_error: None,
                },
                Some(after),
            ),
            Err(error) => (
                ClockResult {
                    response: result,
                    info_error: Some(error),
                },
                None,
            ),
        })
    }

    fn transfer_inner(
        &mut self,
        address: u16,
        ten_bit: bool,
        write: &[u8],
        read: I2cRead,
        rate_hz: Option<u32>,
    ) -> Result<I2cOperationResult, StreamError> {
        let info = self.eligible_info()?;
        let rate_hz = rate_hz.unwrap_or(info.clock_hz);
        let _ = I2cTransfer::new(1, address, ten_bit, write, read, &info)?;
        let (clock, after) = if info.state == 0 && rate_hz == info.clock_hz {
            (None, info)
        } else {
            let (clock, after) = self.set_clock_checked(rate_hz, &info)?;
            if clock.response.status != 0 || clock.info_error.is_some() {
                return Ok(I2cOperationResult {
                    clock: Some(clock.response),
                    transfer: None,
                    info_error: clock.info_error,
                });
            }
            let after = after.ok_or_else(|| StreamError::AfterClock {
                clock: clock.response,
                cause: Box::new(StreamError::Blocked("clock INFO is unavailable")),
            })?;
            (Some(clock.response), after)
        };
        let seq = self.session.sequence(usize::from(self.channel));
        let after_clock = |cause: StreamError| match clock {
            Some(clock) => StreamError::AfterClock {
                clock,
                cause: Box::new(cause),
            },
            None => cause,
        };
        let transfer = I2cTransfer::new(seq, address, ten_bit, write, read, &after)
            .map_err(|error| after_clock(error.into()))?;
        let mut command = [0; 1022];
        let length = transfer
            .encode(&mut command)
            .map_err(|error| after_clock(error.into()))?;
        let response = self
            .session
            .exchange(
                Channel::I2c(self.channel),
                after.max_message_size,
                after.operation_ms,
                &command[..length],
                |bytes| transfer.parse_response(bytes).map(|_| ()),
            )
            .map_err(after_clock)?;
        let parsed = transfer
            .parse_response(&response)
            .map_err(|error| after_clock(error.into()))?;
        if parsed.status == 0x15 {
            self.session.requires_reset[usize::from(self.channel)] = true;
        }
        if parsed.status == 0x0b {
            self.session.session.invalidated = true;
        }
        let result_data = BusTransferResult {
            status: parsed.status,
            write_count: parsed.write_count,
            read_data: parsed.read_data.to_vec(),
        };
        let info_error = if matches!(parsed.status, 0x13..=0x15) {
            self.session.pending[usize::from(self.channel)] = Some(I2cPending::Fault {
                clock_was_set: true,
            });
            match self.session.session.read_i2c_info(self.channel) {
                Ok(info) if info.state == 3 => {
                    self.session.session.invalidated = true;
                    Some(Error::SessionChanged)
                }
                Ok(_) => {
                    self.session.pending[usize::from(self.channel)] = None;
                    None
                }
                Err(error) => Some(error),
            }
        } else {
            None
        };
        Ok(I2cOperationResult {
            clock,
            transfer: Some(result_data),
            info_error,
        })
    }
}
