// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

//! OHBP v1 information and tracked I²C/SPI sessions over caller-supplied backends.
//! The bundled HIDAPI integration provides Feature reads only.

use openhidbus_protocol::{DeviceIdentity, I2cInfo, SpiInfo, SystemStatus};
use std::{io, time::Duration};

mod channel;
use channel::TotalDeadline;
pub mod usb;
pub use channel::{
    BackendEvent, BusTransferResult, ChannelBackend, ChannelResetResult, ClockResult,
    FreshSessionEvidence, Handover, HandoverEvidence, HandoverFailure, HandoverImportFailure,
    I2cChannel, I2cOperationResult, OutputDelivery, SpiBoardSafety, SpiChannel, SpiControlResult,
    SpiOperationResult, StartOutcome, StreamError, StreamFailure, TrackedSession,
};

/// A counted, canonical Feature-report reader for one opened HID interface.
///
/// The returned bytes must reflect the actual report length and include the
/// report ID when present. Return malformed report bytes as received so the
/// session can distinguish invalid channel INFO from a transport failure.
/// `validate_reports` checks the opened interface's report declarations
/// against the Identity, not merely a previously enumerated candidate.
pub trait FeatureReader {
    fn read_feature(&mut self, report_id: u8) -> io::Result<Vec<u8>>;
    fn validate_reports(&mut self, identity: &DeviceIdentity) -> io::Result<()>;
}

/// Feature write support for explicitly authorized System Reset only.
pub trait SystemResetWriter: FeatureReader {
    /// `Ok` means the control transfer status stage completed. An error leaves
    /// acceptance unknown and must not trigger an automatic retry.
    fn write_system_reset(&mut self, report: &[u8; 64]) -> io::Result<()>;
}

/// A completed write confirms acceptance, not completion of the reboot.
#[derive(Debug)]
pub enum SystemResetOutcome {
    Accepted {
        identity: DeviceIdentity,
    },
    AcceptanceUnknown {
        identity: DeviceIdentity,
        error: io::Error,
    },
}

/// Caller assertions required before an adapter-wide reset.
pub struct SystemResetAuthorization {
    /// No earlier System Reset write can still arrive.
    pub no_prior_reset_can_arrive: bool,
    /// Board-specific safety has been established for all affected channels,
    /// including unopened SPI channels and their external-select owners.
    pub board_wide_reset_safe: bool,
}

/// A pre-write failure returns the session so its restrictions are retained.
pub struct ResetFailure<S> {
    pub session: Box<S>,
    pub error: Error,
}

impl<S> core::fmt::Debug for ResetFailure<S> {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        f.debug_struct("ResetFailure")
            .field("error", &self.error)
            .finish_non_exhaustive()
    }
}

#[derive(Debug)]
pub enum Error {
    Transport(io::Error),
    InvalidReport(openhidbus_protocol::Error),
    SessionChanged,
    Blocked(&'static str),
}

impl core::fmt::Display for Error {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        match self {
            Self::Transport(error) => write!(f, "Feature transport: {error}"),
            Self::InvalidReport(error) => write!(f, "invalid OHBP report: {error}"),
            Self::SessionChanged => f.write_str("adapter session changed; rediscovery is required"),
            Self::Blocked(reason) => f.write_str(reason),
        }
    }
}

impl std::error::Error for Error {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Self::Transport(error) => Some(error),
            Self::InvalidReport(error) => Some(error),
            Self::SessionChanged | Self::Blocked(_) => None,
        }
    }
}

impl From<io::Error> for Error {
    fn from(error: io::Error) -> Self {
        Self::Transport(error)
    }
}

impl From<openhidbus_protocol::Error> for Error {
    fn from(error: openhidbus_protocol::Error) -> Self {
        Self::InvalidReport(error)
    }
}

/// Separate snapshots read sequentially; this is not an atomic adapter snapshot.
#[derive(Debug)]
pub struct AdapterInformation {
    pub identity: DeviceIdentity,
    pub i2c: Vec<Result<I2cInfo, openhidbus_protocol::Error>>,
    pub spi: Vec<Result<SpiInfo, openhidbus_protocol::Error>>,
    pub system_status: SystemStatus,
}

/// Management-only host session. Opening or reading never sends channel Output or reset.
pub struct HostSession<R: FeatureReader> {
    reader: R,
    identity: DeviceIdentity,
    invalidated: bool,
    reboot_observed: bool,
}

fn check_discovery_deadline(deadline: Option<&TotalDeadline>) -> Result<(), Error> {
    if deadline.is_some_and(|deadline| deadline.remaining().is_none()) {
        return Err(io::Error::new(io::ErrorKind::TimedOut, "adapter discovery expired").into());
    }
    Ok(())
}

impl<R: FeatureReader> HostSession<R> {
    /// Takes ownership of the reader, including on failure.
    ///
    /// The caller must prevent competing interface access. Opening does not
    /// establish that old requests or responses are absent.
    pub fn open(mut reader: R) -> Result<Self, Error> {
        let deadline = TotalDeadline::new(Duration::from_secs(10));
        loop {
            check_discovery_deadline(Some(&deadline))?;
            let identity = reader.read_feature(1);
            check_discovery_deadline(Some(&deadline))?;
            let identity = DeviceIdentity::parse(&identity?)?;
            let declarations = reader.validate_reports(&identity);
            check_discovery_deadline(Some(&deadline))?;
            declarations?;
            let mut session = Self {
                reader,
                identity,
                invalidated: false,
                reboot_observed: false,
            };
            match session.read_information_until(Some(&deadline)) {
                Ok(_) => return Ok(session),
                Err(Error::SessionChanged) => {
                    reader = session.reader;
                    if let Some(remaining) = deadline.remaining() {
                        std::thread::sleep(remaining.min(Duration::from_millis(10)));
                    }
                }
                Err(error) => return Err(error),
            }
        }
    }
}

impl<R: SystemResetWriter> HostSession<R> {
    /// Consume the session and explicitly request a whole-adapter reboot.
    ///
    /// The caller must exclusively own the interface, stop channel Output and
    /// ensure no earlier System Reset write can arrive. The board-specific
    /// safety assessment and owner coordination must cover every affected
    /// channel, including unopened SPI channels. An attempted write consumes
    /// the session even when acceptance is unknown. The caller must retain any
    /// unresolved work and restrictions and must confirm reboot completion and
    /// returning adapter identity, and exclude old host-buffered traffic before
    /// resuming channel I/O. A session ID does not authenticate the board.
    pub fn request_system_reset(
        mut self,
        authorization: SystemResetAuthorization,
    ) -> Result<SystemResetOutcome, ResetFailure<Self>> {
        match self.perform_system_reset(authorization) {
            Ok(outcome) => Ok(outcome),
            Err(error) => Err(ResetFailure {
                session: Box::new(self),
                error,
            }),
        }
    }

    fn perform_system_reset(
        &mut self,
        authorization: SystemResetAuthorization,
    ) -> Result<SystemResetOutcome, Error> {
        if !authorization.no_prior_reset_can_arrive {
            return Err(Error::Blocked(
                "prior System Reset writes have not been excluded",
            ));
        }
        if !authorization.board_wide_reset_safe {
            return Err(Error::Blocked(
                "board-wide reset safety has not been established",
            ));
        }
        if self.reboot_observed {
            return Err(Error::SessionChanged);
        }
        let information = self.read_information()?;
        if information.system_status != SystemStatus::Ready {
            return Err(Error::Blocked("adapter is already rebooting"));
        }
        let mut report = [0; 64];
        report[0] = 2;
        report[1] = 1;
        Ok(match self.reader.write_system_reset(&report) {
            Ok(()) => SystemResetOutcome::Accepted {
                identity: information.identity,
            },
            Err(error) => SystemResetOutcome::AcceptanceUnknown {
                identity: information.identity,
                error,
            },
        })
    }
}

impl<R: FeatureReader> HostSession<R> {
    pub fn identity(&self) -> &DeviceIdentity {
        &self.identity
    }

    fn check_session(&mut self, observed: u16) -> Result<(), Error> {
        if self.invalidated || observed != self.identity.session_id {
            self.invalidated = true;
            return Err(Error::SessionChanged);
        }
        Ok(())
    }

    pub fn read_i2c_info(&mut self, channel: u8) -> Result<I2cInfo, Error> {
        self.check_session(self.identity.session_id)?;
        let id = self.identity.i2c_info_id(channel)?;
        let info = I2cInfo::parse(&self.reader.read_feature(id)?, channel)?;
        self.check_session(info.session_id)?;
        Ok(info)
    }

    pub fn read_spi_info(&mut self, channel: u8) -> Result<SpiInfo, Error> {
        self.check_session(self.identity.session_id)?;
        let id = self.identity.spi_info_id(channel)?;
        let info = SpiInfo::parse(&self.reader.read_feature(id)?, channel)?;
        self.check_session(info.session_id)?;
        Ok(info)
    }

    pub fn read_system_status(&mut self) -> Result<SystemStatus, Error> {
        self.check_session(self.identity.session_id)?;
        let status = SystemStatus::parse(&self.reader.read_feature(2)?)?;
        self.reboot_observed |= status == SystemStatus::Rebooting;
        Ok(status)
    }

    pub fn read_information(&mut self) -> Result<AdapterInformation, Error> {
        self.read_information_until(None)
    }

    fn read_information_until(
        &mut self,
        deadline: Option<&TotalDeadline>,
    ) -> Result<AdapterInformation, Error> {
        check_discovery_deadline(deadline)?;
        self.check_session(self.identity.session_id)?;
        let identity = self.reader.read_feature(1);
        check_discovery_deadline(deadline)?;
        let identity = DeviceIdentity::parse(&identity?)?;
        self.check_session(identity.session_id)?;
        if identity.i2c_count != self.identity.i2c_count
            || identity.spi_count != self.identity.spi_count
        {
            self.invalidated = true;
            return Err(Error::SessionChanged);
        }
        check_discovery_deadline(deadline)?;
        let declarations = self.reader.validate_reports(&identity);
        check_discovery_deadline(deadline)?;
        declarations?;
        let mut i2c = Vec::new();
        let mut spi = Vec::new();
        for channel in 0..identity.i2c_count {
            check_discovery_deadline(deadline)?;
            let info = self.read_i2c_info(channel);
            check_discovery_deadline(deadline)?;
            match info {
                Ok(info) => i2c.push(Ok(info)),
                Err(Error::InvalidReport(error)) => i2c.push(Err(error)),
                Err(error) => return Err(error),
            }
        }
        for channel in 0..identity.spi_count {
            check_discovery_deadline(deadline)?;
            let info = self.read_spi_info(channel);
            check_discovery_deadline(deadline)?;
            match info {
                Ok(info) => spi.push(Ok(info)),
                Err(Error::InvalidReport(error)) => spi.push(Err(error)),
                Err(error) => return Err(error),
            }
        }
        check_discovery_deadline(deadline)?;
        let status = self.read_system_status();
        check_discovery_deadline(deadline)?;
        Ok(AdapterInformation {
            identity,
            i2c,
            spi,
            system_status: status?,
        })
    }
}
