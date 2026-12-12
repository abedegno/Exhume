from pathlib import Path
import importlib.util,io,sys,tempfile,unittest,zipfile
TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))

def load(name):
    path=TOOLS/(name+'.py')
    if not path.exists():return None
    spec=importlib.util.spec_from_file_location(name,path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


def jar(entries=None,method=zipfile.ZIP_DEFLATED):
    stream=io.BytesIO()
    with zipfile.ZipFile(stream,'w',compression=method) as output:
        for name,data in entries or [('p/Main.class',b'original-class'),('p/Main$Inner.class',b'inner'),('data.txt',b'owned resource')]:
            info=zipfile.ZipInfo(name,(2006,1,2,3,4,6));info.compress_type=method;output.writestr(info,data)
    return stream.getvalue()


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.api=load('jvm_archive');self.assertIsNotNone(self.api,'JAR profile is missing')
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.resources=Path(self.temp.name)/'resources'

    def test_exact_roundtrip_and_changed_class_from_fresh_payload(self):
        for method in [zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED]:
            with self.subTest(method=method):
                resource=self.resources/str(method);data=jar(method=method);layout=self.api.extract(data,resource)
                self.assertNotIn(b'original-class',repr(layout).encode());self.assertNotIn(b'original-class',b''.join(p.read_bytes() for p in resource.rglob('*') if p.is_file()))
                classes={'p/Main.class':b'original-class','p/Main$Inner.class':b'inner'}
                self.assertEqual(self.api.compose(layout,resource,classes),data)
                classes['p/Main.class']=b'edited-'+b'x'*100
                with zipfile.ZipFile(io.BytesIO(self.api.compose(layout,resource,classes))) as archive:self.assertEqual(archive.read('p/Main.class'),classes['p/Main.class'])

    def test_inventory_and_resource_changes_are_explicit(self):
        layout=self.api.extract(jar(),self.resources);classes={'p/Main.class':b'x','p/Main$Inner.class':b'y'}
        for candidate in [{'p/Main.class':b'x'},dict(classes,extra=b'z')]:
            with self.assertRaises(ValueError):self.api.compose(layout,self.resources,candidate)
        (self.resources/'extra').write_bytes(b'x')
        with self.assertRaises(ValueError):self.api.compose(layout,self.resources,classes)
        (self.resources/'extra').unlink();(self.resources/'data.txt').unlink();(self.resources/'data.txt').symlink_to(__file__)
        with self.assertRaises(ValueError):self.api.compose(layout,self.resources,classes)

    def test_unsafe_or_unsupported_archives_rejected_before_extraction(self):
        for name in ['../x','/x','p//x','p\\x','nested.jar','META-INF/A.RSA','META-INF/A.SF']:
            with self.subTest(name=name),self.assertRaises(ValueError):self.api.extract(jar([(name,b'x')]),self.resources)
            self.assertFalse(self.resources.exists())
        with self.assertWarns(UserWarning):duplicate=jar([('x',b'a'),('x',b'b')])
        with self.assertRaises(ValueError):self.api.extract(duplicate,self.resources)
        with self.assertRaises(ValueError):self.api.extract(jar()+b'trailing',self.resources)

    def test_raw_classes_distinguish_missing_extra_and_metadata_differences(self):
        expected={'A.class':b'abc','A$B.class':b'def'}
        report=self.api.compare_classes(expected,{'A.class':b'abd','extra.class':b'x'})
        self.assertFalse(report['equal']);self.assertEqual(report['missing'],['A$B.class']);self.assertEqual(report['unexpected'],['extra.class']);self.assertEqual(report['files']['A.class']['first_difference'],2)
