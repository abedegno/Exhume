"""Original-driver palette oracle and synthetic Pascal file-layout contracts."""
from pathlib import Path
import sys
import tempfile
import unittest

PROFILE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROFILE / 'tools'))
import tppalette
import tplayout


class PortContracts(unittest.TestCase):
    def test_all_64_inputs_match_original_egalo_driver_readback(self):
        oracle = PROFILE / 'examples/port-contracts/ega200-palette.csv'
        self.assertEqual(tppalette.verify_oracle(oracle), 64)
        self.assertEqual(tppalette.egalo_rgb(6), (170, 85, 0))
        self.assertEqual(tppalette.egalo_rgb(22), (255, 255, 85))
        self.assertEqual(tppalette.egalo_rgb(23), (255, 255, 255))
        self.assertEqual(tppalette.egalo_rgb(24), (85, 85, 85))
        for value in [-1, 64]:
            with self.assertRaises(ValueError):
                tppalette.egalo_rgb(value)

    def test_oracle_rejects_wrong_mode_missing_inputs_and_bad_colors(self):
        original = (PROFILE / 'examples/port-contracts/ega200-palette.csv').read_text()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'oracle.csv'
            for text in [original.replace('mode,14', 'mode,16'),
                         '\n'.join(original.splitlines()[:-1]) + '\n',
                         original.replace('0,0,0,0,0', '0,0,0,0,21')]:
                path.write_text(text)
                with self.assertRaises(ValueError):
                    tppalette.verify_oracle(path)

    def test_native_file_is_compared_to_explicit_dos_bytes(self):
        expected = bytes.fromhex('0650415343414c00000000072efb04030201631415161718ff')
        self.assertEqual(len(expected), 25)
        tplayout.verify_bytes(expected)
        with self.assertRaises(ValueError):
            tplayout.verify_bytes(expected[:-1])
        mutated = bytearray(expected); mutated[12:14] = b'\xfb\x2e'
        with self.assertRaises(ValueError):
            tplayout.verify_bytes(mutated)
