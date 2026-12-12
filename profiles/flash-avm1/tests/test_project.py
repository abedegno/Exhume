from pathlib import Path
import hashlib,importlib.util,json,sys,tempfile,types,unittest,subprocess
HERE=Path(__file__).resolve().parents[1];ROOT=HERE.parents[1];sys.path.insert(0,str(HERE/'tools'))
from .test_assets import load
from .synthetic import sample


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.api=load('project');self.assertIsNotNone(self.api,'Flash project runner is missing')
        self.assets=load('assets');self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);(self.root/'src').mkdir();(self.root/'src/main.txt').write_text('original')
        (self.root/'synthetic.py').write_bytes((HERE/'tests/synthetic.py').read_bytes())
        self.driver=self.root/'publish.py';self.driver.write_text('from pathlib import Path\nimport sys\nfrom synthetic import sample\nPath(sys.argv[1]).write_bytes(sample(second=Path("src/main.txt").read_text()))\n')
        layout=self.assets.extract(sample(),self.root/'assets/objects');(self.root/'assets/layout.json').write_text(json.dumps(layout))
        python=Path(sys.executable).resolve();self.spec=dict(schema=1,inputs=['src','publish.py','synthetic.py'],
             tools={'python':dict(path=str(python),sha256=hashlib.sha256(python.read_bytes()).hexdigest())},
             dependencies={},publisher=dict(command=['{tool_python}','{stage}/publish.py','{output}'],timeout=10),
             layout='assets/layout.json',assets='assets/objects')
        self.manifest=self.root/'flash.json';self.write_manifest()
        (self.root/'reference.swf').write_bytes(sample());self.config=self.root/'exhume.toml'
        self.config.write_text('[project]\nname="owned synthetic Flash"\n[toolchain]\nprofile="flash-avm1"\n[binary]\nimage="reference.swf"\nsha256="'+hashlib.sha256(sample()).hexdigest()+'"\n[flash]\nmanifest="flash.json"\n')
        self.cfg=types.SimpleNamespace(root=str(self.root),build=str(self.root/'build'),image=str(self.root/'reference.swf'),file=str(self.config),profile_dir=str(HERE),raw={'flash':{'manifest':'flash.json'},'binary':{'sha256':hashlib.sha256(sample()).hexdigest()}})

    def write_manifest(self):self.manifest.write_text(json.dumps(self.spec))
    def build(self,exact=False):return self.api.build(self.cfg,exact=exact)

    def test_fresh_exact_then_editable_code_without_recovery_source_pins(self):
        report=self.build(True);self.assertTrue(report['whole_file_identity']);self.assertTrue(report['fresh_publisher_output']);self.assertFalse(report['complete_source_coverage']);self.assertFalse(report['runtime_tested'])
        (self.root/'src/main.txt').write_text('EDITABLE-'+('x'*200))
        report=self.build();self.assertFalse(report['whole_file_identity']);self.assertIn(b'EDITABLE-',Path(report['output']).read_bytes())
        with self.assertRaises(ValueError):self.build(True)
        self.assertFalse((self.root/'build/flash-avm1/gate.json').exists())

    def test_failed_publisher_invalidates_prior_success_and_output(self):
        self.build(True);self.driver.write_text('raise SystemExit(7)\n')
        with self.assertRaises((ValueError,RuntimeError,subprocess.CalledProcessError)):self.build(True)
        for n in ['gate.json','accepted.json','build.json','movie.swf']:self.assertFalse((self.root/'build/flash-avm1'/n).exists(),n)

    def test_exit_zero_without_fresh_output_is_failure(self):
        self.driver.write_text('pass\n')
        with self.assertRaises((ValueError,RuntimeError,FileNotFoundError)):self.build(True)

    def test_publisher_cannot_mutate_source_manifest_tool_or_passive_assets_unnoticed(self):
        for target in ['src/main.txt','flash.json','assets/layout.json','assets/objects/'+next((self.root/'assets/objects').iterdir()).name]:
            old=(self.root/target).read_bytes();driver=self.driver.read_text()
            self.driver.write_text(driver+'Path('+repr(str(self.root/target))+').write_bytes(b"changed")\n')
            with self.subTest(target=target),self.assertRaises((ValueError,RuntimeError)):self.build(True)
            (self.root/target).write_bytes(old);self.driver.write_text(driver)

    def test_declared_dependency_and_configuration_are_checked_before_and_after(self):
        tool=self.root/'tool.bin';tool.write_bytes(b'tool');self.spec['dependencies']={'runtime':{'path':str(tool),'sha256':hashlib.sha256(b'tool').hexdigest()}};self.write_manifest()
        self.driver.write_text(self.driver.read_text()+'Path('+repr(str(tool))+').write_bytes(b"changed")\n')
        with self.assertRaises(ValueError):self.build(True)

    def test_symlink_input_and_output_source_escape_rejected(self):
        (self.root/'src/alias').symlink_to(self.root/'reference.swf')
        with self.assertRaises(ValueError):self.build(True)
        (self.root/'src/alias').unlink();self.spec['inputs']=['../outside'];self.write_manifest()
        with self.assertRaises(ValueError):self.build(True)
        self.spec['inputs']=['src','publish.py','synthetic.py'];self.write_manifest();self.cfg.build=str(self.root/'src')
        with self.assertRaises(ValueError):self.build(True)

    def test_unpinned_or_changed_reference_and_undeclared_executable_rejected(self):
        self.cfg.raw['binary']['sha256']='0'*64
        with self.assertRaises(ValueError):self.build(True)
        self.cfg.raw['binary']['sha256']=hashlib.sha256(sample()).hexdigest();self.spec['publisher']['command'][0]='python3';self.write_manifest()
        with self.assertRaises(ValueError):self.build(True)


    def test_build_directory_cannot_delete_the_reference_or_its_configuration(self):
        folder=self.root/'build/flash-avm1';folder.mkdir(parents=True)
        target=folder/'movie.swf';target.write_bytes(sample());self.cfg.image=str(target)
        with self.assertRaises(ValueError):self.build(True)
        self.assertEqual(target.read_bytes(),sample())


    def test_preflight_failure_invalidates_acceptance(self):
        for failure in ['malformed','missing','invalid_path']:
            with self.subTest(failure=failure):
                self.write_manifest();self.api.build(self.cfg,exact=True,accept=True)
                if failure=='malformed':self.manifest.write_text('{')
                elif failure=='missing':self.manifest.unlink()
                else:
                    self.spec['inputs']=['../outside'];self.write_manifest()
                with self.assertRaises((ValueError,OSError,KeyError)):self.build(True)
                state=json.loads((self.root/'build/flash-avm1/attempt.json').read_text())
                self.assertEqual(state['status'],'FAILED')
                receipt=json.loads((self.root/'build/flash-avm1/accepted.json').read_text())
                self.assertNotEqual(state['attempt'],receipt['attempt'])
                self.spec['inputs']=['src','publish.py','synthetic.py']

    def test_overlapping_tool_and_dependency_are_preserved(self):
        for kind,tree in [('tools',False),('dependencies',False),('dependencies',True)]:
            with self.subTest(kind=kind,tree=tree):
                self.write_manifest();self.api.build(self.cfg,exact=True,accept=True)
                folder=self.root/'build/flash-avm1';target=folder/'movie.swf';before=target.read_bytes()
                row=dict(path=str(folder if tree else target))
                if tree:row['files']={'movie.swf':hashlib.sha256(before).hexdigest()}
                else:row['sha256']=hashlib.sha256(before).hexdigest()
                self.spec[kind]['overlap']=row;self.write_manifest()
                with self.assertRaises(ValueError):self.build(True)
                self.assertEqual(target.read_bytes(),before)
                state=json.loads((folder/'attempt.json').read_text())
                self.assertEqual(state['status'],'FAILED')
                del self.spec[kind]['overlap']

    def test_outer_timeout_allows_restoration_and_reaps_descendant(self):
        import os,time
        sdk=self.root/'sdk';(sdk/'aso').mkdir(parents=True);(sdk/'aso/old').write_text('old')
        registry=self.root/'registry';registry.write_text('previous')
        child_pid=self.root/'child.pid'
        self.driver.write_text("""import sys,signal,subprocess
from pathlib import Path
sys.path.insert(0, TOOLS)
from publisher import compiler_context,cancellation_context
root=Path(ROOT)
with cancellation_context():
    with compiler_context(root/'sdk',root/'backup','current',lambda:(root/'registry').read_text(),lambda v:(root/'registry').write_text(v)):
        child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])
        (root/'child.pid').write_text(str(child.pid))
        try:child.wait()
        finally:
            child.terminate();child.wait()
""".replace('TOOLS',repr(str(HERE/'tools'))).replace('ROOT',repr(str(self.root))))
        self.spec['publisher']['timeout']=0.8;self.write_manifest()
        with self.assertRaises((RuntimeError,subprocess.TimeoutExpired)):self.build()
        self.assertEqual(registry.read_text(),'previous')
        self.assertEqual((sdk/'aso/old').read_text(),'old');self.assertFalse((self.root/'backup').exists())
        self.assertTrue(child_pid.exists(),'fixture did not reach compiler context')
        with self.assertRaises(ProcessLookupError):os.kill(int(child_pid.read_text()),0)

    def test_programmatic_build_refuses_dos_fallback(self):
        from unittest.mock import patch
        sys.path.insert(0,str(ROOT/'tools'));import build as common_build
        self.cfg.object_model='swf-avm1'
        with patch('dosbatch.sessions',side_effect=AssertionError('DOS fallback')):
            with self.assertRaisesRegex(ValueError,'Flash8/AVM1'):common_build.build(self.cfg,[])

    def test_common_cli_whole_movie_dispatch(self):
        for tool,args in [('build.py',['--all']),('match.py',['--all']),('verify.py',['--all']),('merge.py',['--all']),('gate.py',['check']),('gate.py',['exact']),('gate.py',['game'])]:
            result=subprocess.run([sys.executable,str(ROOT/'tools'/tool),'--config',str(self.config),*args],capture_output=True,text=True)
            with self.subTest(tool=tool,args=args):self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertTrue((self.root/'build/flash-avm1/build.json').exists())

    def test_direct_inspect_and_extract_commands_require_no_compiler(self):
        result=subprocess.run([sys.executable,str(HERE/'tools/flash.py'),'inspect',str(self.root/'reference.swf')],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr);self.assertEqual(json.loads(result.stdout)['action_sections'],2)
