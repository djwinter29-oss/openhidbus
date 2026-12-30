// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Ji Dong

//! Ordered Input and single-outstanding Output over platform HID calls.
//!
//! One worker owns the Input handle and queues reports in the order the HID
//! API returns them. Another owns the Output handle and performs one blocking
//! HID write at a time. Neither worker retries, resets or reopens anything.

use openhidbus_host::{BackendEvent, StartOutcome};
use std::{
    collections::VecDeque,
    io,
    sync::{
        Arc, Mutex, TryLockError,
        atomic::{AtomicBool, Ordering},
        mpsc::{self, Receiver, Sender, TryRecvError},
    },
    thread::{self, JoinHandle},
    time::{Duration, Instant},
};

const REPORT_SIZE: usize = 64;
const READ_SLICE: Duration = Duration::from_millis(10);
const EVENT_POLL: Duration = Duration::from_millis(1);
const INPUT_QUEUE_LIMIT: usize = 1024;

pub(crate) trait InputSource: Send + 'static {
    /// Read one counted Input report, or `None` if none arrived in `timeout`.
    fn read_input(&mut self, timeout: Duration) -> io::Result<Option<Vec<u8>>>;
}

pub(crate) trait OutputSink: Send + 'static {
    /// Write one complete Output report and return the reported byte count.
    fn write_output(&mut self, report: &[u8; REPORT_SIZE]) -> io::Result<usize>;
}

#[derive(Default)]
struct InputState {
    queue: VecDeque<Vec<u8>>,
    failure: Option<io::Error>,
    failed: bool,
}

impl InputState {
    fn fail(&mut self, error: io::Error) {
        self.failed = true;
        self.failure = Some(error);
    }

    fn check(&mut self) -> io::Result<()> {
        if self.failed {
            return Err(self
                .failure
                .take()
                .unwrap_or_else(|| io::Error::other("HID Input stream failed")));
        }
        Ok(())
    }
}

fn poisoned() -> io::Error {
    io::Error::other("HID Input lock poisoned")
}

pub(crate) struct ReportStream {
    input: Arc<Mutex<InputState>>,
    requests: Option<Sender<[u8; REPORT_SIZE]>>,
    completions: Receiver<io::Result<usize>>,
    output_pending: bool,
    stop: Arc<AtomicBool>,
    reader: Option<JoinHandle<()>>,
    writer: Option<JoinHandle<()>>,
}

impl ReportStream {
    pub(crate) fn start(
        mut source: impl InputSource,
        mut sink: impl OutputSink,
    ) -> io::Result<Self> {
        let (requests, pending) = mpsc::channel::<[u8; REPORT_SIZE]>();
        let (completed, completions) = mpsc::channel();
        let mut stream = Self {
            input: Arc::default(),
            requests: Some(requests),
            completions,
            output_pending: false,
            stop: Arc::default(),
            reader: None,
            writer: None,
        };
        let input = Arc::clone(&stream.input);
        let stop = Arc::clone(&stream.stop);
        stream.reader = Some(
            thread::Builder::new()
                .name("openhidbus-hid-input".into())
                .spawn(move || {
                    while !stop.load(Ordering::Acquire) {
                        let result = source.read_input(READ_SLICE);
                        let Ok(mut state) = input.lock() else {
                            break;
                        };
                        match result {
                            Ok(None) => {}
                            Ok(Some(report)) if report.len() > REPORT_SIZE => {
                                state.fail(io::Error::new(
                                    io::ErrorKind::InvalidData,
                                    "HID Input report exceeds 64 bytes",
                                ));
                                break;
                            }
                            Ok(Some(_)) if state.queue.len() == INPUT_QUEUE_LIMIT => {
                                state.fail(io::Error::other("HID Input queue overflow"));
                                break;
                            }
                            Ok(Some(report)) => state.queue.push_back(report),
                            Err(error) => {
                                state.fail(error);
                                break;
                            }
                        }
                    }
                })?,
        );
        stream.writer = Some(
            thread::Builder::new()
                .name("openhidbus-hid-output".into())
                .spawn(move || {
                    for report in pending {
                        if completed.send(sink.write_output(&report)).is_err() {
                            break;
                        }
                    }
                })?,
        );
        Ok(stream)
    }

    pub(crate) fn start_output(&mut self, report: &[u8; REPORT_SIZE]) -> io::Result<StartOutcome> {
        if self.output_pending {
            return Err(io::Error::other("HID Output is already outstanding"));
        }
        let mut input = match self.input.try_lock() {
            Ok(input) => input,
            Err(TryLockError::WouldBlock) => return Ok(StartOutcome::NotReady),
            Err(TryLockError::Poisoned(_)) => return Err(poisoned()),
        };
        input.check()?;
        if let Some(report) = input.queue.pop_front() {
            return Ok(StartOutcome::Input(report));
        }
        self.requests
            .as_ref()
            .ok_or_else(|| io::Error::other("HID Output worker is closed"))?
            .send(*report)
            .map_err(|_| io::Error::other("HID Output worker stopped"))?;
        self.output_pending = true;
        Ok(StartOutcome::Started)
    }

    fn ready_event(&mut self) -> io::Result<Option<BackendEvent>> {
        let mut input = match self.input.try_lock() {
            Ok(input) => input,
            Err(TryLockError::WouldBlock) => return Ok(None),
            Err(TryLockError::Poisoned(_)) => return Err(poisoned()),
        };
        input.check()?;
        if let Some(report) = input.queue.pop_front() {
            return Ok(Some(BackendEvent::Input(report)));
        }
        if !self.output_pending {
            return Ok(None);
        }
        let written = match self.completions.try_recv() {
            Ok(result) => {
                self.output_pending = false;
                result?
            }
            Err(TryRecvError::Empty) => return Ok(None),
            Err(TryRecvError::Disconnected) => {
                return Err(io::Error::other("HID Output worker stopped"));
            }
        };
        if written != REPORT_SIZE {
            return Err(io::Error::new(
                io::ErrorKind::WriteZero,
                format!("short HID Output write: {written} of 64 bytes"),
            ));
        }
        // HID write completion does not order the write against Input
        // already observed, so a response may legitimately precede it.
        Ok(Some(BackendEvent::OutputComplete {
            could_precede_input: true,
        }))
    }

    pub(crate) fn next_event(&mut self, timeout: Duration) -> io::Result<Option<BackendEvent>> {
        let started = Instant::now();
        loop {
            if let Some(event) = self.ready_event()? {
                return Ok(Some(event));
            }
            let remaining = timeout.saturating_sub(started.elapsed());
            if remaining.is_zero() {
                return Ok(None);
            }
            thread::sleep(remaining.min(EVENT_POLL));
        }
    }

    pub(crate) fn check_handover(&mut self) -> io::Result<()> {
        if self.output_pending {
            return Err(io::Error::other("HID Output is pending"));
        }
        let input = self.input.lock().map_err(|_| poisoned())?;
        if input.failed {
            let detail = input
                .failure
                .as_ref()
                .map(ToString::to_string)
                .unwrap_or_else(|| "previously reported failure".to_owned());
            return Err(io::Error::other(format!(
                "HID Input stream failed: {detail}"
            )));
        }
        if !input.queue.is_empty() {
            return Err(io::Error::other("HID Input is pending"));
        }
        Ok(())
    }
}

impl Drop for ReportStream {
    /// Waits for an in-progress HID write to return so no Output from this
    /// stream can be issued after it is dropped.
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Release);
        self.requests = None;
        for worker in [self.reader.take(), self.writer.take()]
            .into_iter()
            .flatten()
        {
            let _ = worker.join();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    type Script<T> = Arc<Mutex<VecDeque<T>>>;

    #[derive(Clone, Default)]
    struct ScriptedInput(Script<io::Result<Vec<u8>>>);

    impl InputSource for ScriptedInput {
        fn read_input(&mut self, _: Duration) -> io::Result<Option<Vec<u8>>> {
            let next = self.0.lock().unwrap().pop_front();
            if next.is_none() {
                thread::sleep(EVENT_POLL);
            }
            next.transpose()
        }
    }

    #[derive(Clone, Default)]
    struct RecordingOutput {
        written: Arc<Mutex<Vec<[u8; REPORT_SIZE]>>>,
        results: Script<io::Result<usize>>,
    }

    impl OutputSink for RecordingOutput {
        fn write_output(&mut self, report: &[u8; REPORT_SIZE]) -> io::Result<usize> {
            self.written.lock().unwrap().push(*report);
            self.results
                .lock()
                .unwrap()
                .pop_front()
                .unwrap_or(Ok(REPORT_SIZE))
        }
    }

    fn stream(
        inputs: impl IntoIterator<Item = io::Result<Vec<u8>>>,
    ) -> (ReportStream, ScriptedInput, RecordingOutput) {
        let input = ScriptedInput(Arc::new(Mutex::new(inputs.into_iter().collect())));
        let output = RecordingOutput::default();
        let stream = ReportStream::start(input.clone(), output.clone()).unwrap();
        (stream, input, output)
    }

    fn wait_for_reader(input: &ScriptedInput) {
        let deadline = Instant::now() + Duration::from_secs(5);
        while !input.0.lock().unwrap().is_empty() {
            assert!(Instant::now() < deadline);
            thread::sleep(EVENT_POLL);
        }
        thread::sleep(Duration::from_millis(20));
    }

    fn next(stream: &mut ReportStream) -> io::Result<Option<BackendEvent>> {
        stream.next_event(Duration::from_secs(5))
    }

    /// Start Output, retrying while the reader thread briefly holds the Input lock.
    fn start(stream: &mut ReportStream) -> io::Result<StartOutcome> {
        let deadline = Instant::now() + Duration::from_secs(5);
        loop {
            match stream.start_output(&[0x21; 64])? {
                StartOutcome::NotReady => {
                    assert!(Instant::now() < deadline);
                    thread::sleep(EVENT_POLL);
                }
                outcome => return Ok(outcome),
            }
        }
    }

    #[test]
    fn observed_input_stops_output_submission() {
        let (mut stream, input, output) = stream([Ok(vec![0x21; 64])]);
        wait_for_reader(&input);
        assert!(stream.check_handover().is_err());
        let StartOutcome::Input(report) = start(&mut stream).unwrap() else {
            panic!("Output was submitted after observed Input");
        };
        assert_eq!(report, [0x21; 64]);
        assert!(output.written.lock().unwrap().is_empty());
        assert!(stream.check_handover().is_ok());
    }

    #[test]
    fn one_output_is_outstanding_until_its_terminal_completion() {
        let (mut stream, _, output) = stream([]);
        assert!(matches!(start(&mut stream).unwrap(), StartOutcome::Started));
        assert!(stream.start_output(&[0x21; 64]).is_err());
        assert!(stream.check_handover().is_err());
        assert!(matches!(
            next(&mut stream).unwrap(),
            Some(BackendEvent::OutputComplete {
                could_precede_input: true
            })
        ));
        assert_eq!(output.written.lock().unwrap().as_slice(), [[0x21; 64]]);
        assert!(stream.check_handover().is_ok());
        assert!(
            stream
                .next_event(Duration::from_millis(5))
                .unwrap()
                .is_none()
        );
    }

    #[test]
    fn input_is_delivered_in_order_before_output_completion() {
        let (mut stream, input, _) = stream([]);
        assert!(matches!(start(&mut stream).unwrap(), StartOutcome::Started));
        input
            .0
            .lock()
            .unwrap()
            .extend([Ok(vec![0x21, 1]), Ok(vec![0x21, 2])]);
        wait_for_reader(&input);
        for expected in [1, 2] {
            let Some(BackendEvent::Input(report)) = next(&mut stream).unwrap() else {
                panic!("Input was not delivered first");
            };
            assert_eq!(report, [0x21, expected]);
        }
        assert!(matches!(
            next(&mut stream).unwrap(),
            Some(BackendEvent::OutputComplete { .. })
        ));
    }

    #[test]
    fn write_errors_and_short_writes_are_terminal_failures() {
        let (mut stream, _, output) = stream([]);
        output
            .results
            .lock()
            .unwrap()
            .extend([Err(io::Error::other("write failed")), Ok(63)]);
        assert!(matches!(start(&mut stream).unwrap(), StartOutcome::Started));
        assert_eq!(next(&mut stream).err().unwrap().to_string(), "write failed");
        assert!(matches!(start(&mut stream).unwrap(), StartOutcome::Started));
        assert_eq!(
            next(&mut stream).err().unwrap().kind(),
            io::ErrorKind::WriteZero
        );
        assert_eq!(output.written.lock().unwrap().len(), 2);
    }

    #[test]
    fn input_failure_overflow_and_oversize_block_output() {
        for inputs in [
            vec![Err(io::Error::other("read failed"))],
            vec![Ok(vec![0; 65])],
            (0..=INPUT_QUEUE_LIMIT).map(|_| Ok(vec![0; 64])).collect(),
        ] {
            let (mut stream, input, output) = stream(inputs);
            wait_for_reader(&input);
            let mut stream_check = || -> io::Result<()> {
                loop {
                    match start(&mut stream)? {
                        StartOutcome::Input(_) => {}
                        _ => panic!("Output was submitted after an Input failure"),
                    }
                }
            };
            assert!(stream_check().is_err());
            assert!(stream.start_output(&[0x21; 64]).is_err());
            assert!(stream.check_handover().is_err());
            assert!(output.written.lock().unwrap().is_empty());
        }
    }

    #[test]
    fn busy_input_lock_defers_handoff_without_submission() {
        let (mut stream, _, output) = stream([]);
        let input = Arc::clone(&stream.input);
        let guard = input.lock().unwrap();
        assert!(matches!(
            stream.start_output(&[0x21; 64]).unwrap(),
            StartOutcome::NotReady
        ));
        assert!(
            stream
                .next_event(Duration::from_millis(2))
                .unwrap()
                .is_none()
        );
        drop(guard);
        assert!(output.written.lock().unwrap().is_empty());
    }
}
