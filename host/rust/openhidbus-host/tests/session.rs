// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

use openhidbus_host::{
    Error, FeatureReader, HostSession, SystemResetAuthorization, SystemResetOutcome,
    SystemResetWriter,
};
use openhidbus_protocol::DeviceIdentity;
use std::{cell::RefCell, collections::BTreeMap, io, rc::Rc};

const VECTORS: &str = include_str!("../../../python/tests/vectors/ohbp-v1-identity-info.json");

fn report(name: &str) -> Vec<u8> {
    let start = VECTORS.find(&format!("\"{name}\": {{")).unwrap();
    let field = &VECTORS[start..];
    let start = field.find("\"report\": \"").unwrap() + "\"report\": \"".len();
    let hex = &field[start..start + field[start..].find('"').unwrap()];
    let (pairs, remainder) = hex.as_bytes().as_chunks::<2>();
    assert!(remainder.is_empty());
    pairs
        .iter()
        .map(|pair| u8::from_str_radix(std::str::from_utf8(pair).unwrap(), 16).unwrap())
        .collect()
}

#[derive(Default)]
struct State {
    reports: BTreeMap<u8, Vec<u8>>,
    reads: Vec<u8>,
    validations: usize,
    reset_reports: Vec<[u8; 64]>,
    fail_reset: bool,
    inconsistent_i2c_once: bool,
}

#[derive(Clone, Default)]
struct Reader(Rc<RefCell<State>>);

impl Reader {
    fn new() -> Self {
        let reader = Self::default();
        let mut state = reader.0.borrow_mut();
        let mut second = report("i2c_info");
        second[0] = 0x22;
        let mut status = vec![0; 64];
        status[0] = 2;
        state.reports = BTreeMap::from([
            (1, report("identity")),
            (2, status),
            (0x20, report("i2c_info")),
            (0x22, second),
            (0x40, report("spi_info")),
        ]);
        drop(state);
        reader
    }
}

impl FeatureReader for Reader {
    fn read_feature(&mut self, id: u8) -> io::Result<Vec<u8>> {
        let mut state = self.0.borrow_mut();
        state.reads.push(id);
        let mut report = state
            .reports
            .get(&id)
            .cloned()
            .ok_or_else(|| io::Error::other("missing report"))?;
        if id == 0x20 && std::mem::take(&mut state.inconsistent_i2c_once) {
            report[4] ^= 1;
        }
        Ok(report)
    }
    fn validate_reports(&mut self, _: &DeviceIdentity) -> io::Result<()> {
        self.0.borrow_mut().validations += 1;
        Ok(())
    }
}

impl SystemResetWriter for Reader {
    fn write_system_reset(&mut self, report: &[u8; 64]) -> io::Result<()> {
        let mut state = self.0.borrow_mut();
        state.reset_reports.push(*report);
        if state.fail_reset {
            return Err(io::Error::other("uncertain reset write"));
        }
        Ok(())
    }
}

#[test]
fn open_and_information_use_sequential_read_only_snapshots() {
    let reader = Reader::new();
    let mut session = HostSession::open(reader.clone()).unwrap();
    assert_eq!(reader.0.borrow().reads, [1, 1, 0x20, 0x22, 0x40, 2]);
    let information = session.read_information().unwrap();
    assert_eq!(information.i2c.len(), 2);
    assert_eq!(information.spi.len(), 1);
    assert_eq!(information.i2c[0].as_ref().unwrap().session_id, 42);
    assert_eq!(reader.0.borrow().validations, 3);
}

#[test]
fn mismatched_info_restarts_discovery_from_identity_before_open_returns() {
    let reader = Reader::new();
    reader.0.borrow_mut().inconsistent_i2c_once = true;
    let session = HostSession::open(reader.clone()).unwrap();
    assert_eq!(session.identity().session_id, 42);
    assert_eq!(
        reader.0.borrow().reads,
        [1, 1, 0x20, 1, 1, 0x20, 0x22, 0x40, 2]
    );
}

#[test]
fn invalid_channel_is_excluded_but_other_channels_remain_visible() {
    let reader = Reader::new();
    {
        let mut state = reader.0.borrow_mut();
        state.reports.get_mut(&0x20).unwrap().truncate(63);
        state.reports.get_mut(&0x22).unwrap()[0] = 0x20;
    }
    let mut session = HostSession::open(reader).unwrap();
    let info = session.read_information().unwrap();
    assert!(info.i2c[0].is_err());
    assert!(info.i2c[1].is_err());
    assert!(info.spi[0].is_ok());
}

#[test]
fn a_changed_session_invalidates_all_future_reads() {
    let reader = Reader::new();
    let mut session = HostSession::open(reader.clone()).unwrap();
    reader.0.borrow_mut().reports.get_mut(&0x20).unwrap()[4] = 43;
    assert!(matches!(
        session.read_i2c_info(0),
        Err(Error::SessionChanged)
    ));
    let reads = reader.0.borrow().reads.len();
    assert!(matches!(
        session.read_spi_info(0),
        Err(Error::SessionChanged)
    ));
    assert_eq!(reader.0.borrow().reads.len(), reads);
}

#[test]
fn short_feature_reads_are_not_treated_as_complete_reports() {
    let reader = Reader::new();
    reader
        .0
        .borrow_mut()
        .reports
        .get_mut(&1)
        .unwrap()
        .truncate(63);
    assert!(matches!(
        HostSession::open(reader),
        Err(Error::InvalidReport(_))
    ));
}

#[test]
fn transport_errors_are_not_reported_as_unavailable_channels() {
    let reader = Reader::new();
    let mut session = HostSession::open(reader.clone()).unwrap();
    reader.0.borrow_mut().reports.remove(&0x20);
    assert!(matches!(
        session.read_information(),
        Err(Error::Transport(_))
    ));
}

#[test]
fn changing_channel_counts_with_the_same_session_invalidates_the_session() {
    let reader = Reader::new();
    let mut session = HostSession::open(reader.clone()).unwrap();
    reader.0.borrow_mut().reports.get_mut(&1).unwrap()[27] = 1;
    assert!(matches!(
        session.read_information(),
        Err(Error::SessionChanged)
    ));
    assert!(matches!(
        session.read_system_status(),
        Err(Error::SessionChanged)
    ));
}

#[test]
fn management_reboot_observation_prevents_another_reset_even_after_ready() {
    let reader = Reader::new();
    let mut session = HostSession::open(reader.clone()).unwrap();
    reader.0.borrow_mut().reports.get_mut(&2).unwrap()[1] = 1;
    assert_eq!(
        session.read_system_status().unwrap(),
        openhidbus_protocol::SystemStatus::Rebooting
    );
    reader.0.borrow_mut().reports.get_mut(&2).unwrap()[1] = 0;
    let failure = session.request_system_reset(SystemResetAuthorization {
        no_prior_reset_can_arrive: true,
        board_wide_reset_safe: true,
    });
    assert!(matches!(failure.unwrap_err().error, Error::SessionChanged));
    assert!(reader.0.borrow().reset_reports.is_empty());
}

#[test]
fn explicit_system_reset_writes_once_and_reports_acceptance_not_completion() {
    let reader = Reader::new();
    let session = HostSession::open(reader.clone()).unwrap();
    let result = session
        .request_system_reset(SystemResetAuthorization {
            no_prior_reset_can_arrive: true,
            board_wide_reset_safe: true,
        })
        .unwrap();
    assert!(
        matches!(result, SystemResetOutcome::Accepted { identity } if identity.session_id == 42)
    );
    let reports = &reader.0.borrow().reset_reports;
    assert_eq!(reports.len(), 1);
    assert_eq!(&reports[0][..2], &[2, 1]);
    assert!(reports[0][2..].iter().all(|&byte| byte == 0));
}

#[test]
fn uncertain_reset_is_not_replayed_and_prior_uncertainty_blocks_writes() {
    let reader = Reader::new();
    let session = HostSession::open(reader.clone()).unwrap();
    assert!(matches!(
        session.request_system_reset(SystemResetAuthorization {
            no_prior_reset_can_arrive: false,
            board_wide_reset_safe: true,
        }),
        Err(openhidbus_host::ResetFailure {
            error: Error::Blocked(_),
            ..
        })
    ));
    assert!(reader.0.borrow().reset_reports.is_empty());

    let session = HostSession::open(reader.clone()).unwrap();
    reader.0.borrow_mut().fail_reset = true;
    let result = session
        .request_system_reset(SystemResetAuthorization {
            no_prior_reset_can_arrive: true,
            board_wide_reset_safe: true,
        })
        .unwrap();
    assert!(
        matches!(result, SystemResetOutcome::AcceptanceUnknown { identity, .. } if identity.session_id == 42)
    );
    assert_eq!(reader.0.borrow().reset_reports.len(), 1);
}

#[test]
fn reset_rechecks_ready_and_session_before_writing() {
    let reader = Reader::new();
    let session = HostSession::open(reader.clone()).unwrap();
    reader.0.borrow_mut().reports.get_mut(&2).unwrap()[1] = 1;
    assert!(matches!(
        session.request_system_reset(SystemResetAuthorization {
            no_prior_reset_can_arrive: true,
            board_wide_reset_safe: true,
        }),
        Err(openhidbus_host::ResetFailure {
            error: Error::Blocked(_),
            ..
        })
    ));
    assert!(reader.0.borrow().reset_reports.is_empty());

    reader.0.borrow_mut().reports.get_mut(&2).unwrap()[1] = 0;
    let session = HostSession::open(reader.clone()).unwrap();
    reader.0.borrow_mut().reports.get_mut(&1).unwrap()[6] = 43;
    assert!(matches!(
        session.request_system_reset(SystemResetAuthorization {
            no_prior_reset_can_arrive: true,
            board_wide_reset_safe: true,
        }),
        Err(openhidbus_host::ResetFailure {
            error: Error::SessionChanged,
            ..
        })
    ));
    assert!(reader.0.borrow().reset_reports.is_empty());
}
