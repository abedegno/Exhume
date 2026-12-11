"""Vampyr-derived recovery contracts; synthetic inputs, no Borland binaries."""
import hashlib
from contextlib import redirect_stderr
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
import tpbinobj
import tplock
import tpprobe


class BinObjTests(unittest.TestCase):
    def records(self, data):
        result = []
        while data:
            kind, size = struct.unpack('<BH', data[:3])
            record = data[:3 + size]
            self.assertEqual(len(record), 3 + size)
            self.assertEqual(sum(record) & 255, 0)
            result.append((kind, record[3:-1]))
            data = data[3 + size:]
        return result

    def test_binobj_layout_checksum_symbol_and_chunk_boundaries(self):
        for size in [0, 1, 1023, 1024, 1025, 65535]:
            with self.subTest(size=size):
                source = bytes(i & 255 for i in range(size))
                obj = tpbinobj.binary_object(source, 'FixtureData')
                records = self.records(obj)
                self.assertEqual([kind for kind, _ in records[:4]], [0x80, 0x96, 0x98, 0x90])
                self.assertEqual(records[2][1], b'\x28' + struct.pack('<H', size) + b'\x02\x01\x01')
                self.assertIn(b'FIXTUREDATA', records[3][1])
                payload = bytearray()
                for kind, body in records[4:-1]:
                    self.assertEqual(kind, 0xa0)
                    self.assertEqual(body[0], 1)
                    self.assertEqual(struct.unpack('<H', body[1:3])[0], len(payload))
                    self.assertLessEqual(len(body[3:]), 1024)
                    payload.extend(body[3:])
                self.assertEqual(bytes(payload), source)
                self.assertEqual(records[-1], (0x8a, b'\0'))
                self.assertEqual(obj, tpbinobj.binary_object(source, 'FixtureData'))

    def test_wrong_expected_object_hash_preserves_existing_output(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'input.dat'; source.write_bytes(b'synthetic data')
            destination = Path(folder) / 'output.obj'; destination.write_bytes(b'keep this')
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                tpbinobj.main([str(source), str(destination), '--symbol', 'DATA', '--sha256', '0' * 64])
            self.assertEqual(destination.read_bytes(), b'keep this')

    def test_rejects_oversize_and_invalid_public_symbols(self):
        with self.assertRaises(ValueError):
            tpbinobj.binary_object(bytes(65536), 'DATA')
        for name in ['', 'not a name', '1bad', 'x' * 256, 'café']:
            with self.subTest(name=name), self.assertRaises(ValueError):
                tpbinobj.binary_object(b'a', name)


class LockTests(unittest.TestCase):
    def test_capture_and_verify_external_units_driver_and_case(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            for name in ['TPC.EXE', 'TURBO.TPL', 'graph.tpu', 'EGAVGA.BGI']:
                (home / name).write_bytes(name.encode())
            lock = tplock.capture(home, ['TPC.EXE', 'TURBO.TPL', 'GRAPH.TPU', 'EGAVGA.BGI'])
            self.assertEqual(lock['files']['GRAPH.TPU'], hashlib.sha256(b'graph.tpu').hexdigest())
            tplock.verify(home, lock)
            (home / 'graph.tpu').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError, 'GRAPH.TPU'):
                tplock.verify(home, lock)
            (home / 'graph.tpu').unlink()
            with self.assertRaises(ValueError):
                tplock.verify(home, lock)

    def test_lock_rejects_unsafe_names_and_bad_hashes(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            for lock in [{'files': {'../TPC.EXE': '0' * 64}}, {'files': {}},
                         {'files': {'TPC.EXE': 'invalid'}}, {'format': 999, 'files': {'TPC.EXE': '0' * 64}}]:
                with self.subTest(lock=lock), self.assertRaises(ValueError):
                    tplock.verify(home, lock)


class ProbeTests(unittest.TestCase):
    def row(self, name, matched, windows=0, unexplained=0):
        return {'candidate': name, 'units': {'SYSTEM': {'matched': matched, 'unexplained': unexplained,
                'exclusive_exact_windows': windows}}, 'errors': []}

    def test_ambiguous_rtl_matches_are_reported_not_guessed(self):
        report = tpprobe.rank_candidates([self.row('tp50', True), self.row('tp55', True, 4)])
        self.assertEqual(report['status'], 'ambiguous')
        self.assertIsNone(report['selected'])
        self.assertEqual(report['candidates'][0]['candidate'], 'tp55')

    def test_heuristic_fingerprint_never_promotes_failed_probe(self):
        report = tpprobe.rank_candidates([self.row('tp55', False, 10, 1), self.row('tp60', False, 0, 99)])
        self.assertEqual(report['status'], 'inconclusive')
        self.assertIsNone(report['selected'])
        report = tpprobe.rank_candidates([self.row('tp55', True), self.row('tp60', False, 10, 1)])
        self.assertEqual(report['selected'], 'tp55')
        row = self.row('tp55', True)
        row['units']['GRAPH'] = {'matched': False, 'unexplained': 1}
        self.assertIsNone(tpprobe.rank_candidates([row])['selected'])
        row['units']['GRAPH']['matched'] = True
        row['errors'] = ['compile failure']
        self.assertIsNone(tpprobe.rank_candidates([row])['selected'])

    def test_exclusive_windows_count_independent_target_blocks_not_overlaps(self):
        target = bytes(range(96))
        counts = tpprobe.exclusive_windows(target, {'tp50': b'other', 'tp55': target, 'tp60': b'also other'})
        self.assertEqual(counts['tp55'], 3)
        counts = tpprobe.exclusive_windows(target, {'tp50': target, 'tp55': target})
        self.assertEqual(counts, {'tp50': 0, 'tp55': 0})


class ProbeIntegrationTests(unittest.TestCase):
    def project(self, folder):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_tpmatch
        import tptc
        cfg, settings, meta = test_tpmatch.make_synthetic_project(folder)
        homes = []
        for name in ['tp50', 'tp55']:
            home = Path(folder) / name; home.mkdir()
            (home / 'TPC.EXE').write_bytes(name.encode())
            (home / 'TURBO.TPL').write_bytes(b'synthetic')
            homes.append(str(home))
        return settings, tptc.Toolchain(settings, runner=test_tpmatch.make_fake_tpc_runner()), homes

    def test_multi_candidate_report_has_hashes_and_rejects_incomplete_set(self):
        import tptc
        with tempfile.TemporaryDirectory() as folder:
            settings, compiler, homes = self.project(folder)
            report = tptc.probe_candidates(compiler, settings, homes, ['SYSTEM'])
            self.assertEqual(report['status'], 'ambiguous')
            self.assertEqual(len(report['target_sha256']), 64)
            self.assertEqual(report['candidates'][0]['files']['TURBO.TPL'], hashlib.sha256(b'synthetic').hexdigest())
            broken = Path(folder) / 'broken'; broken.mkdir()
            report = tptc.probe_candidates(compiler, settings, [homes[0], str(broken)], ['SYSTEM'])
            self.assertEqual(report['status'], 'incomplete')
            self.assertIsNone(report['selected'])

    def test_lock_prevents_cached_gate_from_hiding_modified_driver(self):
        import argparse
        from dataclasses import replace
        import json
        import tpgate
        import tptc
        with tempfile.TemporaryDirectory() as folder:
            settings, compiler, homes = self.project(folder)
            home = Path(homes[0]); (home / 'EGAVGA.BGI').write_bytes(b'original driver')
            lock = Path(folder) / 'toolchain.lock.json'
            lock.write_text(json.dumps(tplock.capture(home, ['TPC.EXE', 'TURBO.TPL', 'EGAVGA.BGI'])))
            settings = replace(settings, toolchain_home=str(home), toolchain_lock=str(lock))
            compiler.s = settings
            compiler._check_home()
            args = argparse.Namespace(all=False, fast=True, no_build=False, units=None,
                                      include_wip=False, fail_test=False, exact=False, verbose=False)
            self.assertEqual(tpgate.run_gate(compiler, settings, args), 0)
            self.assertTrue((Path(settings.build) / 'tp/gate_state.json').exists())
            (home / 'EGAVGA.BGI').write_bytes(b'wrong driver')
            self.assertEqual(tpgate.run_gate(compiler, settings, args), 1)
            with self.assertRaises(tptc.ToolError):
                compiler._check_home()
