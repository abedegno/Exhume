from pathlib import Path
import hashlib,io,json,os,sys,tempfile,types,unittest,zipfile,subprocess
from .test_archive import load,jar,TOOLS
HERE=TOOLS.parent;ROOT=HERE.parents[1]


def pin(path):return dict(path=str(Path(path).resolve()),sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest())


def tiny_class(name='p/Main',source='Main.java',value=1):
    # Original minimal public class, no methods. Structure is independent of reader.
    def utf(text):
        data=text.encode();return b'\1'+len(data).to_bytes(2,'big')+data
    pool=utf(name)+b'\7\0\1'+utf('java/lang/Object')+b'\7\0\3'+utf('SourceFile')+utf(source)
    return b'\xca\xfe\xba\xbe\0\0\0\x32\0\7'+pool+b'\0\x21\0\2\0\4\0\0\0\0\0\0\0\1\0\5\0\0\0\2\0\6'


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.api=load('jvm_project');self.assertIsNotNone(self.api,'JVM project runner is missing')
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()
        (self.root/'src/p').mkdir(parents=True);(self.root/'src/p/Main.java').write_text('original')
        self.host=self.root/'host';payload=tiny_class().hex();nested=tiny_class('p/Main$Inner').hex()
        self.host.write_text('#!'+sys.executable+'\n'+'''from pathlib import Path
import os,sys
assert not any(n in os.environ for n in ['JAVA_TOOL_OPTIONS','JDK_JAVA_OPTIONS','_JAVA_OPTIONS','CLASSPATH'])
a=sys.argv;o=Path(a[a.index('-d')+1]);o.mkdir(parents=True,exist_ok=True)
text=Path(a[-1]).read_text()
if text=='bad':raise SystemExit(3)
(o/'p').mkdir();raw=bytes.fromhex(PAYLOAD)
if text=='changed':raw=raw.replace(bytes.fromhex('00210002'),bytes.fromhex('00310002'))
if text=='foreign':raw=raw.replace(b'Main.java',b'EDIT.java')
(o/'p/Main.class').write_bytes(raw)
(o/'p/Main$Inner.class').write_bytes(bytes.fromhex(NESTED))
'''.replace('PAYLOAD',repr(payload)).replace('NESTED',repr(nested)))
        self.host.chmod(0o755);self.compiler=self.root/'compiler.jar';self.compiler.write_bytes(b'owned fake compiler')
        self.platform=self.root/'platform.jar';self.platform.write_bytes(b'owned fake platform')
        data=jar([('p/Main.class',tiny_class()),('p/Main$Inner.class',tiny_class('p/Main$Inner')),('data.txt',b'owned')])
        self.reference=self.root/'reference.jar';self.reference.write_bytes(data)
        archive=load('jvm_archive');layout=archive.extract(data,self.root/'resources');(self.root/'layout.json').write_text(json.dumps(layout))
        self.spec=dict(schema=1,sources=['src'],resources='resources',layout='layout.json',timeout=5,
            toolchain=dict(kind='javac',java=pin(self.host),compiler=pin(self.compiler),platform=pin(self.platform),runtime=[],classpath=[],source='1.6',target='1.6',debug='all',proc_none=True))
        self.manifest=self.root/'java.json';self.write_manifest();self.config=self.root/'exhume.toml'
        self.config.write_text('[project]\nname="owned JVM fixture"\n[toolchain]\nprofile="jvm-classic"\n[binary]\nimage="reference.jar"\nsha256="'+hashlib.sha256(data).hexdigest()+'"\n[jvm]\nmanifest="java.json"\n')
        self.cfg=types.SimpleNamespace(root=str(self.root),build=str(self.root/'build'),file=str(self.config),profile_dir=str(HERE),image=str(self.reference),raw={'jvm':{'manifest':'java.json'},'binary':{'sha256':hashlib.sha256(data).hexdigest()}})

    def write_manifest(self):self.manifest.write_text(json.dumps(self.spec))
    def build(self,exact=True,accept=False):return self.api.build(self.cfg,exact=exact,accept=accept)

    def test_exact_repeat_then_editable_change_and_raw_gate_failure(self):
        first=self.build(accept=True);second=self.build();self.assertEqual(first['sha256'],second['sha256']);self.assertTrue(first['classes']['equal']);self.assertFalse(first['runtime_tested']);self.assertFalse(first['complete_source_coverage'])
        (self.root/'src/p/Main.java').write_text('changed')
        report=self.build(False);self.assertFalse(report['whole_file_identity']);self.assertNotEqual(zipfile.ZipFile(report['output']).read('p/Main.class'),tiny_class())
        with self.assertRaises(ValueError):self.build()

    def test_bad_source_missing_class_and_exit_zero_without_output_fail(self):
        for text in ['bad','none']:
            if text=='bad':(self.root/'src/p/Main.java').write_text('bad')
            else:
                self.host.write_text('#!'+sys.executable+'\npass\n');self.spec['toolchain']['java']=pin(self.host);self.write_manifest()
            with self.assertRaises((ValueError,RuntimeError,OSError,subprocess.SubprocessError)):self.build()

    def test_failed_preflight_invalidates_old_acceptance_without_deleting_inputs(self):
        self.build(accept=True);self.manifest.write_text('{')
        with self.assertRaises(ValueError):self.build()
        folder=self.root/'build/jvm-classic';journal=json.loads((folder/'attempt.json').read_text());receipt=json.loads((folder/'accepted.json').read_text())
        self.assertEqual(journal['status'],'FAILED');self.assertNotEqual(journal['attempt'],receipt['attempt'])
        target=folder/'application.jar';old=target.read_bytes();self.spec['toolchain']['classpath']=[pin(target)];self.write_manifest()
        with self.assertRaises(ValueError):self.build()
        self.assertEqual(target.read_bytes(),old)

    def test_source_and_dependency_mutations_and_inherited_jvm_options(self):
        from unittest.mock import patch
        with patch.dict(os.environ,{'JAVA_TOOL_OPTIONS':'BAD','JDK_JAVA_OPTIONS':'BAD','_JAVA_OPTIONS':'BAD','CLASSPATH':'BAD'}):self.build()
        self.compiler.write_bytes(b'changed')
        with self.assertRaises(ValueError):self.build()

    def test_unsafe_sources_outputs_and_unknown_options_rejected(self):
        (self.root/'src/p/alias.java').symlink_to(self.root/'src/p/Main.java')
        with self.assertRaises(ValueError):self.build()
        (self.root/'src/p/alias.java').unlink();self.spec['sources']=['../outside'];self.write_manifest()
        with self.assertRaises(ValueError):self.build()
        self.spec['sources']=['src'];self.spec['toolchain']['options']=['-processor','Untrusted'];self.write_manifest()
        with self.assertRaises(ValueError):self.build()

    def test_sourcefile_group_must_belong_to_compiled_sources(self):
        (self.root/'src/p/Main.java').write_text('foreign')
        with self.assertRaises(ValueError):self.build(False)

    def test_timeout_invalidates_success(self):
        self.build(accept=True);self.host.write_text('#!'+sys.executable+'\nimport time;time.sleep(20)\n');self.spec['toolchain']['java']=pin(self.host);self.spec['timeout']=0.2;self.write_manifest()
        with self.assertRaises((RuntimeError,subprocess.TimeoutExpired)):self.build()
        folder=self.root/'build/jvm-classic';self.assertEqual(json.loads((folder/'attempt.json').read_text())['status'],'FAILED');self.assertFalse((folder/'accepted.json').exists())

    def test_common_whole_jar_cli_dispatch(self):
        for tool,args in [('build.py',['--all']),('match.py',['--all']),('verify.py',['--all']),('merge.py',['--all']),('gate.py',['check']),('gate.py',['exact']),('gate.py',['game'])]:
            result=subprocess.run([sys.executable,str(ROOT/'tools'/tool),'--config',str(self.config),*args],capture_output=True,text=True)
            with self.subTest(tool=tool,args=args):self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_programmatic_build_refuses_dos_fallback(self):
        from unittest.mock import patch
        sys.path.insert(0,str(ROOT/'tools'));import build as shared
        self.cfg.object_model='jvm-classfile'
        with patch('dosbatch.sessions',side_effect=AssertionError('DOS fallback')):
            with self.assertRaisesRegex(ValueError,'JVM'):shared.build(self.cfg,[])

    def test_same_classes_with_different_archive_metadata_cannot_pass_exact(self):
        replacement=jar([('p/Main.class',tiny_class()),('p/Main$Inner.class',tiny_class('p/Main$Inner')),('data.txt',b'changed resource')])
        self.reference.write_bytes(replacement);self.cfg.raw['binary']['sha256']=hashlib.sha256(replacement).hexdigest()
        with self.assertRaises(ValueError):self.build()

    def test_publisher_mutation_of_current_source_or_resources_is_rejected(self):
        for target in [self.root/'src/p/Main.java',self.root/'resources/data.txt',self.manifest]:
            with self.subTest(target=target):
                original=target.read_bytes();host=self.host.read_text()
                self.host.write_text(host+'\nPath('+repr(str(target))+').write_bytes(b"mutated")\n');self.spec['toolchain']['java']=pin(self.host);self.write_manifest()
                with self.assertRaises(ValueError):self.build()
                target.write_bytes(original);self.host.write_text(host);self.spec['toolchain']['java']=pin(self.host);self.write_manifest()

    def test_preflight_bookkeeping_preserves_manifest_at_journal_and_temporary(self):
        for name in ['attempt.json','attempt.json.tmp']:
            with self.subTest(name=name):
                self.cfg.raw['jvm']['manifest']='java.json';self.write_manifest();report=self.build(accept=True)
                folder=self.root/'build/jvm-classic';target=folder/name;payload=json.dumps(self.spec).encode();target.write_bytes(payload)
                self.cfg.raw['jvm']['manifest']='build/jvm-classic/'+name
                with self.assertRaises((ValueError,FileExistsError)):self.build()
                self.assertEqual(target.read_bytes(),payload)
                self.assertFalse(self.api.receipt_current(folder,report))
                # Remove only this fixture's manually replaced managed metadata.
                target.unlink();self.cfg.raw['jvm']['manifest']='java.json'

    def test_atomic_does_not_unlink_a_preexisting_temporary_input(self):
        api=load('jvm_io');target=self.root/'record.json';temporary=self.root/'record.json.tmp';temporary.write_bytes(b'owned input')
        with self.assertRaises(FileExistsError):api.atomic(target,b'new')
        self.assertEqual(temporary.read_bytes(),b'owned input')

    def test_reference_or_pin_at_existing_success_journal_is_preserved_and_invalidated(self):
        for kind in ['reference','pin']:
            with self.subTest(kind=kind):
                self.cfg.image=str(self.reference);self.spec['toolchain']['classpath']=[];self.write_manifest();report=self.build(accept=True)
                folder=self.root/'build/jvm-classic';journal=folder/'attempt.json';before=journal.read_bytes()
                self.assertTrue(self.api.receipt_current(folder,report))
                if kind=='reference':self.cfg.image=str(journal)
                else:self.spec['toolchain']['classpath']=[pin(journal)];self.write_manifest()
                with self.assertRaises(ValueError):self.build()
                self.assertEqual(journal.read_bytes(),before)
                self.assertFalse(self.api.receipt_current(folder,report))

    def test_schema2_step_pins_are_protected_before_cleanup_or_journal_write(self):
        report=self.build(accept=True);folder=self.root/'build/jvm-classic';journal=folder/'attempt.json';before=journal.read_bytes()
        self.spec['schema']=2;self.spec['transforms']=[dict(kind='relocate',java=pin(self.host),runtime=[],classpath=[],tool=pin(journal),prefixes=[{'from':'p/','to':'q/'}])];self.write_manifest()
        with self.assertRaises(ValueError):self.build()
        self.assertEqual(journal.read_bytes(),before);self.assertFalse(self.api.receipt_current(folder,report))

    def test_schema2_failed_transform_invalidates_old_acceptance(self):
        self.build(accept=True);self.spec['schema']=2;self.spec['transforms']=[dict(kind='relocate',java=pin(self.host),runtime=[],classpath=[],tool=pin(self.compiler),prefixes=[{'from':'p/','to':'q/'}])];self.write_manifest()
        with self.assertRaises((RuntimeError,ValueError,OSError)):self.build()
        folder=self.root/'build/jvm-classic';self.assertFalse((folder/'accepted.json').exists());self.assertEqual(json.loads((folder/'attempt.json').read_text())['status'],'FAILED')

    def test_malformed_transform_pin_still_protects_its_declared_input(self):
        report=self.build(accept=True);folder=self.root/'build/jvm-classic';journal=folder/'attempt.json';before=journal.read_bytes()
        malformed=dict(pin(journal),unexpected=True)
        self.spec['schema']=2;self.spec['transforms']=[dict(kind='relocate',java=pin(self.host),runtime=[],classpath=[],tool=malformed,prefixes=[{'from':'p/','to':'q/'}])];self.write_manifest()
        with self.assertRaises(ValueError):self.build()
        self.assertEqual(journal.read_bytes(),before);self.assertFalse(self.api.receipt_current(folder,report))
