"""Hardware-free I²C channel test double."""

from openhidbus import I2cCapabilities


class FakeI2cChannel:
    def __init__(self, *, write_read=True, probe=True):
        self.capabilities = I2cCapabilities(32, 32, 42, write_read, probe)
        self.calls = []
        self.closed = 0
        self.invalidated = 0
        self.response = None

    def transfer(self, address, write, read_length):
        self.calls.append((address, write, read_length))
        if isinstance(self.response, Exception):
            raise self.response
        return bytes(range(read_length)) if self.response is None else self.response

    def close(self):
        self.closed += 1

    def invalidate(self):
        self.invalidated += 1
