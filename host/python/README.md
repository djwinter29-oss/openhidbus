# Python plan

No Python package has been implemented in this directory yet. The project is
intended for release on PyPI with package metadata in `pyproject.toml` and
tests run with `pytest`.
Keep typed byte codecs independent of the planned hidapi
transport. The goal is unchanged application source for calls within the
documented compatibility matrix: provide `smbus2` and `spidev` import
modules, then let deployment select the OpenHIDBus routes. This is a target,
not an implemented drop-in claim; it requires route configuration and does
not cover unsupported operations. The planned `ohbp` reference CLI will be
implemented in Python on top of this library, not as a second transport or
protocol implementation. Its I²C commands are intended to be familiar to
users of Linux `i2c-tools`. See the [explicit I²C and SPI signatures, examples
and compatibility boundaries](../../docs/host/api-mapping.md).

Keep the facade over a context-managed adapter/session that owns the HID
handle, discovery, correlation and configured I²C/SPI objects. Validate
integer ranges before packing. Raise distinct exceptions for device status,
transport loss and uncertain completion. Reject unsupported API operations
and settings explicitly; do not silently approximate their bus effects.

Normalize report IDs and timeouts inside the backend. Test the public API
against compatibility call signatures and bus traces using fake handles,
including cleanup on exceptions, and run the
[shared vectors](../../tests/conformance/README.md) without importing
a native HID backend. Type-check the public surface.
