from pathlib import Path
import copy,json,os,subprocess,tempfile,types,unittest,zipfile
from .test_archive import load,jar,TOOLS
from . import test_project as fixture_api
from .test_project import pin


class LegacyLevelTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture_api.ProjectTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)

    def test_measured_pair_is_admitted_and_unqualified_cross_pairs_stay_rejected(self):
        t=self.fixture;tc=t.spec['toolchain'];tc.update(source='1.3',target='1.2',debug='none');t.write_manifest()
        spec,*_=t.api._spec(t.root,t.cfg,t.root/'build/jvm-classic')
        self.assertEqual((spec['toolchain']['source'],spec['toolchain']['target']),('1.3','1.2'))
        for source in ['1.5','1.6']:
            for target in ['1.5','1.6']:
                tc.update(source=source,target=target);t.write_manifest();t.api._spec(t.root,t.cfg,t.root/'build/jvm-classic')
        for source,target in [('1.3','1.5'),('1.5','1.2'),('1.4','1.2'),('1.2','1.2')]:
            tc.update(source=source,target=target);t.write_manifest()
            with self.subTest(source=source,target=target),self.assertRaises(ValueError):t.api._spec(t.root,t.cfg,t.root/'build/jvm-classic')


@unittest.skipUnless(os.environ.get('EXHUME_JVM_CONFIG'),'requires supplied historical javac pins')
class LegacyNativeTests(unittest.TestCase):
    def test_owned_legacy_source_repeats_raw_class46_and_jar_then_accepts_edit(self):
        tc=copy.deepcopy(json.loads(Path(os.environ['EXHUME_JVM_CONFIG']).read_text())['toolchains'][0]);tc.update(source='1.3',target='1.2',debug='none')
        if tc['kind']!='javac':self.skipTest('qualification uses historical javac')
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();source=root/'src';source.mkdir();entry=source/'LegacyProbe.java';entry.write_text('public class LegacyProbe { public int value() { return 7; } }\n');before=root/'before';before.mkdir()
            command=[tc['java']['path'],str(TOOLS/'LegacyJavac.java'),tc['compiler']['path'],'-source','1.3','-target','1.2','-g:none','-encoding','UTF-8',*(['-proc:none'] if tc['proc_none'] else []),'-bootclasspath',tc['platform']['path'],'-d',str(before),str(entry)]
            completed=subprocess.run(command,capture_output=True,text=True,timeout=120);self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
            original=(before/'LegacyProbe.class').read_bytes();self.assertEqual(original[6:8],b'\x00\x2e')
            reference=jar([('LegacyProbe.class',original)]);(root/'reference.jar').write_bytes(reference)
            layout=load('jvm_archive').extract(reference,root/'resources');(root/'layout.json').write_text(json.dumps(layout))
            (root/'java.json').write_text(json.dumps(dict(schema=1,sources=['src'],resources='resources',layout='layout.json',timeout=120,toolchain=tc)));(root/'exhume.toml').write_text('owned legacy fixture')
            cfg=types.SimpleNamespace(root=str(root),build=str(root/'build'),file=str(root/'exhume.toml'),profile_dir=str(TOOLS.parent),image=str(root/'reference.jar'),raw={'jvm':{'manifest':'java.json'},'binary':{'sha256':pin(root/'reference.jar')['sha256']}})
            api=load('jvm_project');first=api.build(cfg,exact=True);second=api.build(cfg,exact=True)
            self.assertEqual(first['sha256'],second['sha256']);self.assertEqual(Path(second['output']).read_bytes(),reference)
            entry.write_text(entry.read_text().replace('return 7','return 8'));edited=api.build(cfg)
            with zipfile.ZipFile(edited['output']) as archive:
                changed=archive.read('LegacyProbe.class');self.assertEqual(changed[6:8],b'\x00\x2e');self.assertNotEqual(changed,original)
            with self.assertRaises(ValueError):api.build(cfg,exact=True)
