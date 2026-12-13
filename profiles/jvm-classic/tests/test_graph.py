from pathlib import Path
import copy,io,json,subprocess,sys,unittest,zipfile
from .test_archive import load,jar,TOOLS
from . import test_project as fixture_api
from .test_project import pin


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.api=load('jvm_graph');self.assertIsNotNone(self.api,'Deployment graph runner missing')
        self.fixture=fixture_api.ProjectTests();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
        self.root=self.fixture.root;self.cfg=self.fixture.cfg
        (self.root/'appsrc/p').mkdir(parents=True);(self.root/'appsrc/p/Main.java').write_text('original')
        app=copy.deepcopy(self.fixture.spec);app['sources']=['appsrc'];(self.root/'app.json').write_text(json.dumps(app))
        raw=self.fixture.reference.read_bytes();war=jar([('WEB-INF/lib/lib.jar',raw),('WEB-INF/lib/app.jar',raw),('WEB-INF/web.xml',b'owned web')])
        ear=jar([('web.war',war),('META-INF/application.xml',b'owned ear')])
        archive=load('jvm_archive')
        for name,data,resource,content in [('war',war,'WEB-INF/web.xml',b'owned web'),('ear',ear,'META-INF/application.xml',b'owned ear')]:
            layout,_=archive.read(data,nested=True);(self.root/(name+'.json')).write_text(json.dumps(layout))
            resources=self.root/(name+'-resources');path=resources/resource;path.parent.mkdir(parents=True);path.write_bytes(content)
        (self.root/'target.ear').write_bytes(ear)
        self.graph=dict(format='exhume-jvm-graph-v1',target='ear',nodes={
            'lib':dict(kind='module',manifest='java.json',dependencies=[]),
            'app':dict(kind='module',manifest='app.json',dependencies=['lib']),
            'war':dict(kind='archive',type='war',layout='war.json',resources='war-resources',members={'WEB-INF/lib/lib.jar':{'node':'lib'},'WEB-INF/lib/app.jar':{'node':'app'}}),
            'ear':dict(kind='archive',type='ear',layout='ear.json',resources='ear-resources',members={'web.war':{'node':'war'}})})
        self.path=self.root/'graph.json';self.save();self.cfg.image=str(self.root/'target.ear');self.cfg.raw['binary']['sha256']=pin(self.cfg.image)['sha256'];self.cfg.raw['jvm']={'graph':'graph.json'}
        self.fixture.config.write_text('[project]\nname="owned graph"\n[toolchain]\nprofile="jvm-classic"\n[binary]\nimage="target.ear"\nsha256="'+self.cfg.raw['binary']['sha256']+'"\n[jvm]\ngraph="graph.json"\n')

    def save(self):self.path.write_text(json.dumps(self.graph))
    def build(self,exact=True,accept=False):return self.api.build(self.cfg,exact=exact,accept=accept)

    def test_repeat_exact_builds_use_fresh_dependency_and_keep_level_checks(self):
        first=self.build(accept=True);second=self.build()
        self.assertEqual(first['sha256'],second['sha256']);self.assertEqual(second['order'],['lib','app','war','ear'])
        self.assertNotEqual(first['nodes']['lib']['path'],second['nodes']['lib']['path'])
        self.assertEqual(second['nodes']['app']['dependencies']['lib']['sha256'],second['nodes']['lib']['sha256'])
        self.assertTrue(second['levels']['ear']['whole_file_identity']);self.assertTrue(second['levels']['war']['whole_file_identity']);self.assertTrue(second['levels']['lib']['whole_file_identity'])
        self.assertFalse(second['complete_source_coverage']);self.assertFalse(second['runtime_tested'])

    def test_dependency_edit_reaches_fresh_final_ear_and_exact_fails(self):
        before=self.build();(self.root/'src/p/Main.java').write_text('changed');edited=self.build(False)
        self.assertNotEqual(before['sha256'],edited['sha256'])
        with zipfile.ZipFile(edited['output']) as z,zipfile.ZipFile(io.BytesIO(z.read('web.war'))) as war,zipfile.ZipFile(io.BytesIO(war.read('WEB-INF/lib/lib.jar'))) as lib:self.assertNotEqual(lib.read('p/Main.class'),zipfile.ZipFile(self.fixture.reference).read('p/Main.class'))
        with self.assertRaises(ValueError):self.build()

    def test_cycles_missing_or_unused_nodes_fail_before_compilation(self):
        for case in ['cycle','missing','unused']:
            graph=copy.deepcopy(self.graph)
            if case=='cycle':graph['nodes']['lib']['dependencies']=['app']
            elif case=='missing':graph['nodes']['app']['dependencies']=['absent']
            else:graph['nodes']['unused']=dict(kind='module',manifest='app.json',dependencies=[])
            self.path.write_text(json.dumps(graph))
            with self.subTest(case=case),self.assertRaises(ValueError):self.build()
            self.assertFalse((self.root/'build/jvm-graph/attempts').exists())

    def test_late_node_failure_invalidates_prior_acceptance(self):
        self.build(accept=True);(self.root/'appsrc/p/Main.java').write_text('bad')
        with self.assertRaises(RuntimeError):self.build()
        folder=self.root/'build/jvm-graph';self.assertFalse((folder/'accepted.json').exists());self.assertEqual(json.loads((folder/'attempt.json').read_text())['status'],'FAILED')

    def test_module_pin_at_graph_journal_preserves_input_and_invalidates_receipt(self):
        report=self.build(accept=True);folder=self.root/'build/jvm-graph';journal=folder/'attempt.json';saved=journal.read_bytes()
        spec=copy.deepcopy(self.fixture.spec);spec['toolchain']['classpath']=[pin(journal)];self.fixture.manifest.write_text(json.dumps(spec))
        with self.assertRaises(ValueError):self.build()
        self.assertEqual(journal.read_bytes(),saved);self.assertFalse(load('jvm_project').receipt_current(folder,report))

    def test_compile_only_supplied_artifact_cannot_be_packaged(self):
        self.graph['nodes']['vendor']=dict(kind='supplied',type='jar',role='compile-only',artifact=pin(self.fixture.reference));self.graph['nodes']['app']['dependencies'].append('vendor')
        self.graph['nodes']['war']['members']['WEB-INF/lib/lib.jar']={'node':'vendor'};self.save()
        with self.assertRaises(ValueError):self.build()

    def test_shared_cli_graph_dispatch(self):
        root=TOOLS.parents[2]
        for command,args in [('build.py',['--all']),('gate.py',['exact']),('merge.py',['--all'])]:
            result=subprocess.run([sys.executable,str(root/'tools'/command),'--config',str(self.fixture.config),*args],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_transitive_dependencies_are_passed_as_fresh_classpath_artifacts(self):
        self.graph['nodes']['bridge']=dict(kind='module',manifest='app.json',dependencies=['lib']);self.graph['nodes']['app']['dependencies']=['bridge'];self.save()
        report=self.build(False)
        self.assertEqual(set(report['nodes']['app']['dependencies']),{'lib','bridge'})
        self.assertTrue(all(str(report['attempt']) in p['path'] for p in report['nodes']['app']['dependencies'].values()))

    def test_supplied_vendor_and_selected_resources_keep_distinct_ownership(self):
        self.graph['nodes']['vendor']=dict(kind='supplied',type='jar',role='vendor',artifact=pin(self.fixture.reference));self.graph['nodes']['app']['dependencies'].append('vendor')
        self.graph['nodes']['war']['members']['WEB-INF/lib/lib.jar']={'node':'vendor'}
        self.graph['nodes']['war']['members']['WEB-INF/web.xml']={'node':'app','entry':'data.txt'};(self.root/'war-resources/WEB-INF/web.xml').unlink();self.save()
        report=self.build(False)
        self.assertEqual(report['nodes']['vendor']['ownership'],'supplied-vendor')
        self.assertEqual(report['nodes']['war']['members']['WEB-INF/web.xml']['ownership'],'declared-resource')

    def test_missing_early_manifest_does_not_hide_later_journal_input(self):
        report=self.build(accept=True);folder=self.root/'build/jvm-graph';journal=folder/'attempt.json';before=journal.read_bytes()
        app=json.loads((self.root/'app.json').read_text());app['toolchain']['classpath']=[pin(journal)];(self.root/'app.json').write_text(json.dumps(app))
        self.graph['nodes']['lib']['manifest']='missing.json';self.save()
        with self.assertRaises((ValueError,OSError)):self.build()
        self.assertEqual(journal.read_bytes(),before);self.assertFalse(load('jvm_project').receipt_current(folder,report))

    def test_identical_nested_payloads_with_different_outer_encoding_fail_exact(self):
        with zipfile.ZipFile(self.cfg.image) as original:members=[(n,original.read(n)) for n in original.namelist()]
        altered=jar(members,method=zipfile.ZIP_STORED);Path(self.cfg.image).write_bytes(altered);self.cfg.raw['binary']['sha256']=pin(self.cfg.image)['sha256']
        with self.assertRaises(ValueError):self.build()

    def test_recursive_extractor_cli_outputs_an_unassigned_ownership_template(self):
        target=self.root/'ownership-template';result=subprocess.run([sys.executable,str(TOOLS/'jvm.py'),'extract-deployment',str(self.cfg.image),'--output',str(target),'--type','ear'],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        graph=json.loads((target/'graph.json').read_text())
        with self.assertRaises(ValueError):self.api._shape(graph)

    def test_malformed_transform_pin_lists_preserve_journal_inputs(self):
        original=json.loads((self.root/'app.json').read_text());(self.root/'binding.xml').write_text('<binding/>')
        for field in ['runtime','classpath','tools']:
            with self.subTest(field=field):
                (self.root/'app.json').write_text(json.dumps(original));report=self.build(accept=True)
                folder=self.root/'build/jvm-graph';journal=folder/'attempt.json';before=journal.read_bytes()
                if field=='tools':step=dict(kind='jibx',java=pin(self.fixture.host),runtime=[],classpath=[],tools=[pin(self.fixture.compiler)],definition='binding.xml',modified=['p/Main.class'],generated=[])
                else:step=dict(kind='relocate',java=pin(self.fixture.host),runtime=[],classpath=[],tool=pin(self.fixture.compiler),prefixes=[{'from':'p/','to':'q/'}])
                step[field]=pin(journal);spec=copy.deepcopy(original);spec['schema']=2;spec['transforms']=[step];(self.root/'app.json').write_text(json.dumps(spec))
                with self.assertRaises(ValueError):self.build()
                self.assertEqual(journal.read_bytes(),before)
                self.assertFalse(load('jvm_project').receipt_current(folder,report))
