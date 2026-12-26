# Security policy

OpenHIDBus is an experimental specification with no supported production
releases. Reports about the current protocol design, fixtures and future implementations
are welcome. No response time or security certification is promised.

## Private reporting

Use **Security → Report a vulnerability** on the
[repository security page](https://github.com/djwinter29-oss/openhidbus/security)
if enabled. Otherwise use a private contact method published by the
repository owner. If neither is available, request a private reporting
channel in a public issue **without disclosing the finding**.

Include the revision, affected layer, expected and actual behaviour,
impact and a minimal sanitised reproduction. Remove credentials, serial
numbers and confidential bus data. Coordinate disclosure with maintainers
before publishing details.

## Trust and safe testing

HID discovery is not authentication. OHBP does not provide confidentiality,
authorisation or isolation between processes. Restrict host device access
and use only trusted adapters and peripherals. Treat both directions as
untrusted input; validate sizes and state before touching memory or buses.
Prefer simulated peripherals. On hardware, verify voltage compatibility,
wiring and safe select states first. Do not replay transactions against
live equipment after an uncertain result.
