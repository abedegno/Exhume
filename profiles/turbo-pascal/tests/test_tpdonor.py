"""Tests for extracting string evidence from Pascal donor source."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import tpdonor


class DonorSourceTest(unittest.TestCase):
    def test_short_and_escaped_literals_preserve_following_evidence(self):
        source = (
            "unit Donor;\n"
            "interface\n"
            "implementation\n"
            "procedure Configure;\n"
            "begin\n"
            "  case command of\n"
            "    '2': getsecrange('Call allowance per day');\n"
            "    '3': WriteLn('Couldn''t open the file');\n"
            "  end;\n"
            f"  WriteLn('{'x' * 81}', 'Configuration finished')\n"
            "end;\n"
            "end.\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "DONOR.PAS"
            path.write_text(source)
            donor = tpdonor.parse_donor_file("sample", directory, str(path))
        expected = {"Call allowance per day", "Couldn't open the file", "Configuration finished"}
        self.assertEqual(donor.literals, expected)
        self.assertEqual(donor.routines[0].literals, expected)
