// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

use openhidbus_host::{
    BackendEvent, ChannelBackend, Error, FeatureReader, FreshSessionEvidence, HandoverEvidence,
    HostSession, OutputDelivery, SpiBoardSafety, StartOutcome, StreamError,
    SystemResetAuthorization, SystemResetOutcome, SystemResetWriter, TrackedSession,
};
use openhidbus_protocol::{DeviceIdentity, Frames, I2cRead, SpiConfiguration, SpiOptions};
use std::{
    cell::RefCell,
    collections::{BTreeMap, VecDeque},
    io,
    rc::Rc,
    time::Duration,
};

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

#[derive(Clone, Copy, Default)]
enum Mode {
    #[default]
    Normal,
    PendingInput,
    EarlyInput,
    EarlyMatching,
    PartialEarlyInput,
    FailedOutput,
    FailedTransferOutput,
}

#[derive(Default)]
struct State {
    reports: BTreeMap<u8, Vec<u8>>,
    events: VecDeque<BackendEvent>,
    before_output: VecDeque<Vec<u8>>,
    response_override: Option<Vec<u8>>,
    output: Vec<Vec<u8>>,
    message: Vec<u8>,
    mode: Mode,
    fail_info_after_clock: bool,
    fail_info_after_transfer: bool,
    fail_next_info: bool,
    fail_info_after_spi_config: bool,
    fail_info_after_spi_clock: bool,
    fail_next_spi_info: bool,
    transfer_status: u8,
    spi_transfer_status: u8,
    not_ready: usize,
    resets: usize,
    channel_reset_status: u8,
    clock_set: bool,
    fail_info_after_reset: bool,
    spi_clock_set: bool,
    spi_reset_changes_settings: bool,
    handover_failure: bool,
    single_frame_only: bool,
}

#[derive(Clone, Default)]
struct Fake(Rc<RefCell<State>>);

impl Fake {
    fn new() -> Self {
        let fake = Self::default();
        let mut info = report("i2c_info");
        info[6..8].copy_from_slice(&100u16.to_le_bytes());
        info[12..14].copy_from_slice(&80u16.to_le_bytes());
        info[14..16].copy_from_slice(&80u16.to_le_bytes());
        let mut second = info.clone();
        second[0] = 0x22;
        let mut status = vec![0; 64];
        status[0] = 2;
        let mut spi = report("spi_info");
        spi[1] = 3;
        fake.0.borrow_mut().reports = BTreeMap::from([
            (1, report("identity")),
            (2, status),
            (0x20, info),
            (0x22, second),
            (0x40, spi),
        ]);
        fake
    }

    fn session(&self) -> TrackedSession<Self> {
        TrackedSession::unverified(HostSession::open(self.clone()).unwrap(), [0; 32]).unwrap()
    }

    fn fresh_session(&self) -> TrackedSession<Self> {
        TrackedSession::fresh_with_evidence(
            HostSession::open(self.clone()).unwrap(),
            FreshSessionEvidence {
                new_session_without_requests: true,
                no_old_traffic: true,
            },
        )
        .unwrap()
    }
}

impl FeatureReader for Fake {
    fn read_feature(&mut self, id: u8) -> io::Result<Vec<u8>> {
        let mut state = self.0.borrow_mut();
        if id == 0x20 && state.fail_next_info {
            state.fail_next_info = false;
            return Err(io::Error::other("feature read failed"));
        }
        if id == 0x40 && state.fail_next_spi_info {
            state.fail_next_spi_info = false;
            return Err(io::Error::other("SPI feature read failed"));
        }
        state
            .reports
            .get(&id)
            .cloned()
            .ok_or_else(|| io::Error::other("missing report"))
    }
    fn validate_reports(&mut self, _: &DeviceIdentity) -> io::Result<()> {
        Ok(())
    }
}

impl SystemResetWriter for Fake {
    fn write_system_reset(&mut self, _: &[u8; 64]) -> io::Result<()> {
        self.0.borrow_mut().resets += 1;
        Ok(())
    }
}

impl ChannelBackend for Fake {
    fn start_channel_input(&mut self) -> io::Result<()> {
        Ok(())
    }

    fn ordered_fragment_delivery(&self) -> bool {
        !self.0.borrow().single_frame_only
    }

    fn start_output(&mut self, report: &[u8; 64]) -> io::Result<StartOutcome> {
        let mut state = self.0.borrow_mut();
        if let Some(report) = state.before_output.pop_front() {
            return Ok(StartOutcome::Input(report));
        }
        if state.not_ready != 0 {
            state.not_ready -= 1;
            return Ok(StartOutcome::NotReady);
        }
        if matches!(state.mode, Mode::PendingInput) {
            return Ok(StartOutcome::Input(vec![0; 64]));
        }
        state.output.push(report.to_vec());
        if matches!(state.mode, Mode::FailedOutput)
            || (matches!(state.mode, Mode::FailedTransferOutput) && report[6] == 0x20)
        {
            return Err(io::Error::other("uncertain write"));
        }
        let len = usize::from(report[3]);
        state.message.extend_from_slice(&report[4..4 + len]);
        if report[1] & 2 == 0 {
            if matches!(state.mode, Mode::EarlyInput) {
                state.events.push_back(BackendEvent::Input(vec![0; 64]));
            } else {
                state.events.push_back(BackendEvent::OutputComplete {
                    could_precede_input: false,
                });
            }
            return Ok(StartOutcome::Started);
        }
        let message = std::mem::take(&mut state.message);
        let mut response = message[..10].to_vec();
        if message[2] == 0x21 {
            response.extend_from_slice(&message[10..14]);
            state.clock_set = true;
            let info = state.reports.get_mut(&0x20).unwrap();
            info[1] = 0;
            info[8..12].copy_from_slice(&message[10..14]);
            if state.fail_info_after_clock {
                state.fail_next_info = true;
            }
        } else if message[2] == 0x22 {
            let status = state.channel_reset_status;
            response[3] = status;
            let clock_set = state.clock_set;
            let info = state.reports.get_mut(&0x20).unwrap();
            if status == 0 {
                info[1] = if clock_set { 0 } else { 3 };
            } else if matches!(status, 0x13..=0x15) {
                info[1] = 1;
            }
            if state.fail_info_after_reset {
                state.fail_next_info = true;
            }
        } else if message[2] == 0x43 {
            response.extend_from_slice(&message[10..15]);
            let info = state.reports.get_mut(&0x40).unwrap();
            info[29] = message[10];
            info[30] = message[11];
            info[31] = message[14];
            info[32..34].copy_from_slice(&message[12..14]);
            state.fail_next_spi_info = state.fail_info_after_spi_config;
        } else if message[2] == 0x41 {
            response.extend_from_slice(&message[10..14]);
            state.spi_clock_set = true;
            let info = state.reports.get_mut(&0x40).unwrap();
            info[1] = 0;
            info[8..12].copy_from_slice(&message[10..14]);
            state.fail_next_spi_info = state.fail_info_after_spi_clock;
        } else if message[2] == 0x42 {
            let status = state.channel_reset_status;
            let clock_set = state.spi_clock_set;
            let changes_settings = state.spi_reset_changes_settings;
            response[3] = status;
            let info = state.reports.get_mut(&0x40).unwrap();
            if status == 0 {
                info[1] = if clock_set { 0 } else { 3 };
                if changes_settings {
                    info[31] ^= 1;
                }
            } else if matches!(status, 0x13..=0x15) {
                info[1] = 1;
            }
        } else {
            let status = if message[2] == 0x40 {
                state.spi_transfer_status
            } else {
                state.transfer_status
            };
            response[3] = status;
            let read = u16::from_le_bytes([message[6], message[7]]) as usize;
            if status == 0 {
                if message[2] == 0x20 && read == usize::from(u16::MAX) {
                    response[6..8].copy_from_slice(&3u16.to_le_bytes());
                    response.extend_from_slice(&[2, 0xa0, 0xa1]);
                } else if message[2] == 0x20 && message[4..6] == [0xff, 0xff] {
                    response[4..6].fill(0);
                } else {
                    response.extend((0..read).map(|i| i as u8));
                }
            } else {
                response[4..8].fill(0);
                if message[2] == 0x20 && read == usize::from(u16::MAX) && status == 0x16 {
                    response[4..6].copy_from_slice(&message[4..6]);
                    response[6..8].copy_from_slice(&1u16.to_le_bytes());
                    response.push(0);
                }
                if matches!(status, 0x13..=0x15) && message[2] != 0x40 {
                    state.fail_next_info = state.fail_info_after_transfer;
                }
            }
        }
        let frames: Vec<_> = Frames::new(report[0], &response, 100).unwrap().collect();
        if matches!(state.mode, Mode::EarlyMatching) && message[2] == 0x20 {
            for frame in frames {
                state.events.push_back(BackendEvent::Input(frame.to_vec()));
            }
            state.events.push_back(BackendEvent::OutputComplete {
                could_precede_input: true,
            });
        } else if matches!(state.mode, Mode::PartialEarlyInput) && message[2] == 0x20 {
            state
                .events
                .push_back(BackendEvent::Input(frames[0].to_vec()));
            state.events.push_back(BackendEvent::OutputComplete {
                could_precede_input: false,
            });
            for frame in &frames[1..] {
                state.events.push_back(BackendEvent::Input(frame.to_vec()));
            }
        } else {
            state.events.push_back(BackendEvent::OutputComplete {
                could_precede_input: true,
            });
            if let Some(report) = state.response_override.take() {
                state.events.push_back(BackendEvent::Input(report));
            } else {
                for frame in frames {
                    state.events.push_back(BackendEvent::Input(frame.to_vec()));
                }
            }
        }
        Ok(StartOutcome::Started)
    }

    fn next_event(&mut self, _: Duration) -> io::Result<Option<BackendEvent>> {
        self.0
            .borrow_mut()
            .events
            .pop_front()
            .map(Some)
            .ok_or_else(|| io::Error::other("unexpected empty event queue"))
    }

    fn check_handover(&mut self) -> io::Result<()> {
        let state = self.0.borrow();
        if state.handover_failure || !state.events.is_empty() {
            return Err(io::Error::other("stream is not clean"));
        }
        Ok(())
    }
}

#[test]
fn clock_is_checked_before_one_combined_transfer() {
    let fake = Fake::new();
    let mut session = fake.session();
    let result = session
        .i2c(0)
        .unwrap()
        .transfer(0x50, false, &[0xaa, 0xbb], I2cRead::Bytes(3), 100_000)
        .unwrap();
    assert_eq!(result.clock.unwrap().status, 0);
    let result = result.transfer.unwrap();
    assert_eq!(result.write_count, Some(2));
    assert_eq!(result.read_data, [0, 1, 2]);
    let state = fake.0.borrow();
    assert_eq!(state.output.len(), 2);
    assert_eq!(state.output[0][6], 0x21);
    assert_eq!(state.output[1][6], 0x20);
    assert_eq!(&state.output[1][14..16], &[0xaa, 0xbb]);
}

#[test]
fn fragmented_output_is_rejected_before_submission_without_ordering_evidence() {
    let fake = Fake::new();
    fake.0.borrow_mut().single_frame_only = true;
    let mut session = fake.session();
    session
        .i2c(0)
        .unwrap()
        .write(0x50, false, &[1], 100_000)
        .unwrap();
    let submitted = fake.0.borrow().output.len();
    assert!(matches!(
        session.i2c(0).unwrap().write(0x50, false, &[0; 60], None),
        Err(StreamError::Blocked(_))
    ));
    assert_eq!(fake.0.borrow().output.len(), submitted);
    session
        .i2c(0)
        .unwrap()
        .write(0x50, false, &[2], None)
        .unwrap();
}

#[test]
fn omitted_i2c_rate_follows_the_current_clock() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    let mut channel = session.i2c(0).unwrap();
    let initial = channel.read_info().unwrap().clock_hz;
    channel.write(0x50, false, &[1], None).unwrap();
    channel.set_clock(200_000).unwrap();
    assert!(
        channel
            .write(0x50, false, &[2], None)
            .unwrap()
            .clock
            .is_none()
    );
    let state = fake.0.borrow();
    assert_eq!(&state.output[0][14..18], &initial.to_le_bytes());
    assert_eq!(&state.output[2][14..18], &200_000u32.to_le_bytes());
    assert_eq!(
        state
            .output
            .iter()
            .map(|frame| frame[6])
            .collect::<Vec<_>>(),
        [0x21, 0x20, 0x21, 0x20]
    );
}

#[test]
fn unexpected_state_three_from_information_fences_unverified_interface() {
    let fake = Fake::new();
    let mut session = fake.session();
    session
        .i2c(0)
        .unwrap()
        .write(0x50, false, &[1], None)
        .unwrap();
    fake.0.borrow_mut().reports.get_mut(&0x20).unwrap()[1] = 3;
    assert!(matches!(session.information(), Err(Error::SessionChanged)));
    assert!(matches!(
        session.i2c(1).unwrap().write(0x50, false, &[2], None),
        Err(StreamError::Session(Error::SessionChanged))
    ));
    assert_eq!(fake.0.borrow().output.len(), 2);
}

#[test]
fn clock_not_set_preserves_peer_result_and_fences_interface() {
    let fake = Fake::new();
    let mut session = fake.session();
    fake.0.borrow_mut().reports.get_mut(&0x20).unwrap()[1] = 0;
    fake.0.borrow_mut().transfer_status = 0x0b;
    let result = session
        .i2c(0)
        .unwrap()
        .write(0x50, false, &[1], None)
        .unwrap();
    assert!(result.clock.is_none());
    assert_eq!(result.transfer.unwrap().status, 0x0b);
    assert!(matches!(
        session.i2c(1).unwrap().write(0x50, false, &[2], None),
        Err(StreamError::Session(Error::SessionChanged))
    ));
    assert_eq!(fake.0.borrow().output.len(), 1);
}

#[test]
fn malformed_input_after_confirmed_delivery_quarantines_only_its_channel() {
    let fake = Fake::new();
    let mut session = fake.session();
    {
        let mut state = fake.0.borrow_mut();
        state.reports.get_mut(&0x20).unwrap()[1] = 0;
        state.reports.get_mut(&0x22).unwrap()[1] = 0;
        state.response_override = Some(vec![0x21]);
    }
    assert!(matches!(
        session.i2c(0).unwrap().write(0x50, false, &[1], None),
        Err(StreamError::CompletionUnknown {
            delivery: OutputDelivery::EndDelivered,
            ..
        })
    ));
    fake.0.borrow_mut().before_output.push_back(vec![0x21]);
    let result = session
        .i2c(1)
        .unwrap()
        .write(0x50, false, &[2], None)
        .unwrap();
    assert_eq!(result.transfer.unwrap().status, 0);
    assert!(matches!(
        session.i2c(0).unwrap().write(0x50, false, &[3], None),
        Err(StreamError::Blocked(_))
    ));
    let state = fake.0.borrow();
    assert_eq!(
        state
            .output
            .iter()
            .map(|frame| frame[0])
            .collect::<Vec<_>>(),
        [0x21, 0x23]
    );
}

#[test]
fn unsolicited_input_blocks_an_unopened_advertised_channel_without_stopping_others() {
    let fake = Fake::new();
    let mut session = fake.session();
    fake.0.borrow_mut().before_output.push_back(vec![0x23]);
    fake.0.borrow_mut().reports.get_mut(&0x20).unwrap()[1] = 0;
    let result = session
        .i2c(0)
        .unwrap()
        .write(0x50, false, &[1], None)
        .unwrap();
    assert_eq!(result.transfer.unwrap().status, 0);
    assert!(matches!(
        session.i2c(1).unwrap().write(0x50, false, &[2], None),
        Err(StreamError::Blocked(_))
    ));
    assert_eq!(fake.0.borrow().output.len(), 1);
}

#[test]
fn observed_reboot_fences_interface_even_if_status_returns_to_ready() {
    let fake = Fake::new();
    let mut session = fake.session();
    fake.0.borrow_mut().reports.get_mut(&2).unwrap()[1] = 1;
    assert_eq!(
        session.information().unwrap().system_status,
        openhidbus_protocol::SystemStatus::Rebooting
    );
    fake.0.borrow_mut().reports.get_mut(&2).unwrap()[1] = 0;
    assert!(matches!(
        session.i2c(0).unwrap().write(0x50, false, &[1], None),
        Err(StreamError::Session(Error::SessionChanged))
    ));
    assert!(fake.0.borrow().output.is_empty());
}

#[test]
fn reboot_seen_during_management_open_cannot_be_promoted_to_channel_io() {
    let fake = Fake::new();
    fake.0.borrow_mut().reports.get_mut(&2).unwrap()[1] = 1;
    let mut management = HostSession::open(fake.clone()).unwrap();
    fake.0.borrow_mut().reports.get_mut(&2).unwrap()[1] = 0;
    assert_eq!(
        management.read_system_status().unwrap(),
        openhidbus_protocol::SystemStatus::Ready
    );
    assert!(matches!(
        TrackedSession::unverified(management, [0; 32]),
        Err(StreamError::Session(Error::SessionChanged))
    ));
}

#[test]
fn standalone_i2c_clock_does_not_reserve_a_later_transfer() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    let mut channel = session.i2c(0).unwrap();
    assert!(matches!(
        channel.set_clock(0),
        Err(StreamError::Validation(_))
    ));
    assert!(fake.0.borrow().output.is_empty());
    let clock = channel.set_clock(100_000).unwrap();
    assert_eq!(clock.response.status, 0);
    assert!(clock.info_error.is_none());
    channel.write(0x50, false, &[1], 200_000).unwrap();
    let state = fake.0.borrow();
    assert_eq!(state.output.len(), 3);
    assert_eq!(state.output[0][6], 0x21);
    assert_eq!(state.output[1][6], 0x21);
    assert_eq!(&state.output[1][14..18], &200_000u32.to_le_bytes());
    assert_eq!(state.output[2][6], 0x20);
}

#[test]
fn standalone_clock_retains_info_failure_without_replaying() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    fake.0.borrow_mut().fail_info_after_clock = true;
    let mut channel = session.i2c(0).unwrap();
    let result = channel.set_clock(100_000).unwrap();
    assert_eq!(result.response.status, 0);
    assert!(result.info_error.is_some());
    assert!(matches!(
        channel.set_clock(100_000),
        Err(StreamError::Blocked(_))
    ));
    channel.retry_info_check().unwrap();
    assert_eq!(fake.0.borrow().output.len(), 1);
}

#[test]
fn temporary_handoff_contention_does_not_duplicate_output() {
    let fake = Fake::new();
    let mut session = fake.session();
    fake.0.borrow_mut().not_ready = 3;
    let result = session
        .i2c(0)
        .unwrap()
        .write(0x50, false, &[1], 100_000)
        .unwrap();
    assert!(result.transfer.is_some());
    assert_eq!(fake.0.borrow().output.len(), 2);
}

#[test]
fn read_probe_and_counted_read_use_one_request_each() {
    let fake = Fake::new();
    let mut session = fake.session();
    let mut channel = session.i2c(0).unwrap();
    let probe = channel.probe_read(0x50, 100_000).unwrap();
    assert_eq!(probe.transfer.unwrap().read_data, []);
    let counted = channel.read_counted(0x50, false, &[0x10], 100_000).unwrap();
    assert_eq!(counted.transfer.unwrap().read_data, [2, 0xa0, 0xa1]);
    let state = fake.0.borrow();
    assert_eq!(state.output.len(), 3);
    assert_eq!(&state.output[1][8..10], &[0xff, 0xff]);
    assert_eq!(&state.output[2][10..12], &[0xff, 0xff]);
}

#[test]
fn unsupported_read_probe_and_counted_read_send_no_output() {
    let fake = Fake::new();
    fake.0.borrow_mut().reports.get_mut(&0x20).unwrap()[2] &= !0x18;
    let mut session = fake.session();
    let mut channel = session.i2c(0).unwrap();
    assert!(matches!(
        channel.probe_read(0x50, 100_000),
        Err(StreamError::Validation(_))
    ));
    assert!(matches!(
        channel.read_counted(0x50, false, &[], 100_000),
        Err(StreamError::Validation(_))
    ));
    assert!(fake.0.borrow().output.is_empty());
}

#[test]
fn counted_read_preserves_count_error_and_completed_write() {
    let fake = Fake::new();
    fake.0.borrow_mut().transfer_status = 0x16;
    let mut session = fake.session();
    let result = session
        .i2c(0)
        .unwrap()
        .read_counted(0x50, false, &[0x10], 100_000)
        .unwrap();
    let transfer = result.transfer.unwrap();
    assert_eq!(transfer.status, 0x16);
    assert_eq!(transfer.write_count, Some(1));
    assert_eq!(transfer.read_data, [0]);
}

#[test]
fn fresh_history_requires_evidence_and_consistent_initial_states() {
    let fake = Fake::new();
    let result = TrackedSession::fresh_with_evidence(
        HostSession::open(fake.clone()).unwrap(),
        FreshSessionEvidence {
            new_session_without_requests: true,
            no_old_traffic: false,
        },
    );
    assert!(matches!(result, Err(StreamError::Blocked(_))));
    fake.0.borrow_mut().reports.get_mut(&0x20).unwrap()[1] = 0;
    let result = TrackedSession::fresh_with_evidence(
        HostSession::open(fake.clone()).unwrap(),
        FreshSessionEvidence {
            new_session_without_requests: true,
            no_old_traffic: true,
        },
    );
    assert!(matches!(result, Err(StreamError::Blocked(_))));
    assert!(fake.0.borrow().output.is_empty());
}

#[test]
fn fresh_history_detects_an_unexplained_ready_state_before_output() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    fake.0.borrow_mut().reports.get_mut(&0x20).unwrap()[1] = 0;
    assert!(matches!(
        session.i2c(0).unwrap().write(0x50, false, &[1], 100_000),
        Err(StreamError::Session(openhidbus_host::Error::SessionChanged))
    ));
    assert!(fake.0.borrow().output.is_empty());
}

#[test]
fn clean_handover_preserves_sequences_and_requires_independent_evidence() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    session
        .i2c(0)
        .unwrap()
        .write(0x50, false, &[1], 100_000)
        .unwrap();
    let handover = session.handover().unwrap();
    let failure = match TrackedSession::from_handover(
        HostSession::open(fake.clone()).unwrap(),
        handover,
        HandoverEvidence {
            same_board_and_exclusive: true,
            no_old_traffic: false,
        },
    ) {
        Err(failure) => failure,
        Ok(_) => panic!("incomplete evidence was accepted"),
    };
    assert!(matches!(failure.error, StreamError::Blocked(_)));
    let mut session = TrackedSession::from_handover(
        HostSession::open(fake.clone()).unwrap(),
        *failure.handover,
        HandoverEvidence {
            same_board_and_exclusive: true,
            no_old_traffic: true,
        },
    )
    .unwrap();
    session
        .i2c(0)
        .unwrap()
        .write(0x50, false, &[1], 100_000)
        .unwrap();
    let state = fake.0.borrow();
    assert_eq!(&state.output[2][4..6], &3u16.to_le_bytes());
    assert_eq!(state.output.len(), 3);
}

#[test]
fn handover_preserves_pending_checks_and_does_not_repeat_the_command() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    fake.0.borrow_mut().fail_info_after_clock = true;
    let result = session.i2c(0).unwrap().set_clock(100_000).unwrap();
    assert!(result.info_error.is_some());
    let handover = session.handover().unwrap();
    let mut session = TrackedSession::from_handover(
        HostSession::open(fake.clone()).unwrap(),
        handover,
        HandoverEvidence {
            same_board_and_exclusive: true,
            no_old_traffic: true,
        },
    )
    .unwrap();
    let mut channel = session.i2c(0).unwrap();
    assert!(matches!(
        channel.set_clock(100_000),
        Err(StreamError::Blocked(_))
    ));
    channel.retry_info_check().unwrap();
    assert_eq!(fake.0.borrow().output.len(), 1);
}

#[test]
fn handover_rejects_unverified_or_unclean_stream_without_losing_session() {
    let fake = Fake::new();
    let mut failure = match fake.session().handover() {
        Err(failure) => failure,
        Ok(_) => panic!("unverified history was accepted"),
    };
    assert!(matches!(failure.error, StreamError::Blocked(_)));
    assert!(failure.session.information().is_ok());

    let session = fake.fresh_session();
    fake.0.borrow_mut().handover_failure = true;
    let mut failure = match session.handover() {
        Err(failure) => failure,
        Ok(_) => panic!("unclean stream was accepted"),
    };
    assert!(matches!(failure.error, StreamError::Session(_)));
    fake.0.borrow_mut().handover_failure = false;
    assert!(
        failure
            .session
            .i2c(0)
            .unwrap()
            .write(0x50, false, &[1], 100_000)
            .is_ok()
    );
}

#[test]
fn handover_preserves_spi_reset_mismatch_for_the_session() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    fake.0.borrow_mut().spi_reset_changes_settings = true;
    assert!(
        session
            .spi(0, board())
            .unwrap()
            .reset(true)
            .unwrap()
            .info_error
            .is_some()
    );
    let count = fake.0.borrow().output.len();
    let token = session.handover().unwrap();
    let mut session = TrackedSession::from_handover(
        HostSession::open(fake.clone()).unwrap(),
        token,
        HandoverEvidence {
            same_board_and_exclusive: true,
            no_old_traffic: true,
        },
    )
    .unwrap();
    let mut spi = session.spi(0, board()).unwrap();
    assert!(spi.retry_info_check().is_err());
    assert!(matches!(spi.reset(true), Err(StreamError::Blocked(_))));
    assert!(matches!(
        spi.write(spi_config(), 1_000_000, spi_options(), &[1]),
        Err(StreamError::Blocked(_))
    ));
    assert_eq!(fake.0.borrow().output.len(), count);
}

#[test]
fn handover_preserves_spi_pending_info_check() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    fake.0.borrow_mut().fail_info_after_spi_config = true;
    let result = session
        .spi(0, board())
        .unwrap()
        .exchange(spi_config(), 1_000_000, spi_options(), &[1], 0)
        .unwrap();
    assert!(result.info_error.is_some());
    let count = fake.0.borrow().output.len();
    let token = session.handover().unwrap();
    let mut session = TrackedSession::from_handover(
        HostSession::open(fake.clone()).unwrap(),
        token,
        HandoverEvidence {
            same_board_and_exclusive: true,
            no_old_traffic: true,
        },
    )
    .unwrap();
    let mut spi = session.spi(0, board()).unwrap();
    assert!(matches!(
        spi.exchange(spi_config(), 1_000_000, spi_options(), &[1], 0),
        Err(StreamError::Blocked(_))
    ));
    spi.retry_info_check().unwrap();
    assert_eq!(fake.0.borrow().output.len(), count);
}

#[test]
fn handover_preserves_internal_error_recovery_requirement() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    fake.0.borrow_mut().transfer_status = 0x15;
    let result = session
        .i2c(0)
        .unwrap()
        .write(0x50, false, &[1], 100_000)
        .unwrap();
    assert_eq!(result.transfer.unwrap().status, 0x15);
    let count = fake.0.borrow().output.len();
    let token = session.handover().unwrap();
    let mut session = TrackedSession::from_handover(
        HostSession::open(fake.clone()).unwrap(),
        token,
        HandoverEvidence {
            same_board_and_exclusive: true,
            no_old_traffic: true,
        },
    )
    .unwrap();
    assert!(matches!(
        session.i2c(0).unwrap().write(0x50, false, &[1], 100_000),
        Err(StreamError::Blocked(_))
    ));
    assert_eq!(fake.0.borrow().output.len(), count);
}

#[test]
fn changed_handover_settings_invalidate_the_token_even_if_restored() {
    for (report_id, offset) in [(0x20, 8), (0x40, 31)] {
        let fake = Fake::new();
        let token = fake.fresh_session().handover().unwrap();
        fake.0.borrow_mut().reports.get_mut(&report_id).unwrap()[offset] ^= 1;
        let failure = match TrackedSession::from_handover(
            HostSession::open(fake.clone()).unwrap(),
            token,
            HandoverEvidence {
                same_board_and_exclusive: true,
                no_old_traffic: true,
            },
        ) {
            Err(failure) => failure,
            Ok(_) => panic!("changed channel information was accepted"),
        };
        assert!(matches!(failure.error, StreamError::Blocked(_)));
        fake.0.borrow_mut().reports.get_mut(&report_id).unwrap()[offset] ^= 1;
        assert!(matches!(
            TrackedSession::from_handover(
                HostSession::open(fake.clone()).unwrap(),
                *failure.handover,
                HandoverEvidence {
                    same_board_and_exclusive: true,
                    no_old_traffic: true,
                },
            ),
            Err(failure) if matches!(failure.error, StreamError::Blocked("handover history is invalidated"))
        ));
        assert!(fake.0.borrow().output.is_empty());
    }
}

#[test]
fn handover_rejects_changed_identity_without_consuming_the_token() {
    let fake = Fake::new();
    let token = fake.fresh_session().handover().unwrap();
    let other = Fake::new();
    other.0.borrow_mut().reports.get_mut(&1).unwrap()[8] = b'X';
    let failure = match TrackedSession::from_handover(
        HostSession::open(other).unwrap(),
        token,
        HandoverEvidence {
            same_board_and_exclusive: true,
            no_old_traffic: true,
        },
    ) {
        Err(failure) => failure,
        Ok(_) => panic!("different identity was accepted"),
    };
    assert!(matches!(
        failure.error,
        StreamError::Session(openhidbus_host::Error::SessionChanged)
    ));
    assert!(
        TrackedSession::from_handover(
            HostSession::open(fake).unwrap(),
            *failure.handover,
            HandoverEvidence {
                same_board_and_exclusive: true,
                no_old_traffic: true,
            },
        )
        .is_ok()
    );
}

#[test]
fn handover_rejects_inhibited_channel_becoming_ready_without_a_request() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    session.i2c(0).unwrap().set_clock(100_000).unwrap();
    fake.0.borrow_mut().reports.get_mut(&0x20).unwrap()[1] = 1;
    let token = session.handover().unwrap();
    fake.0.borrow_mut().reports.get_mut(&0x20).unwrap()[1] = 0;
    let result = TrackedSession::from_handover(
        HostSession::open(fake).unwrap(),
        token,
        HandoverEvidence {
            same_board_and_exclusive: true,
            no_old_traffic: true,
        },
    );
    assert!(matches!(result, Err(failure) if matches!(failure.error, StreamError::Blocked(_))));
}

#[test]
fn import_stream_failure_invalidates_the_handover() {
    let fake = Fake::new();
    let token = fake.fresh_session().handover().unwrap();
    fake.0.borrow_mut().handover_failure = true;
    let failure = match TrackedSession::from_handover(
        HostSession::open(fake.clone()).unwrap(),
        token,
        HandoverEvidence {
            same_board_and_exclusive: true,
            no_old_traffic: true,
        },
    ) {
        Err(failure) => failure,
        Ok(_) => panic!("failed stream check was accepted"),
    };
    assert!(matches!(failure.error, StreamError::Session(_)));
    fake.0.borrow_mut().handover_failure = false;
    assert!(matches!(
        TrackedSession::from_handover(
            HostSession::open(fake.clone()).unwrap(),
            *failure.handover,
            HandoverEvidence {
                same_board_and_exclusive: true,
                no_old_traffic: true,
            },
        ),
        Err(failure) if matches!(failure.error, StreamError::Blocked("handover history is invalidated"))
    ));
    assert!(fake.0.borrow().output.is_empty());
}

#[test]
fn i2c_reset_rejects_unverified_history_and_accepts_inhibited_resource_busy() {
    let fake = Fake::new();
    fake.0.borrow_mut().reports.get_mut(&0x20).unwrap()[1] = 1;
    let mut unverified = fake.session();
    assert!(matches!(
        unverified.i2c(0).unwrap().reset(),
        Err(StreamError::Blocked(_))
    ));
    assert!(fake.0.borrow().output.is_empty());
    let mut session = fake.fresh_session();
    fake.0.borrow_mut().channel_reset_status = 9;
    let result = session.i2c(0).unwrap().reset().unwrap();
    assert_eq!(result.response.status, 9);
    assert!(result.info_error.is_none());
    assert_eq!(fake.0.borrow().output.len(), 1);
    assert_eq!(fake.0.borrow().reports[&0x20][1], 1);
}

#[test]
fn i2c_reset_checks_info_without_replaying_and_preserves_prior_internal() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    fake.0.borrow_mut().transfer_status = 0x15;
    let mut channel = session.i2c(0).unwrap();
    assert_eq!(
        channel
            .write(0x50, false, &[1], 100_000)
            .unwrap()
            .transfer
            .unwrap()
            .status,
        0x15
    );
    fake.0.borrow_mut().fail_info_after_reset = true;
    let reset = channel.reset().unwrap();
    assert_eq!(reset.response.status, 0);
    assert!(reset.info_error.is_some());
    let count = fake.0.borrow().output.len();
    assert!(matches!(
        channel.write(0x50, false, &[1], 100_000),
        Err(StreamError::Blocked(_))
    ));
    channel.retry_info_check().unwrap();
    assert_eq!(fake.0.borrow().output.len(), count);
    fake.0.borrow_mut().transfer_status = 0;
    assert!(
        channel
            .write(0x50, false, &[1], 100_000)
            .unwrap()
            .transfer
            .is_some()
    );
}

#[test]
fn failed_i2c_reset_leaves_channel_blocked_until_a_separate_successful_reset() {
    let fake = Fake::new();
    fake.0.borrow_mut().reports.get_mut(&0x20).unwrap()[1] = 1;
    let mut session = fake.fresh_session();
    let mut channel = session.i2c(0).unwrap();
    fake.0.borrow_mut().channel_reset_status = 0x13;
    let result = channel.reset().unwrap();
    assert_eq!(result.response.status, 0x13);
    assert!(result.info_error.is_none());
    assert!(matches!(
        channel.write(0x50, false, &[1], 100_000),
        Err(StreamError::Blocked(_))
    ));
    assert_eq!(fake.0.borrow().output.len(), 1);
    fake.0.borrow_mut().channel_reset_status = 0;
    let result = channel.reset().unwrap();
    assert_eq!(result.response.status, 0);
    assert!(result.info_error.is_none());
    assert_eq!(fake.0.borrow().reports[&0x20][1], 3);
}

#[test]
fn uncertain_channel_reset_quarantines_the_stream_without_replay() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    fake.0.borrow_mut().mode = Mode::FailedOutput;
    let error = session.i2c(0).unwrap().reset().unwrap_err();
    assert!(matches!(
        error,
        StreamError::CompletionUnknown {
            delivery: OutputDelivery::EndMayHaveArrived,
            ..
        }
    ));
    assert!(matches!(session.i2c(0), Err(StreamError::Blocked(_))));
    assert_eq!(fake.0.borrow().output.len(), 1);
}

#[test]
fn failed_post_clock_info_retains_result_and_blocks_until_rechecked() {
    let fake = Fake::new();
    let mut session = fake.session();
    fake.0.borrow_mut().fail_info_after_clock = true;
    let mut channel = session.i2c(0).unwrap();
    let result = channel
        .transfer(0x50, false, &[1], I2cRead::Bytes(0), 100_000)
        .unwrap();
    assert_eq!(result.clock.unwrap().status, 0);
    assert!(result.transfer.is_none());
    assert!(result.info_error.is_some());
    assert!(matches!(
        channel.transfer(0x50, false, &[1], I2cRead::Bytes(0), 100_000),
        Err(StreamError::Blocked(_))
    ));
    assert_eq!(fake.0.borrow().output.len(), 1);
    channel.retry_info_check().unwrap();
    fake.0.borrow_mut().fail_info_after_clock = false;
    assert!(
        channel
            .transfer(0x50, false, &[1], I2cRead::Bytes(0), 100_000)
            .unwrap()
            .transfer
            .is_some()
    );
}

#[test]
fn pending_input_and_uncertain_output_quarantine_stream() {
    for mode in [Mode::PendingInput, Mode::FailedOutput] {
        let fake = Fake::new();
        let mut session = fake.session();
        fake.0.borrow_mut().mode = mode;
        let error = session
            .i2c(0)
            .unwrap()
            .transfer(0x50, false, &[1], I2cRead::Bytes(0), 100_000)
            .unwrap_err();
        let expected = if matches!(mode, Mode::PendingInput) {
            OutputDelivery::NotSubmitted
        } else {
            OutputDelivery::EndMayHaveArrived
        };
        assert!(
            matches!(error, StreamError::CompletionUnknown { delivery, .. } if delivery == expected)
        );
        assert!(matches!(session.i2c(1), Err(StreamError::Blocked(_))));
        let count = fake.0.borrow().output.len();
        assert_eq!(
            count,
            if matches!(mode, Mode::PendingInput) {
                0
            } else {
                1
            }
        );
    }
}

#[test]
fn rejected_reset_retains_quarantine_and_accepted_reset_stops_channel_output() {
    let fake = Fake::new();
    let mut session = fake.session();
    fake.0.borrow_mut().mode = Mode::FailedOutput;
    assert!(
        session
            .i2c(0)
            .unwrap()
            .write(0x50, false, &[1], 100_000)
            .is_err()
    );
    let count = fake.0.borrow().output.len();
    let failure = session
        .request_system_reset(SystemResetAuthorization {
            no_prior_reset_can_arrive: true,
            board_wide_reset_safe: false,
        })
        .unwrap_err();
    let mut session = *failure.session;
    assert!(matches!(session.i2c(0), Err(StreamError::Blocked(_))));
    assert_eq!(fake.0.borrow().resets, 0);
    let outcome = session
        .request_system_reset(SystemResetAuthorization {
            no_prior_reset_can_arrive: true,
            board_wide_reset_safe: true,
        })
        .unwrap();
    assert!(matches!(outcome, SystemResetOutcome::Accepted { .. }));
    assert_eq!(fake.0.borrow().resets, 1);
    assert_eq!(fake.0.borrow().output.len(), count);
}

#[test]
fn matching_response_is_provisional_until_terminal_output_evidence() {
    let fake = Fake::new();
    let mut session = fake.session();
    fake.0.borrow_mut().mode = Mode::EarlyMatching;
    let result = session
        .i2c(0)
        .unwrap()
        .transfer(0x50, false, &[1], I2cRead::Bytes(60), 100_000)
        .unwrap();
    assert_eq!(result.transfer.unwrap().read_data.len(), 60);
}

#[test]
fn transfer_failure_retains_the_completed_clock_and_delivery_evidence() {
    let fake = Fake::new();
    let mut session = fake.session();
    fake.0.borrow_mut().mode = Mode::FailedTransferOutput;
    let error = session
        .i2c(0)
        .unwrap()
        .transfer(0x50, false, &[1], I2cRead::Bytes(0), 100_000)
        .unwrap_err();
    assert!(matches!(error, StreamError::AfterClock { clock, cause }
    if clock.status == 0 && matches!(*cause, StreamError::CompletionUnknown {
        delivery: OutputDelivery::EndMayHaveArrived, ..
    })));
}

#[test]
fn failed_post_fault_info_keeps_partial_outcome_and_blocks_more_output() {
    let fake = Fake::new();
    let mut session = fake.session();
    {
        let mut state = fake.0.borrow_mut();
        state.transfer_status = 0x13;
        state.fail_info_after_transfer = true;
    }
    let mut channel = session.i2c(0).unwrap();
    let result = channel
        .transfer(0x50, false, &[1], I2cRead::Bytes(0), 100_000)
        .unwrap();
    assert_eq!(result.transfer.unwrap().status, 0x13);
    assert!(result.info_error.is_some());
    assert!(matches!(
        channel.transfer(0x50, false, &[1], I2cRead::Bytes(0), 100_000),
        Err(StreamError::Blocked(_))
    ));
    assert_eq!(fake.0.borrow().output.len(), 2);
    channel.retry_info_check().unwrap();
}

#[test]
fn input_before_end_and_unattributable_partial_response_are_rejected() {
    for mode in [Mode::EarlyInput, Mode::PartialEarlyInput] {
        let fake = Fake::new();
        let mut session = fake.session();
        fake.0.borrow_mut().mode = mode;
        let (write, read) = if matches!(mode, Mode::EarlyInput) {
            (vec![1; 60], I2cRead::Bytes(0))
        } else {
            (vec![1], I2cRead::Bytes(60))
        };
        let error = session
            .i2c(0)
            .unwrap()
            .transfer(0x50, false, &write, read, 100_000)
            .unwrap_err();
        assert!(matches!(
            error,
            StreamError::AfterClock { cause, .. }
                if matches!(*cause, StreamError::CompletionUnknown { .. })
        ));
        assert!(matches!(session.i2c(0), Err(StreamError::Blocked(_))));
        if matches!(mode, Mode::EarlyInput) {
            // Clock and first transfer frame only: no END was sent.
            assert_eq!(fake.0.borrow().output.len(), 2);
        }
    }
}

#[test]
fn empty_transfer_requires_explicit_probe() {
    let fake = Fake::new();
    let mut session = fake.session();
    let mut channel = session.i2c(0).unwrap();
    assert!(matches!(
        channel.transfer(0x50, false, &[], I2cRead::Bytes(0), 100_000),
        Err(StreamError::Blocked(_))
    ));
    assert!(fake.0.borrow().output.is_empty());
    assert!(
        channel
            .probe_write(0x50, 100_000)
            .unwrap()
            .transfer
            .is_some()
    );
}

fn spi_config() -> SpiConfiguration {
    SpiConfiguration {
        cs_polarity_mask: 2,
        settings: 0,
        post_transfer_delay_us: 0,
        word_delay_us: 0,
    }
}

fn spi_options() -> SpiOptions {
    SpiOptions {
        chip_select: 0,
        mode: 0,
        lsb_first: false,
        cs_high: false,
        half_duplex: false,
        fill: 0xff,
    }
}

fn board() -> SpiBoardSafety {
    SpiBoardSafety {
        polarity_mask: 2,
        no_external_selects: true,
    }
}

#[test]
fn spi_reset_requires_safety_and_handles_inhibited_busy_without_retry() {
    let fake = Fake::new();
    fake.0.borrow_mut().reports.get_mut(&0x40).unwrap()[1] = 1;
    let mut session = fake.fresh_session();
    let mut spi = session.spi(0, board()).unwrap();
    assert!(matches!(spi.reset(false), Err(StreamError::Blocked(_))));
    assert!(fake.0.borrow().output.is_empty());
    fake.0.borrow_mut().channel_reset_status = 9;
    let result = spi.reset(true).unwrap();
    assert_eq!(result.response.status, 9);
    assert!(result.info_error.is_none());
    assert_eq!(fake.0.borrow().output.len(), 1);
    assert_eq!(fake.0.borrow().reports[&0x40][1], 1);
}

#[test]
fn spi_reset_mismatched_settings_block_reuse_for_the_session() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    fake.0.borrow_mut().spi_reset_changes_settings = true;
    let mut spi = session.spi(0, board()).unwrap();
    let result = spi.reset(true).unwrap();
    assert_eq!(result.response.status, 0);
    assert!(result.info_error.is_some());
    let count = fake.0.borrow().output.len();
    fake.0.borrow_mut().reports.get_mut(&0x40).unwrap()[31] ^= 1;
    assert!(spi.retry_info_check().is_err());
    assert!(matches!(spi.reset(true), Err(StreamError::Blocked(_))));
    assert!(matches!(
        spi.write(spi_config(), 1_000_000, spi_options(), &[1]),
        Err(StreamError::Blocked(_))
    ));
    assert_eq!(fake.0.borrow().output.len(), count);
}

#[test]
fn spi_reset_after_internal_restores_committed_settings_before_reuse() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    let mut spi = session.spi(0, board()).unwrap();
    fake.0.borrow_mut().spi_transfer_status = 0x15;
    let result = spi
        .write(spi_config(), 1_000_000, spi_options(), &[1])
        .unwrap();
    assert_eq!(result.transfer.unwrap().status, 0x15);
    assert!(matches!(
        spi.write(spi_config(), 1_000_000, spi_options(), &[1]),
        Err(StreamError::Blocked(_))
    ));
    let reset = spi.reset(true).unwrap();
    assert_eq!(reset.response.status, 0);
    assert!(reset.info_error.is_none());
    fake.0.borrow_mut().spi_transfer_status = 0;
    assert!(
        spi.write(spi_config(), 1_000_000, spi_options(), &[1])
            .unwrap()
            .transfer
            .is_some()
    );
}

#[test]
fn standalone_spi_controls_check_safety_and_do_not_reserve_settings() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    let mut spi = session.spi(0, board()).unwrap();
    let mut bad = spi_config();
    bad.cs_polarity_mask = 0;
    assert!(matches!(spi.set_config(bad), Err(StreamError::Blocked(_))));
    assert!(fake.0.borrow().output.is_empty());

    let result = spi.set_config(spi_config()).unwrap();
    assert_eq!(result.response.status, 0);
    assert!(result.info_error.is_none());
    assert_eq!(fake.0.borrow().reports[&0x40][1], 3);
    let result = spi.set_clock(1_000_000).unwrap();
    assert_eq!(result.response.clock_hz, Some(1_000_000));
    assert!(result.info_error.is_none());
    let mut different = spi_config();
    different.post_transfer_delay_us = 5;
    let result = spi
        .write(different, 1_000_000, spi_options(), &[1])
        .unwrap();
    assert_eq!(result.configuration.unwrap().status, 0);
    assert!(result.clock.is_none());
    let commands = fake
        .0
        .borrow()
        .output
        .iter()
        .map(|frame| frame[6])
        .collect::<Vec<_>>();
    assert_eq!(commands, [0x43, 0x41, 0x43, 0x40]);
}

#[test]
fn spi_clock_reuse_requires_the_same_ceiling_and_confirmed_current_rate() {
    let fake = Fake::new();
    fake.0.borrow_mut().reports.get_mut(&0x40).unwrap()[30] = 0;
    let mut session = fake.fresh_session();
    for (ceiling, sets_clock) in [
        (1_000_000, true),
        (1_000_000, false),
        (2_000_000, true),
        (1_000_000, true),
    ] {
        let result = session
            .spi(0, board())
            .unwrap()
            .write(None, ceiling, spi_options(), &[1])
            .unwrap();
        assert_eq!(result.clock.is_some(), sets_clock);
        assert_eq!(result.transfer.unwrap().status, 0);
    }

    let mut spi = session.spi(0, board()).unwrap();
    fake.0.borrow_mut().reports.get_mut(&0x40).unwrap()[8..12]
        .copy_from_slice(&500_000u32.to_le_bytes());
    assert_eq!(spi.read_info().unwrap().clock_hz, 500_000);
    fake.0.borrow_mut().reports.get_mut(&0x40).unwrap()[8..12]
        .copy_from_slice(&1_000_000u32.to_le_bytes());
    assert!(
        spi.write(None, 1_000_000, spi_options(), &[1])
            .unwrap()
            .clock
            .is_some()
    );
    assert_eq!(
        fake.0
            .borrow()
            .output
            .iter()
            .map(|frame| frame[6])
            .collect::<Vec<_>>(),
        [0x41, 0x40, 0x40, 0x41, 0x40, 0x41, 0x40, 0x41, 0x40]
    );
}

#[test]
fn standalone_spi_clock_preserves_failed_check_without_replaying() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    let mut spi = session.spi(0, board()).unwrap();
    fake.0.borrow_mut().fail_info_after_spi_clock = true;
    let result = spi.set_clock(1_000_000).unwrap();
    assert_eq!(result.response.status, 0);
    assert!(result.info_error.is_some());
    assert!(matches!(
        spi.set_clock(1_000_000),
        Err(StreamError::Blocked(_))
    ));
    spi.retry_info_check().unwrap();
    assert_eq!(fake.0.borrow().output.len(), 1);
}

#[test]
fn spi_clock_requires_board_polarity_to_be_committed_first() {
    let fake = Fake::new();
    fake.0.borrow_mut().reports.get_mut(&0x40).unwrap()[29] = 0;
    let mut session = fake.fresh_session();
    let mut spi = session.spi(0, board()).unwrap();
    assert!(matches!(
        spi.set_clock(1_000_000),
        Err(StreamError::Blocked(_))
    ));
    assert!(fake.0.borrow().output.is_empty());
    assert_eq!(spi.set_config(spi_config()).unwrap().response.status, 0);
    assert_eq!(spi.set_clock(1_000_000).unwrap().response.status, 0);
}

#[test]
fn spi_configuration_can_disable_automatic_select_without_authorizing_an_exchange() {
    let fake = Fake::new();
    let mut session = fake.fresh_session();
    let mut spi = session.spi(0, board()).unwrap();
    let mut configuration = spi_config();
    configuration.settings |= 1;
    let result = spi.set_config(configuration).unwrap();
    assert_eq!(result.response.status, 0);
    assert!(result.info_error.is_none());
    assert_eq!(fake.0.borrow().output.len(), 1);
    assert!(matches!(
        spi.write(configuration, 1_000_000, spi_options(), &[1]),
        Err(StreamError::Blocked(_))
    ));
    assert_eq!(fake.0.borrow().output.len(), 1);
}

#[test]
fn spi_configures_checks_and_clocks_before_one_exchange() {
    let fake = Fake::new();
    let mut session = fake.session();
    let result = session
        .spi(0, board())
        .unwrap()
        .exchange(spi_config(), 1_000_000, spi_options(), &[0xaa, 0xbb], 3)
        .unwrap();
    assert_eq!(result.configuration.unwrap().status, 0);
    assert_eq!(result.clock.unwrap().clock_hz, Some(1_000_000));
    let transfer = result.transfer.unwrap();
    assert_eq!(transfer.write_count, Some(2));
    assert_eq!(transfer.read_data, [0, 1, 2]);
    let state = fake.0.borrow();
    assert_eq!(
        state
            .output
            .iter()
            .map(|frame| (frame[0], frame[6]))
            .collect::<Vec<_>>(),
        [(0x41, 0x43), (0x41, 0x41), (0x41, 0x40)]
    );
}

#[test]
fn omitted_spi_settings_follow_the_current_configuration_and_clock() {
    let fake = Fake::new();
    fake.0.borrow_mut().reports.get_mut(&0x40).unwrap()[30] = 0;
    let mut session = fake.fresh_session();
    let mut spi = session.spi(0, board()).unwrap();
    let initial = spi.read_info().unwrap();
    let first = spi.exchange(None, None, spi_options(), &[1], 1).unwrap();
    assert!(first.configuration.is_none());
    assert_eq!(first.clock.unwrap().clock_hz, Some(initial.clock_hz));

    let mut configuration = spi_config();
    configuration.settings = 2;
    configuration.word_delay_us = 6;
    configuration.post_transfer_delay_us = 12;
    spi.set_config(configuration).unwrap();
    spi.set_clock(500_000).unwrap();
    let mut options = spi_options();
    options.half_duplex = true;
    let result = spi.exchange(None, None, options, &[2], 1).unwrap();
    assert!(result.configuration.is_none());
    assert!(result.clock.is_none());
    let info = spi.read_info().unwrap();
    assert_eq!(info.settings, 2);
    assert_eq!(info.word_delay_us, 6);
    assert_eq!(info.post_transfer_delay_us, 12);
    assert_eq!(
        fake.0
            .borrow()
            .output
            .iter()
            .map(|frame| frame[6])
            .collect::<Vec<_>>(),
        [0x41, 0x40, 0x43, 0x41, 0x40]
    );
}

#[test]
fn omitted_spi_settings_reject_unsafe_current_configuration() {
    for (polarity, settings) in [(0, 0), (2, 1)] {
        let fake = Fake::new();
        {
            let mut state = fake.0.borrow_mut();
            let info = state.reports.get_mut(&0x40).unwrap();
            info[29] = polarity;
            info[30] = settings;
        }
        let mut session = fake.fresh_session();
        let mut spi = session.spi(0, board()).unwrap();
        assert!(matches!(
            spi.exchange(None, None, spi_options(), &[1], 0),
            Err(StreamError::Blocked(_))
        ));
        assert!(fake.0.borrow().output.is_empty());
    }
}

#[test]
fn spi_rejects_unconfirmed_external_selects_and_polarity_conflicts() {
    let fake = Fake::new();
    let mut session = fake.session();
    assert!(matches!(
        session.spi(
            0,
            SpiBoardSafety {
                polarity_mask: 2,
                no_external_selects: false
            }
        ),
        Err(StreamError::Blocked(_))
    ));
    {
        let mut channel = session.spi(0, board()).unwrap();
        let mut config = spi_config();
        config.cs_polarity_mask = 0;
        assert!(matches!(
            channel.exchange(config, 1_000_000, spi_options(), &[1], 0),
            Err(StreamError::Blocked(_))
        ));
        let mut options = spi_options();
        options.cs_high = true;
        assert!(matches!(
            channel.exchange(spi_config(), 1_000_000, options, &[1], 0),
            Err(StreamError::Validation(_))
        ));
    }
    assert!(matches!(
        session.spi(
            0,
            SpiBoardSafety {
                polarity_mask: 0,
                no_external_selects: true
            }
        ),
        Err(StreamError::Blocked(_))
    ));
    assert!(fake.0.borrow().output.is_empty());
}

#[test]
fn spi_failed_post_config_check_blocks_output_until_rechecked() {
    let fake = Fake::new();
    let mut session = fake.session();
    fake.0.borrow_mut().fail_info_after_spi_config = true;
    let mut channel = session.spi(0, board()).unwrap();
    let result = channel
        .exchange(spi_config(), 1_000_000, spi_options(), &[1], 0)
        .unwrap();
    assert_eq!(result.configuration.unwrap().status, 0);
    assert!(result.clock.is_none());
    assert!(result.info_error.is_some());
    assert!(matches!(
        channel.exchange(spi_config(), 1_000_000, spi_options(), &[1], 0),
        Err(StreamError::Blocked(_))
    ));
    assert_eq!(fake.0.borrow().output.len(), 1);
    channel.retry_info_check().unwrap();
    fake.0.borrow_mut().fail_info_after_spi_config = false;
    let result = channel
        .exchange(spi_config(), 1_000_000, spi_options(), &[1], 0)
        .unwrap();
    assert!(result.configuration.is_none());
    assert!(result.transfer.is_some());
}

#[test]
fn spi_internal_status_is_retained_and_inhibited_channel_is_not_reused() {
    let fake = Fake::new();
    let mut session = fake.session();
    fake.0.borrow_mut().spi_transfer_status = 0x15;
    let mut channel = session.spi(0, board()).unwrap();
    let result = channel
        .exchange(spi_config(), 1_000_000, spi_options(), &[1], 0)
        .unwrap();
    assert_eq!(result.transfer.unwrap().status, 0x15);
    assert!(result.info_error.is_none());
    assert!(matches!(
        channel.exchange(spi_config(), 1_000_000, spi_options(), &[1], 0),
        Err(StreamError::Blocked(_))
    ));
    assert_eq!(fake.0.borrow().output.len(), 3);
}

#[test]
fn i2c_internal_status_blocks_reuse_even_if_info_looks_ready() {
    let fake = Fake::new();
    let mut session = fake.session();
    fake.0.borrow_mut().transfer_status = 0x15;
    let mut channel = session.i2c(0).unwrap();
    let result = channel.write(0x50, false, &[1], 100_000).unwrap();
    assert_eq!(result.transfer.unwrap().status, 0x15);
    assert!(matches!(
        channel.write(0x50, false, &[1], 100_000),
        Err(StreamError::Blocked(_))
    ));
    assert_eq!(fake.0.borrow().output.len(), 2);
}

#[test]
fn spi_in_place_replaces_only_the_read_data_without_splitting() {
    let fake = Fake::new();
    let mut session = fake.session();
    let mut data = [0xaa, 0xbb, 0xcc];
    let result = session
        .spi(0, board())
        .unwrap()
        .transfer_in_place(spi_config(), 1_000_000, spi_options(), &mut data)
        .unwrap();
    assert_eq!(result.transfer.unwrap().write_count, Some(3));
    assert_eq!(data, [0, 1, 2]);
    assert_eq!(fake.0.borrow().output.len(), 3);
}
