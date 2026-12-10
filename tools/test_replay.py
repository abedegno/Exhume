"""Replay comparison checks using synthetic checkpoint files."""
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest


REPLAY = Path(__file__).with_name('replay.py')


def checkpoint(number, sections):
    header = struct.pack('<4sHHIIH', b'CKPT', 2, number, 0, 0, len(sections))
    return header + b''.join(
        struct.pack('<4sI', tag, len(data)) + data for tag, data in sections.items()
    )


class ReplayCompareTests(unittest.TestCase):
    def compare(self, tag, include_segments):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            config = root / 'exhume.toml'
            config.write_text(
                '[replay.segments]\nfirst_block_para = 0x1000\n'
                'exe_range = [0x1000, 0x1100]\n',
                encoding='utf-8',
            )
            for name, base, word in [('a', 0x1000, 0x1010), ('b', 0x1010, 0x1020)]:
                segment = struct.pack('<H', base)
                payload = struct.pack('<H', word)
                if tag == b'SCRN':
                    payload += bytes(320 * 200 - len(payload))
                sections = {tag: payload}
                if include_segments:
                    sections[b'SEGS'] = segment
                dump = checkpoint(0, sections) + checkpoint(1, {b'SEGS': segment})
                (root / name).write_bytes(dump)
            return subprocess.run(
                [sys.executable, str(REPLAY), '--config', str(config),
                 'compare', str(root / 'a'), str(root / 'b')],
                capture_output=True, text=True,
            )

    def test_pixel_differences_are_reported_with_or_without_a_segment_table(self):
        for include_segments in (True, False):
            with self.subTest(include_segments=include_segments):
                result = self.compare(b'SCRN', include_segments)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn('SCRN 1 of 64000 pixels differ', result.stdout)

    def test_relocated_memory_words_match_with_or_without_a_segment_table(self):
        for include_segments in (True, False):
            with self.subTest(include_segments=include_segments):
                result = self.compare(b'GFX ', include_segments)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
