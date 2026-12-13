from pathlib import Path
import json,os,sys,tempfile,unittest
from .test_archive import load
from .test_project import pin,tiny_class


class TransformTests(unittest.TestCase):
    def setUp(self):
        self.api=load('jvm_transforms');self.assertIsNotNone(self.api,'Historical adapters missing')
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()
        self.before=self.root/'before';(self.before/'p').mkdir(parents=True);(self.before/'p/Main.class').write_bytes(tiny_class())
        self.tool=self.root/'tool.jar';self.tool.write_bytes(b'owned synthetic tool')
        self.host=self.root/'host';self.host.write_text('#!'+sys.executable+'\n'+'''from pathlib import Path
import sys,zipfile
args=sys.argv
if '-jar' in args:
    with zipfile.ZipFile(args[-2]) as source,zipfile.ZipFile(args[-1],'w') as output:
        for n in source.namelist():output.writestr(n.replace('p/','q/'),source.read(n).replace(b'p/',b'q/'))
else:
    classes=Path(args[args.index('-cp')+1].split(':')[0]);path=classes/'p/Main.class'
    path.write_bytes(path.read_bytes().replace(bytes.fromhex('00210002'),bytes.fromhex('00310002')))
    (classes/'p/Generated.class').write_bytes(GENERATED)
'''.replace('GENERATED',repr(tiny_class('p/Generated'))));self.host.chmod(0o755)
        self.base=dict(java=pin(self.host),runtime=[],classpath=[])
        self.reloc=dict(self.base,kind='relocate',tool=pin(self.tool),prefixes=[{'from':'p/','to':'q/'}])
        self.definition=self.root/'binding.xml';self.definition.write_text('<binding name="owned"><mapping class="p.Main" name="owned"/></binding>')
        self.binding=dict(self.base,kind='jibx',tools=[pin(self.tool)],definition='binding.xml',modified=['p/Main.class'],generated=['p/Generated.class'])

    def apply(self,steps):
        runner=load('jvm_project')._run
        return self.api.apply(self.root,steps,self.before,self.root/'evidence',dict(os.environ),5,runner)

    def test_ordered_binding_then_relocation_preserves_original_and_records_ownership(self):
        original=(self.before/'p/Main.class').read_bytes();classes,records=self.apply([self.binding,self.reloc])
        self.assertEqual(set(classes),{'q/Main.class','q/Generated.class'})
        self.assertEqual((self.before/'p/Main.class').read_bytes(),original)
        self.assertEqual(records[0]['modified'],['p/Main.class']);self.assertEqual(records[0]['generated'],['p/Generated.class'])
        self.assertEqual(records[1]['mapping']['p/Main.class'],'q/Main.class')
        self.assertEqual((self.root/'evidence/compiler/p/Main.class').read_bytes(),original)
        self.assertTrue((self.root/'evidence/01-jibx/classes/p/Generated.class').is_file())

    def test_unsafe_ambiguous_prefixes_and_incomplete_mapping_rejected(self):
        for prefixes in [[{'from':'../p/','to':'q/'}],[{'from':'p/','to':'q/'},{'from':'p/sub/','to':'r/'}],[{'from':'other/','to':'q/'}]]:
            self.reloc['prefixes']=prefixes
            with self.subTest(prefixes=prefixes),self.assertRaises(ValueError):self.apply([self.reloc])
            import shutil
            shutil.rmtree(self.root/'evidence',ignore_errors=True)

    def test_binding_generated_or_modified_inventory_must_match_actual_changes(self):
        for changes in [dict(modified=[]),dict(generated=[]),dict(generated=['p/Main.class']),dict(modified=['missing.class'])]:
            step=dict(self.binding,**changes)
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.apply([step])
            import shutil
            shutil.rmtree(self.root/'evidence',ignore_errors=True)

    def test_xml_include_doctype_encoding_and_unsafe_paths_rejected(self):
        for raw in [b'<!DOCTYPE binding><binding/>',b'<binding><include path="other.xml"/></binding>',b'<binding/>'.decode().encode('utf-16')]:
            self.definition.write_bytes(raw)
            with self.assertRaises(ValueError):self.api.declarations(self.root,[self.binding])
        self.binding['definition']='../outside.xml'
        with self.assertRaises(ValueError):self.api.declarations(self.root,[self.binding])

    def test_pin_change_and_unexpected_tool_output_are_failures(self):
        self.tool.write_bytes(b'changed')
        with self.assertRaises(ValueError):self.apply([self.reloc])
        self.tool.write_bytes(b'owned synthetic tool');self.host.write_text('#!'+sys.executable+'\npass\n');self.reloc['java']=pin(self.host)
        with self.assertRaises((ValueError,OSError)):self.apply([self.reloc])

    def test_measured_jibx_empty_sourcefile_is_allowed_only_for_historical_output(self):
        metadata=load('jvm_class');raw=tiny_class('p/Generated',source='')
        with self.assertRaises(ValueError):metadata.class_info(raw)
        self.assertEqual(metadata.class_info(raw,allow_empty_source=True)['source_file'],'')

    def test_current_tool_or_original_compiler_mutation_is_rejected(self):
        for target in [self.tool,self.before/'p/Main.class',self.definition]:
            with self.subTest(target=target):
                saved=target.read_bytes();host=self.host.read_text()
                self.host.write_text(host+'\nPath('+repr(str(target))+').write_bytes(b"changed")\n');self.reloc['java']=pin(self.host);self.binding['java']=pin(self.host)
                with self.assertRaises(ValueError):self.apply([self.binding])
                target.write_bytes(saved);self.host.write_text(host)
                import shutil
                shutil.rmtree(self.root/'evidence',ignore_errors=True)

    def test_stage_symlinks_and_extra_class_output_are_rejected(self):
        (self.before/'p/linked.class').symlink_to(self.before/'p/Main.class')
        with self.assertRaises(ValueError):self.apply([self.binding])
        (self.before/'p/linked.class').unlink()
        host=self.host.read_text();self.host.write_text(host+'\n(classes/"extra.class").write_bytes(b"unclaimed")\n');self.binding['java']=pin(self.host)
        with self.assertRaises(ValueError):self.apply([self.binding])

    def test_step_receipt_freezes_declared_tool_identity(self):
        _,records=self.apply([self.binding]);expected=self.binding['tools'][0]['sha256']
        self.binding['tools'][0]['sha256']='0'*64
        self.assertEqual(records[0]['configuration']['tools'][0]['sha256'],expected)
