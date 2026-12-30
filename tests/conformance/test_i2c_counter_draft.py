# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Hardware-free checks for the unassigned I2C byte-counter proposal."""

import json
import unittest
from pathlib import Path


VECTORS = json.loads(
    Path(__file__).with_name("ohbp-i2c-counters-draft.json").read_text(
        encoding="utf-8"
    )
)
OFFSETS = {
    "counter_resets": 18,
    "counter_transactions": 22,
    "counter_tx_bytes": 26,
    "counter_rx_bytes": 30,
    "counter_faults": 34,
    "counter_discards": 38,
}
EVENTS = {
    "address_ack",
    "write_ack",
    "write_nack",
    "read_ack",
    "read_nack",
    "read_incomplete",
    "unknown_progress",
    "channel_reset",
    "superseded",
}


class DraftCounterVectors(unittest.TestCase):
    def test_info_counters(self):
        for case in VECTORS["info_cases"]:
            with self.subTest(case=case["name"]):
                report = bytes.fromhex(case["report"])
                self.assertEqual(len(report), 64)
                self.assertEqual(report[0], 0x20)
                self.assertEqual(report[42:], bytes(22))
                actual = {
                    name: int.from_bytes(report[offset:offset + 4], "little")
                    for name, offset in OFFSETS.items()
                }
                self.assertEqual(actual, case["expected"])

    def test_best_effort_bounds(self):
        for case in VECTORS["counter_cases"]:
            with self.subTest(case=case["name"]):
                events = case["events"]
                self.assertTrue(set(events) <= EVENTS)
                confirmed = {
                    "tx": events.count("write_ack"),
                    "rx": events.count("read_ack") + events.count("read_nack"),
                }
                valid = all(
                    (case["after"][direction] - case["before"][direction])
                    % (1 << 32) <= confirmed[direction]
                    for direction in ("tx", "rx")
                )
                self.assertEqual(valid, case["valid"])


if __name__ == "__main__":
    unittest.main()
