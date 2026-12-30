# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

import re
import unittest
from pathlib import Path


class UsbDescriptorTest(unittest.TestCase):
    def test_report_descriptor_matches_protocol(self):
        source = (Path(__file__).parent / "../../../src/integration/tinyusb/usb_descriptors.c").read_text(
            encoding="utf-8"
        )
        match = re.search(
            r"hid_report_descriptor\[\]\s*=\s*\{(.*?)\};", source, re.DOTALL
        )
        self.assertIsNotNone(match)
        assert match is not None
        body = match.group(1)
        self.assertRegex(body, r"^\s*(?:0x[0-9a-fA-F]+\s*,\s*)*0x[0-9a-fA-F]+\s*,?\s*$")
        descriptor = bytes(int(value, 16) for value in re.findall(r"0x[0-9a-fA-F]+", body))
        expected = bytes.fromhex(
            "06 4f ff 0a 42 48 a1 01 15 00 26 ff 00 75 08 "
            "85 01 09 04 95 3f b1 02 "
            "85 02 09 07 95 3f b1 02 "
            "85 20 09 05 95 3f b1 02 "
            "85 21 09 02 95 3f 91 02 "
            "09 03 95 3f 81 02 "
            "85 40 09 06 95 3f b1 02 "
            "85 41 09 02 95 3f 91 02 "
            "09 03 95 3f 81 02 c0"
        )
        self.assertEqual(descriptor, expected)


if __name__ == "__main__":
    unittest.main()
