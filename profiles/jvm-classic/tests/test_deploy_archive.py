from pathlib import Path
import io,json,tempfile,unittest,zipfile
from .test_archive import load,jar


class DeploymentArchiveTests(unittest.TestCase):
    def setUp(self):
        self.api=load('jvm_deploy_archive');self.assertIsNotNone(self.api,'Nested deployment codec missing')
        self.archive=load('jvm_archive');self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()

    def test_war_and_ear_roundtrip_with_fresh_nested_members(self):
        child=jar();war=jar([('WEB-INF/lib/owned.jar',child),('WEB-INF/web.xml',b'owned')]);ear=jar([('web.war',war),('META-INF/application.xml',b'owned descriptor')])
        with self.assertRaises(ValueError):self.archive.read(war)
        layout,_=self.archive.read(ear,nested=True);resources=self.root/'resources';resources.mkdir();(resources/'META-INF').mkdir();(resources/'META-INF/application.xml').write_bytes(b'owned descriptor')
        self.assertEqual(self.api.compose_node(layout,resources,{'web.war':war}),ear)
        edited=jar([('changed',b'new')]);result=self.api.compose_node(layout,resources,{'web.war':edited})
        with zipfile.ZipFile(io.BytesIO(result)) as z:self.assertEqual(z.read('web.war'),edited)

    def test_compiled_members_cannot_be_resource_fallbacks(self):
        raw=jar([('WEB-INF/classes/p/A.class',b'compiled'),('WEB-INF/lib/a.jar',jar())]);layout,_=self.archive.read(raw,nested=True)
        resources=self.root/'resources';(resources/'WEB-INF/classes/p').mkdir(parents=True);(resources/'WEB-INF/classes/p/A.class').write_bytes(b'compiled')
        with self.assertRaises(ValueError):self.api.compose_node(layout,resources,{})
        with self.assertRaises(ValueError):self.api.compose_node(layout,resources,{'WEB-INF/lib/a.jar':jar()})

    def test_recursive_extraction_writes_no_original_compiled_payloads(self):
        target=jar([('web.war',jar([('WEB-INF/lib/a.jar',jar()),('index.html',b'owned html')]))])
        destination=self.root/'new-project';graph=self.api.extract_tree(target,destination,'ear')
        self.assertEqual(graph['format'],'exhume-jvm-graph-v1');self.assertEqual(len(graph['nodes']),3)
        self.assertFalse(any(p.suffix in {'.class','.jar','.war','.ear'} for p in destination.rglob('*')))
        self.assertIn('ASSIGN_SOURCE_NODE',json.dumps(graph));self.assertEqual((destination/'nodes/n1/resources/index.html').read_bytes(),b'owned html')

    def test_unsafe_names_unknown_archives_and_depth_limit_fail_before_publication(self):
        for name in ['../a.jar','a.zip']:
            with self.assertRaises(ValueError):self.api.extract_tree(jar([(name,b'x')]),self.root/'bad','war')
            self.assertFalse((self.root/'bad').exists())
        data=jar()
        for _ in range(10):data=jar([('inner.jar',data)])
        with self.assertRaises(ValueError):self.api.extract_tree(data,self.root/'deep','ear')
        self.assertFalse((self.root/'deep').exists())
