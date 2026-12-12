"""Owned qualification fixtures; historical tools are supplied externally."""
from pathlib import Path
import json,os,subprocess,tempfile,types,unittest,zipfile
from .test_archive import load,jar,TOOLS
from .test_project import pin


@unittest.skipUnless(os.environ.get('EXHUME_TRANSFORM_CONFIG'),'requires supplied Jar Jar/JiBX tool pins')
class HistoricalNativeTests(unittest.TestCase):
    def test_binding_then_relocation_repeat_edit_and_retained_evidence(self):
        settings=json.loads(Path(os.environ['EXHUME_TRANSFORM_CONFIG']).read_text());tc=settings['compiler']
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();source=root/'src/owned';source.mkdir(parents=True)
            entry=source/'Record.java';entry.write_text('package owned; public class Record { public String value; public Record() {} public String label() { return "OWNED_ONE"; } }\n')
            definition=root/'binding.xml';definition.write_text('<binding name="owned" package="owned"><mapping name="record" class="owned.Record"><value name="value" field="value"/></mapping></binding>')
            binding=dict(settings['jibx'],generated=['owned/JiBX_ownedFactory.class','owned/JiBX_ownedRecord_access.class'])
            steps=[binding,settings['relocate']];original=root/'original';original.mkdir()
            command=[tc['java']['path'],str(TOOLS/'LegacyJavac.java'),tc['compiler']['path'],'-source',tc['source'],'-target',tc['target'],'-g','-proc:none','-bootclasspath',tc['platform']['path'],'-d',str(original),str(entry)]
            result=subprocess.run(command,capture_output=True,text=True,timeout=120);self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            api=load('jvm_project');transforms=load('jvm_transforms')
            baseline,records=transforms.apply(root,steps,original,root/'baseline-evidence',dict(os.environ),120,api._run)
            self.assertEqual(set(baseline),{'moved/Record.class','moved/JiBX_ownedFactory.class','moved/JiBX_ownedRecord_access.class'})
            reference=jar([*sorted(baseline.items()),('data.txt',b'owned')]);(root/'reference.jar').write_bytes(reference)
            layout=load('jvm_archive').extract(reference,root/'resources');(root/'layout.json').write_text(json.dumps(layout))
            spec=dict(schema=2,sources=['src'],resources='resources',layout='layout.json',timeout=120,toolchain=tc,transforms=steps)
            (root/'java.json').write_text(json.dumps(spec));(root/'exhume.toml').write_text('owned native historical fixture')
            cfg=types.SimpleNamespace(root=str(root),build=str(root/'build'),file=str(root/'exhume.toml'),profile_dir=str(TOOLS.parent),image=str(root/'reference.jar'),raw={'jvm':{'manifest':'java.json'},'binary':{'sha256':pin(root/'reference.jar')['sha256']}})
            first=api.build(cfg,exact=True,accept=True);second=api.build(cfg,exact=True,accept=True)
            self.assertEqual(first['sha256'],second['sha256']);self.assertTrue(transforms.verify_evidence(second))
            self.assertEqual(second['transformations'][0]['generated'],binding['generated'])
            evidence=Path(second['evidence']['root']);before=evidence/'compiler/owned/Record.class';saved=before.read_bytes();before.write_bytes(saved+b'tampered')
            with self.assertRaises(ValueError):transforms.verify_evidence(second)
            before.write_bytes(saved);self.assertTrue(transforms.verify_evidence(second))
            entry.write_text(entry.read_text().replace('OWNED_ONE','OWNED_SECOND_LONGER'));edited=api.build(cfg)
            with zipfile.ZipFile(edited['output']) as archive:self.assertIn(b'OWNED_SECOND_LONGER',archive.read('moved/Record.class'))
            with self.assertRaises(ValueError):api.build(cfg,exact=True)
            definition.write_text(definition.read_text().replace('name="record"','name="record-edit"'));edited=api.build(cfg)
            self.assertTrue(transforms.verify_evidence(edited))
            definition.write_text('<binding><include path="unapproved.xml"/></binding>')
            with self.assertRaises(ValueError):api.build(cfg,exact=True)
            self.assertFalse(api.receipt_current(root/'build/jvm-classic',edited))
