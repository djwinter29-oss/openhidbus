# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Opt-in Linux backend check: hidraw buffering and Output lengths.

Creates a virtual vendor-defined (usage page 0xFF00) HID device through
/dev/uhid with report ID 0x21, a 64-byte Input and Output report like the
OHBP I²C 0 data report, and measures the backend behaviour that the OHBP
channel-reset, handoff and report-length rules depend on. It needs root
for /dev/uhid and the hidraw node, touches no real hardware and destroys
the device on exit. Run: sudo python3 -B tests/backend/linux_hidraw_uhid.py
"""
import glob, os, select, struct, sys, time

UHID_DESTROY, UHID_START, UHID_OPEN, UHID_CLOSE, UHID_OUTPUT = 1, 2, 4, 5, 6
UHID_CREATE2, UHID_INPUT2 = 11, 12
EV_SIZE = 4 + 128 + 64 + 64 + 2 + 2 + 4 * 5 + 4096
RD = bytes.fromhex("0600ff0901a1018521150026ff007508953f0902810209039102c0")

def ev(t, body):
    b = struct.pack("<I", t) + body
    return b + bytes(EV_SIZE - len(b))

def create(fd):
    body = (b"ohbp-uhid-probe".ljust(128, b"\0") + bytes(64) + bytes(64)
            + struct.pack("<HHIIII", len(RD), 0x03, 0x1209, 0x0001, 0, 0)
            + RD)
    os.write(fd, ev(UHID_CREATE2, body))

def inp(fd, tag):
    data = bytes([0x21]) + struct.pack("<H", tag) + bytes(61)
    os.write(fd, ev(UHID_INPUT2, struct.pack("<H", len(data)) + data))

def find_hidraw():
    for _ in range(100):
        for p in glob.glob("/sys/class/hidraw/hidraw*/device/uevent"):
            if "ohbp-uhid-probe" in open(p).read():
                return "/dev/" + p.split("/")[4]
        time.sleep(0.05)
    raise RuntimeError("hidraw node not found")

def pump(fd):
    while select.select([fd], [], [], 0)[0]:
        os.read(fd, EV_SIZE)

def drain(h):
    tags = []
    while select.select([h], [], [], 0)[0]:
        r = os.read(h, 64)
        tags.append(struct.unpack_from("<H", r, 1)[0])
    return tags

def main():
    u = os.open("/dev/uhid", os.O_RDWR)
    create(u)
    try:
        node = find_hidraw()
        time.sleep(0.2); pump(u)
        res = {}
        h0 = os.open(node, os.O_RDWR | os.O_NONBLOCK)
        inp(u, 1); time.sleep(0.05)
        h1 = os.open(node, os.O_RDWR | os.O_NONBLOCK)  # opened after tag 1
        inp(u, 2); time.sleep(0.05)
        res["Q1 new handle sees Input sent before it opened"] = 1 in drain(h1)
        res["Q4 both open handles get a copy"] = drain(h0) == [1, 2] and True
        # Reset-like: queue Input while not reading, then drain without waiting.
        inp(u, 3); inp(u, 4); time.sleep(0.05)
        res["Q3 Input queued before a later read is drainable"] = drain(h0) == [3, 4]
        drain(h1)
        # Close and reopen: does a reopened handle see Input queued for the old one?
        inp(u, 5); time.sleep(0.05); os.close(h1)
        h1 = os.open(node, os.O_RDWR | os.O_NONBLOCK)
        res["Q2 reopened handle inherits old handle's queue"] = 5 in drain(h1)
        drain(h0)
        # Queue depth and overflow policy.
        for t in range(100, 300):
            inp(u, t)
        time.sleep(0.2)
        got = drain(h0)
        res["Q5 queue depth (reports)"] = len(got)
        res["Q5 overflow keeps"] = ("oldest" if got and got[0] == 100 else
                                    "newest" if got and got[-1] == 299 else repr(got[:3]))
        # Output report passes through to the device as UHID_OUTPUT.
        pump(u)
        os.write(h0, bytes([0x21]) + bytes(63))
        seen = False
        for _ in range(20):
            if select.select([u], [], [], 0.05)[0]:
                t = struct.unpack_from("<I", os.read(u, EV_SIZE))[0]
                seen |= t == UHID_OUTPUT
        res["Q6 hidraw write reaches device as Output report"] = seen
        # Wrong-length Output writes: what size reaches the device?
        sizes = {}
        for n in (63, 65):
            pump(u)
            try:
                os.write(h0, bytes([0x21]) + bytes(n - 1))
            except OSError as e:
                sizes[n] = f"write failed: {e.strerror}"
                continue
            sizes[n] = "not delivered"
            for _ in range(20):
                if select.select([u], [], [], 0.05)[0]:
                    raw = os.read(u, EV_SIZE)
                    if struct.unpack_from("<I", raw)[0] == UHID_OUTPUT:
                        sizes[n] = f"delivered as {struct.unpack_from('<H', raw, 4 + 4096)[0]} bytes"
                        break
        res["Q7 63-byte Output write"] = sizes[63]
        res["Q7 65-byte Output write"] = sizes[65]
        os.close(h0); os.close(h1)
        print("kernel", os.uname().release, "node", node)
        for k, v in res.items():
            print(f"{k}: {v}")
        # Guarantees the OHBP channel-reset and handoff rules depend on.
        required = (not res["Q1 new handle sees Input sent before it opened"]
                    and not res["Q2 reopened handle inherits old handle's queue"]
                    and res["Q3 Input queued before a later read is drainable"])
        print("OHBP reset/handoff guarantees:", "hold" if required else "FAIL")
        return 0 if required else 1
    finally:
        os.write(u, ev(UHID_DESTROY, b""))
        os.close(u)

if __name__ == "__main__":
    sys.exit(main())
