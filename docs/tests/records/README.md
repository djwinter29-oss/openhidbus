# Test records

Each file records one test run against real hardware or a native backend:
the date, component, code revision, host, runtime and adapter, the test or
command, its result, and what the run does not establish. Fake-backed and CI
checks are not recorded here.

Run the applicable current-contract scenarios from the
[conformance map](../../reference/openhidbus-conformance.md) separately for
each OS, backend version and hardware fixture. Record only what was executed;
note omissions and leave unknown fields as "Not recorded".

Name files `YYYY-MM-DD-<component>-<os>-<adapter>-<test>.md`.

No runs are recorded yet.

Earlier undated checks, not recorded in detail: a discovery-only smoke check
found a reference Pico 2 before the current direct-access implementation, and
a Linux/Pico 2 check validated bus-enabled discovery after flashing without
issuing bus Output.
