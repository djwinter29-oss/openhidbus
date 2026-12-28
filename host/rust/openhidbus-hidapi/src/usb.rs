// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

//! Explicit Linux usbfs transport for OHBP interrupt and Feature reports.
//!
//! The caller must exclusively own the interface and exclude competing
//! clients. This transport never detaches a kernel driver, resets a device,
//! changes its configuration, or changes its alternate setting.

use crate::descriptor;
use nusb::{
    Device, Endpoint, Interface, MaybeFuture, Speed,
    transfer::{
        Buffer, ControlIn, ControlOut, ControlType, In, Interrupt, Out, Recipient, TransferError,
    },
};
use openhidbus_host::{
    BackendEvent, ChannelBackend, FeatureReader, HostSession, StartOutcome, SystemResetWriter,
    usb::{UsbSpeed, validate_interface},
};
use openhidbus_protocol::DeviceIdentity;
use std::{
    collections::VecDeque,
    fs::OpenOptions,
    io,
    os::fd::OwnedFd,
    path::Path,
    sync::{
        Arc, Mutex, TryLockError,
        atomic::{AtomicBool, Ordering},
    },
    thread::{self, JoinHandle},
    time::{Duration, Instant},
};

const CONTROL_TIMEOUT: Duration = Duration::from_secs(2);
const READ_POLL: Duration = Duration::from_millis(1);
const INPUT_QUEUE_LIMIT: usize = 1024;
const MAX_DESCRIPTOR_LENGTH: u16 = 4096;

fn invalid(message: &'static str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message)
}

#[derive(Debug)]
struct TransferFailure {
    direction: &'static str,
    actual_len: usize,
    source: TransferError,
}

impl core::fmt::Display for TransferFailure {
    fn fmt(&self, f: &mut core::fmt::Formatter<'_>) -> core::fmt::Result {
        write!(
            f,
            "USB {} failed after {} bytes: {}",
            self.direction, self.actual_len, self.source
        )
    }
}

impl std::error::Error for TransferFailure {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        Some(&self.source)
    }
}

fn control(
    interface: &Interface,
    control_type: ControlType,
    request: u8,
    value: u16,
    length: u16,
) -> io::Result<Vec<u8>> {
    interface
        .control_in(
            ControlIn {
                control_type,
                recipient: Recipient::Interface,
                request,
                value,
                index: u16::from(interface.interface_number()),
                length,
            },
            CONTROL_TIMEOUT,
        )
        .wait()
        .map_err(io::Error::other)
}

/// Open the exact `/dev/bus/usb/...` device and claim the given interface.
///
/// The HID kernel driver must already be unbound or otherwise not own the
/// interface. The path is not a persistent board identity. No earlier traffic
/// is excluded by opening this handle.
pub fn open_path(
    path: &Path,
    interface_number: u8,
) -> Result<HostSession<UsbBackend>, openhidbus_host::Error> {
    let file = OpenOptions::new().read(true).write(true).open(path)?;
    let fd: OwnedFd = file.into();
    let device = Device::from_fd(fd).wait().map_err(io::Error::other)?;
    let speed = match device.speed() {
        Some(Speed::Full) => UsbSpeed::Full,
        Some(Speed::High) => UsbSpeed::High,
        _ => return Err(invalid("unsupported or unknown USB speed").into()),
    };
    let interface = device
        .claim_interface(interface_number)
        .wait()
        .map_err(io::Error::other)?;
    let active = device
        .control_in(
            ControlIn {
                control_type: ControlType::Standard,
                recipient: Recipient::Device,
                request: 0x08,
                value: 0,
                index: 0,
                length: 1,
            },
            CONTROL_TIMEOUT,
        )
        .wait()
        .map_err(io::Error::other)?;
    let alt = control(&interface, ControlType::Standard, 0x0a, 0, 1)?;
    if alt.len() != 1 || alt[0] != interface.get_alt_setting() {
        return Err(invalid("active USB alternate setting is unknown").into());
    }
    let config = device.active_configuration().map_err(io::Error::other)?;
    if active.as_slice() != [config.configuration_value()] {
        return Err(invalid("active USB configuration is unknown").into());
    }
    let endpoints = validate_interface(config.as_bytes(), interface_number, alt[0], speed)?;
    let report_descriptor = control(
        &interface,
        ControlType::Standard,
        0x06,
        0x2200,
        MAX_DESCRIPTOR_LENGTH,
    )?;
    if report_descriptor.is_empty()
        || report_descriptor.len() >= usize::from(MAX_DESCRIPTOR_LENGTH)
        || !descriptor::is_candidate(&report_descriptor)?
    {
        return Err(invalid("invalid or incomplete OHBP report descriptor").into());
    }
    let input = interface
        .endpoint::<Interrupt, In>(endpoints.input)
        .map_err(io::Error::other)?;
    let output = interface
        .endpoint::<Interrupt, Out>(endpoints.output)
        .map_err(io::Error::other)?;
    let shared = SharedInput {
        source: UsbInput(input),
        queue: VecDeque::new(),
        failure: None,
        failed: false,
    };
    HostSession::open(UsbBackend {
        interface,
        report_descriptor,
        input: Arc::new(Mutex::new(shared)),
        output,
        polling: endpoints.maximum_poll_interval,
        stop: Arc::new(AtomicBool::new(false)),
        worker: None,
        started: false,
    })
}

trait InputSource {
    fn poll(&mut self) -> io::Result<Option<Vec<u8>>>;
}

struct UsbInput(Endpoint<Interrupt, In>);

impl InputSource for UsbInput {
    fn poll(&mut self) -> io::Result<Option<Vec<u8>>> {
        if self.0.pending() == 0 {
            return Ok(None);
        }
        let Some(completion) = self.0.wait_next_complete(Duration::ZERO) else {
            return Ok(None);
        };
        if let Err(error) = completion.status {
            return Err(io::Error::other(TransferFailure {
                direction: "Input",
                actual_len: completion.actual_len,
                source: error,
            }));
        }
        let report = completion.buffer.into_vec();
        if report.len() != completion.actual_len {
            return Err(invalid("USB Input completion length mismatch"));
        }
        self.0.submit(Buffer::new(64));
        Ok(Some(report))
    }
}

struct SharedInput<I: InputSource> {
    source: I,
    queue: VecDeque<Vec<u8>>,
    failure: Option<io::Error>,
    failed: bool,
}

impl<I: InputSource> SharedInput<I> {
    fn fail(&mut self, error: io::Error) {
        self.failed = true;
        self.failure = Some(error);
    }

    fn pump(&mut self) {
        if self.failed {
            return;
        }
        let report = match self.source.poll() {
            Ok(Some(report)) => report,
            Ok(None) => return,
            Err(error) => {
                self.fail(error);
                return;
            }
        };
        if self.queue.len() == INPUT_QUEUE_LIMIT {
            self.fail(io::Error::other("USB Input queue overflow"));
            return;
        }
        self.queue.push_back(report);
    }
}

fn handoff<I: InputSource>(
    shared: &Mutex<SharedInput<I>>,
    submit: impl FnOnce(),
) -> io::Result<StartOutcome> {
    let mut input = match shared.try_lock() {
        Ok(input) => input,
        Err(TryLockError::WouldBlock) => return Ok(StartOutcome::NotReady),
        Err(TryLockError::Poisoned(_)) => return Err(io::Error::other("USB Input lock poisoned")),
    };
    if let Some(report) = input.next()? {
        return Ok(StartOutcome::Input(report));
    }
    submit();
    Ok(StartOutcome::Started)
}

enum ReadyEvent {
    Event(BackendEvent),
    Busy,
    Empty,
}

fn next_ready<I: InputSource>(
    shared: &Mutex<SharedInput<I>>,
    output: impl FnOnce() -> io::Result<Option<BackendEvent>>,
) -> io::Result<ReadyEvent> {
    let mut input = match shared.try_lock() {
        Ok(input) => input,
        Err(TryLockError::WouldBlock) => return Ok(ReadyEvent::Busy),
        Err(TryLockError::Poisoned(_)) => return Err(io::Error::other("USB Input lock poisoned")),
    };
    if let Some(report) = input.next()? {
        return Ok(ReadyEvent::Event(BackendEvent::Input(report)));
    }
    Ok(match output()? {
        Some(event) => ReadyEvent::Event(event),
        None => ReadyEvent::Empty,
    })
}

fn check_handover<I: InputSource>(
    shared: &Mutex<SharedInput<I>>,
    started: bool,
    output_pending: usize,
) -> io::Result<()> {
    if !started || output_pending != 0 {
        return Err(io::Error::other(
            "USB stream has pending Output or has not started",
        ));
    }
    let mut input = shared
        .lock()
        .map_err(|_| io::Error::other("USB Input lock poisoned"))?;
    input.pump();
    if input.failed {
        let detail = input
            .failure
            .as_ref()
            .map(ToString::to_string)
            .unwrap_or_else(|| "previously reported failure".to_owned());
        return Err(io::Error::other(format!(
            "USB Input stream failed: {detail}"
        )));
    }
    if !input.queue.is_empty() {
        return Err(io::Error::other("USB Input is pending"));
    }
    Ok(())
}

impl<I: InputSource> SharedInput<I> {
    fn next(&mut self) -> io::Result<Option<Vec<u8>>> {
        self.pump();
        if self.failed {
            return Err(self
                .failure
                .take()
                .unwrap_or_else(|| io::Error::other("USB Input stream failed")));
        }
        Ok(self.queue.pop_front())
    }
}

/// Owned usbfs interface. The Input worker continues draining while Feature
/// reads and Output completions are pending.
pub struct UsbBackend {
    interface: Interface,
    report_descriptor: Vec<u8>,
    input: Arc<Mutex<SharedInput<UsbInput>>>,
    output: Endpoint<Interrupt, Out>,
    polling: Duration,
    stop: Arc<AtomicBool>,
    worker: Option<JoinHandle<()>>,
    started: bool,
}

impl FeatureReader for UsbBackend {
    fn read_feature(&mut self, report_id: u8) -> io::Result<Vec<u8>> {
        let data = control(
            &self.interface,
            ControlType::Class,
            1,
            0x0300 | u16::from(report_id),
            64,
        )?;
        if data.len() != 64 || data[0] != report_id {
            return Err(invalid("invalid USB Feature report length or ID"));
        }
        Ok(data)
    }

    fn validate_reports(&mut self, identity: &DeviceIdentity) -> io::Result<()> {
        descriptor::validate(&self.report_descriptor, identity)
    }
}

impl SystemResetWriter for UsbBackend {
    fn write_system_reset(&mut self, report: &[u8; 64]) -> io::Result<()> {
        self.interface
            .control_out(
                ControlOut {
                    control_type: ControlType::Class,
                    recipient: Recipient::Interface,
                    request: 9,
                    value: 0x0302,
                    index: u16::from(self.interface.interface_number()),
                    data: report,
                },
                CONTROL_TIMEOUT,
            )
            .wait()
            .map_err(io::Error::other)
    }
}

impl ChannelBackend for UsbBackend {
    fn start_channel_input(&mut self) -> io::Result<Duration> {
        if self.started {
            return Err(io::Error::other("USB Input stream already started"));
        }
        {
            let mut input = self
                .input
                .lock()
                .map_err(|_| io::Error::other("USB Input lock poisoned"))?;
            input.source.0.submit(Buffer::new(64));
        }
        let input = Arc::clone(&self.input);
        let stop = Arc::clone(&self.stop);
        let worker = thread::Builder::new()
            .name("openhidbus-usb-input".into())
            .spawn(move || {
                while !stop.load(Ordering::Acquire) {
                    match input.try_lock() {
                        Ok(mut input) => input.pump(),
                        Err(TryLockError::WouldBlock) => {}
                        Err(TryLockError::Poisoned(_)) => break,
                    }
                    thread::sleep(READ_POLL);
                }
            })?;
        self.worker = Some(worker);
        self.started = true;
        Ok(self.polling)
    }

    fn start_output(&mut self, report: &[u8; 64]) -> io::Result<StartOutcome> {
        if !self.started || self.output.pending() != 0 {
            return Err(io::Error::other("USB Output stream is not ready"));
        }
        handoff(&self.input, || self.output.submit(report.to_vec().into()))
    }

    fn next_event(&mut self, timeout: Duration) -> io::Result<Option<BackendEvent>> {
        let started = Instant::now();
        loop {
            match next_ready(&self.input, || {
                if self.output.pending() == 0 {
                    return Ok(None);
                }
                let Some(completion) = self.output.wait_next_complete(Duration::ZERO) else {
                    return Ok(None);
                };
                if let Err(error) = completion.status {
                    return Err(io::Error::other(TransferFailure {
                        direction: "Output",
                        actual_len: completion.actual_len,
                        source: error,
                    }));
                }
                if completion.actual_len != 64 {
                    return Err(io::Error::new(
                        io::ErrorKind::WriteZero,
                        format!("short USB Output: {} of 64 bytes", completion.actual_len),
                    ));
                }
                Ok(Some(BackendEvent::OutputComplete {
                    could_precede_input: true,
                }))
            })? {
                ReadyEvent::Event(event) => return Ok(Some(event)),
                ReadyEvent::Busy | ReadyEvent::Empty => {}
            }
            let Some(remaining) = timeout.checked_sub(started.elapsed()) else {
                return Ok(None);
            };
            if remaining.is_zero() {
                return Ok(None);
            }
            thread::sleep(remaining.min(READ_POLL));
        }
    }

    fn check_handover(&mut self) -> io::Result<()> {
        check_handover(&self.input, self.started, self.output.pending())
    }
}

impl Drop for UsbBackend {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Release);
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::Cell;

    #[derive(Default)]
    struct FakeInput(VecDeque<io::Result<Vec<u8>>>);

    impl InputSource for FakeInput {
        fn poll(&mut self) -> io::Result<Option<Vec<u8>>> {
            self.0.pop_front().transpose()
        }
    }

    fn shared(source: FakeInput) -> Mutex<SharedInput<FakeInput>> {
        Mutex::new(SharedInput {
            source,
            queue: VecDeque::new(),
            failure: None,
            failed: false,
        })
    }

    #[test]
    fn non_usb_path_is_rejected_without_device_io() {
        assert!(open_path(Path::new("/dev/null"), 0).is_err());
    }

    #[test]
    fn input_observed_before_handoff_stops_submission() {
        let input = shared(FakeInput(VecDeque::from([Ok(vec![0x21; 64])])));
        let submitted = Cell::new(false);
        assert!(matches!(
            handoff(&input, || submitted.set(true)).unwrap(),
            StartOutcome::Input(_)
        ));
        assert!(!submitted.get());
        assert!(matches!(
            handoff(&input, || submitted.set(true)).unwrap(),
            StartOutcome::Started
        ));
        assert!(submitted.get());
    }

    #[test]
    fn busy_dispatch_never_submits_or_dispatches_output() {
        let input = shared(FakeInput::default());
        let guard = input.lock().unwrap();
        let invoked = Cell::new(false);
        assert!(matches!(
            handoff(&input, || invoked.set(true)).unwrap(),
            StartOutcome::NotReady
        ));
        assert!(matches!(
            next_ready(&input, || {
                invoked.set(true);
                Ok(None)
            })
            .unwrap(),
            ReadyEvent::Busy
        ));
        assert!(!invoked.get());
        drop(guard);
        assert!(matches!(
            handoff(&input, || invoked.set(true)).unwrap(),
            StartOutcome::Started
        ));
        assert!(invoked.get());
    }

    #[test]
    fn input_dispatch_precedes_output_completion() {
        let input = shared(FakeInput(VecDeque::from([Ok(vec![0x21; 64])])));
        let checked = Cell::new(false);
        let result = next_ready(&input, || {
            checked.set(true);
            Ok(Some(BackendEvent::OutputComplete {
                could_precede_input: true,
            }))
        })
        .unwrap();
        assert!(matches!(result, ReadyEvent::Event(BackendEvent::Input(_))));
        assert!(!checked.get());
        let result = next_ready(&input, || {
            checked.set(true);
            Ok(Some(BackendEvent::OutputComplete {
                could_precede_input: true,
            }))
        })
        .unwrap();
        assert!(matches!(
            result,
            ReadyEvent::Event(BackendEvent::OutputComplete { .. })
        ));
        assert!(checked.get());
    }

    #[test]
    fn input_failure_and_overflow_block_output() {
        let input = shared(FakeInput(VecDeque::from([Err(io::Error::other(
            "read failed",
        ))])));
        let submitted = Cell::new(false);
        assert!(handoff(&input, || submitted.set(true)).is_err());
        assert!(handoff(&input, || submitted.set(true)).is_err());
        assert!(!submitted.get());

        let input = shared(FakeInput(VecDeque::from([Ok(vec![0; 64])])));
        input.lock().unwrap().queue = (0..INPUT_QUEUE_LIMIT).map(|_| vec![0; 64]).collect();
        assert!(handoff(&input, || submitted.set(true)).is_err());
        assert!(!submitted.get());
    }

    #[test]
    fn handover_checks_stream_health_without_consuming_observed_input() {
        let empty = shared(FakeInput::default());
        assert!(check_handover(&empty, false, 0).is_err());
        assert!(check_handover(&empty, true, 1).is_err());
        assert!(check_handover(&empty, true, 0).is_ok());

        let input = shared(FakeInput(VecDeque::from([Ok(vec![0x21; 64])])));
        assert!(check_handover(&input, true, 0).is_err());
        assert!(matches!(
            handoff(&input, || {}).unwrap(),
            StartOutcome::Input(_)
        ));
        let failed = shared(FakeInput(VecDeque::from([Err(io::Error::other(
            "failure",
        ))])));
        assert!(check_handover(&failed, true, 0).is_err());
        assert!(handoff(&failed, || {}).is_err());
    }
}
