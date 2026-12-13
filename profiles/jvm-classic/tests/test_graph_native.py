"""Owned two-module classpath and nested WAR/EAR qualification."""
from pathlib import Path
import io,json,os,subprocess,tempfile,types,unittest,zipfile
from .test_archive import load,jar,TOOLS
from .test_project import pin


@unittest.skipUnless(os.environ.get('EXHUME_JVM_CONFIG'),'requires supplied historical compiler pins')
class GraphNativeTests(unittest.TestCase):
    def test_two_source_modules_war_ear_exact_repeats_and_inlined_dependency_edit(self):
        tc=json.loads(Path(os.environ['EXHUME_JVM_CONFIG']).read_text())['toolchains'][0]
        with tempfile.TemporaryDirectory() as td:
            root=Path(td).resolve();archive=load('jvm_archive')
            sources={'lib':('dep/Values.java','package dep; public class Values { public static final String TEXT = "OWNED_ORIGINAL"; }\n'),
                     'app':('web/App.java','package web; public class App { public String value() { return dep.Values.TEXT; } }\n')}
            baseline={}
            for name,(relative,text) in sources.items():
                entry=root/name/'src'/relative;entry.parent.mkdir(parents=True);entry.write_text(text);out=root/name/'baseline';out.mkdir()
                command=[tc['java']['path'],str(TOOLS/'LegacyJavac.java'),tc['compiler']['path'],'-source',tc['source'],'-target',tc['target'],'-g','-encoding','UTF-8','-proc:none','-bootclasspath',tc['platform']['path'],*(['-classpath',str(root/'lib/baseline.jar')] if name=='app' else []),'-d',str(out),str(entry)]
                completed=subprocess.run(command,capture_output=True,text=True,timeout=120);self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
                classes={p.relative_to(out).as_posix():p.read_bytes() for p in out.rglob('*.class')};baseline[name]=jar(sorted(classes.items()));(root/name/'baseline.jar').write_bytes(baseline[name])
                layout=archive.extract(baseline[name],root/name/'resources');(root/name/'layout.json').write_text(json.dumps(layout))
                spec=dict(schema=1,sources=[name+'/src'],resources=name+'/resources',layout=name+'/layout.json',timeout=120,toolchain=tc);(root/(name+'.json')).write_text(json.dumps(spec))
            webclass=zipfile.ZipFile(io.BytesIO(baseline['app'])).read('web/App.class')
            war=jar([('WEB-INF/classes/web/App.class',webclass),('WEB-INF/lib/lib.jar',baseline['lib']),('WEB-INF/web.xml',b'<web-app/>')]);ear=jar([('site.war',war),('META-INF/application.xml',b'<application/>')])
            for name,data,resource,payload in [('war',war,'WEB-INF/web.xml',b'<web-app/>'),('ear',ear,'META-INF/application.xml',b'<application/>')]:
                layout,_=archive.read(data,nested=True);(root/(name+'-layout.json')).write_text(json.dumps(layout));p=root/(name+'-resources')/resource;p.parent.mkdir(parents=True);p.write_bytes(payload)
            graph=dict(format='exhume-jvm-graph-v1',target='ear',nodes={
                'lib':dict(kind='module',manifest='lib.json',dependencies=[]),
                'app':dict(kind='module',manifest='app.json',dependencies=['lib']),
                'war':dict(kind='archive',type='war',layout='war-layout.json',resources='war-resources',members={'WEB-INF/classes/web/App.class':{'node':'app','entry':'web/App.class'},'WEB-INF/lib/lib.jar':{'node':'lib'}}),
                'ear':dict(kind='archive',type='ear',layout='ear-layout.json',resources='ear-resources',members={'site.war':{'node':'war'}})})
            (root/'graph.json').write_text(json.dumps(graph));(root/'target.ear').write_bytes(ear);(root/'exhume.toml').write_text('owned deployment fixture')
            cfg=types.SimpleNamespace(root=str(root),build=str(root/'build'),file=str(root/'exhume.toml'),profile_dir=str(TOOLS.parent),image=str(root/'target.ear'),raw={'jvm':{'graph':'graph.json'},'binary':{'sha256':pin(root/'target.ear')['sha256']}})
            api=load('jvm_graph');first=api.build(cfg,exact=True,accept=True);second=api.build(cfg,exact=True)
            self.assertEqual(first['sha256'],second['sha256']);self.assertTrue(second['levels']['war']['classes']['equal']);self.assertFalse(second['levels']['app']['whole_file_identity']);self.assertTrue(second['levels']['app']['selected_entries']['web/App.class']['equal'])
            dependency=root/'lib/src/dep/Values.java';dependency.write_text(dependency.read_text().replace('OWNED_ORIGINAL','OWNED_EDIT_REACHED_WEB'))
            changed=api.build(cfg)
            with zipfile.ZipFile(changed['output']) as z,zipfile.ZipFile(io.BytesIO(z.read('site.war'))) as w:
                self.assertIn(b'OWNED_EDIT_REACHED_WEB',w.read('WEB-INF/classes/web/App.class'))
                with zipfile.ZipFile(io.BytesIO(w.read('WEB-INF/lib/lib.jar'))) as lib:self.assertIn(b'OWNED_EDIT_REACHED_WEB',lib.read('dep/Values.class'))
            with self.assertRaises(ValueError):api.build(cfg,exact=True)
            self.assertFalse((root/'build/jvm-graph/accepted.json').exists())
