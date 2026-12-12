"""Optional local qualification. Configuration contains toolchain pins only."""
from pathlib import Path
import io,json,os,subprocess,tempfile,types,unittest,zipfile
from .test_archive import load,jar,TOOLS
from .test_project import pin


@unittest.skipUnless(os.environ.get('EXHUME_JVM_CONFIG'),'requires project-supplied historical compiler pins')
class NativeTests(unittest.TestCase):
    def test_real_compiler_repeat_edit_failure_and_raw_line_recovery(self):
        settings=json.loads(Path(os.environ['EXHUME_JVM_CONFIG']).read_text())
        for tc in settings['toolchains']:
            with self.subTest(kind=tc['kind']),tempfile.TemporaryDirectory() as td:
                root=Path(td).resolve();source=root/'src/p';source.mkdir(parents=True)
                original='''package p;
public class Main {
    public Main() {}
    /** @deprecated owned fixture */
    public String value() { return "OWNED_ONE"; }
    public static class Inner { public int value() { return 5; } }
}
'''
                entry=source/'Main.java';entry.write_text(original)
                launcher=TOOLS/('LegacyJavac.java' if tc['kind']=='javac' else 'LegacyEcj.java')
                def compile_to(text,folder):
                    entry.write_text(text);folder.mkdir()
                    command=[tc['java']['path'],str(launcher),tc['compiler']['path'],'-source',tc['source'],'-target',tc['target'],'-g','-encoding','UTF-8',*(['-proc:none'] if tc['proc_none'] else []),'-bootclasspath',tc['platform']['path'],'-d',str(folder),str(entry)]
                    result=subprocess.run(command,capture_output=True,text=True,timeout=120)
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                    return {p.relative_to(folder).as_posix():p.read_bytes() for p in folder.rglob('*.class')}
                baseline=compile_to(original,root/'baseline');self.assertEqual(set(baseline),{'p/Main.class','p/Main$Inner.class'})
                reference=jar([*sorted(baseline.items()),('data.txt',b'owned resource')]);(root/'reference.jar').write_bytes(reference)
                layout=load('jvm_archive').extract(reference,root/'resources');(root/'layout.json').write_text(json.dumps(layout))
                spec=dict(schema=1,sources=['src'],resources='resources',layout='layout.json',timeout=120,toolchain=tc)
                (root/'java.json').write_text(json.dumps(spec));(root/'exhume.toml').write_text('owned fixture config')
                cfg=types.SimpleNamespace(root=str(root),build=str(root/'build'),file=str(root/'exhume.toml'),profile_dir=str(TOOLS.parent),image=str(root/'reference.jar'),raw={'jvm':{'manifest':'java.json'},'binary':{'sha256':pin(root/'reference.jar')['sha256']}})
                api=load('jvm_project');first=api.build(cfg,exact=True,accept=True);second=api.build(cfg,exact=True)
                self.assertEqual(first['sha256'],second['sha256']);self.assertEqual(Path(second['output']).read_bytes(),reference)
                entry.write_text(original.replace('OWNED_ONE','OWNED_SECOND_LONGER'));edited=api.build(cfg)
                with zipfile.ZipFile(edited['output']) as archive:self.assertIn(b'OWNED_SECOND_LONGER',archive.read('p/Main.class'))
                with self.assertRaises(ValueError):api.build(cfg,exact=True)
                entry.write_text('invalid Java source')
                with self.assertRaises(RuntimeError):api.build(cfg)
                self.assertFalse((root/'build/jvm-classic/accepted.json').exists())
                # Combine all class reports from this SourceFile, including nested classes.
                line=load('jvm_lines');probe=compile_to(line.probe_source(original),root/'probe')
                javap=Path(tc['java']['path']).with_name('javap')
                def reports(folder):
                    return line.reports([subprocess.check_output([str(javap),'-v','-p','-c','-l',str(folder/name)],text=True,timeout=120) for name in sorted(baseline)])
                candidate,_=line.project(original,reports(root/'baseline'),reports(root/'probe'))
                recovered=compile_to(candidate,root/'recovered');self.assertEqual(recovered,baseline)
