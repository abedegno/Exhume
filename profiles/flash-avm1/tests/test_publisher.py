from pathlib import Path
import json,os,sys,tempfile,unittest
HERE=Path(__file__).resolve().parents[1];sys.path.insert(0,str(HERE/'tools'))
from .test_assets import load


class StateTests(unittest.TestCase):
    def setUp(self):
        self.api=load('publisher');self.assertIsNotNone(self.api,'Dedicated native publisher is missing')
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name);self.sdk=self.root/'sdk';self.sdk.mkdir();self.backup=self.root/'backup';self.values=['previous'];self.calls=[]
    def read(self):return self.values[0]
    def write(self,value):self.calls.append(value);self.values[0]=value

    def test_failed_compile_restores_original_registry_and_cache(self):
        cache=self.sdk/'aso';cache.mkdir();(cache/'old.aso').write_bytes(b'old')
        with self.assertRaisesRegex(RuntimeError,'compile failed'):
            with self.api.compiler_context(self.sdk,self.backup,'current',self.read,self.write):
                self.assertFalse(cache.exists());cache.mkdir();(cache/'new.aso').write_bytes(b'new');raise RuntimeError('compile failed')
        self.assertEqual(self.values,['previous']);self.assertEqual(self.calls,['current','previous']);self.assertEqual((cache/'old.aso').read_bytes(),b'old');self.assertFalse((cache/'new.aso').exists());self.assertFalse(self.backup.exists())

    def test_cache_restoration_is_attempted_even_if_registry_restore_fails(self):
        cache=self.sdk/'aso';cache.mkdir();(cache/'old').write_text('old')
        def fail(value):
            if value=='previous':raise OSError('registry unavailable')
            self.write(value)
        with self.assertRaisesRegex(RuntimeError,'registry unavailable'):
            with self.api.compiler_context(self.sdk,self.backup,'current',self.read,fail):pass
        self.assertEqual((cache/'old').read_text(),'old')

    def test_absent_prior_cache_stays_absent_and_aliased_cache_is_rejected(self):
        with self.api.compiler_context(self.sdk,self.backup,'current',self.read,self.write):
            (self.sdk/'aso').mkdir();(self.sdk/'aso/new').write_text('new')
        self.assertFalse((self.sdk/'aso').exists());(self.sdk/'aso').symlink_to(self.root)
        with self.assertRaises(ValueError):
            with self.api.compiler_context(self.sdk,self.backup,'current',self.read,self.write):pass

    def test_native_timeout_stops_and_waits_for_prefix_before_restoration(self):
        from unittest.mock import patch
        import subprocess
        cache=self.sdk/'aso';cache.mkdir();(cache/'old').write_text('old');events=[]
        def server(command,**kwargs):
            self.assertFalse(cache.exists(),'cache restored before native shutdown')
            events.append(command[-1]);return subprocess.CompletedProcess(command,0)
        with patch.object(self.api.subprocess,'run',side_effect=server):
            with self.assertRaises(subprocess.TimeoutExpired):
                with self.api.compiler_context(self.sdk,self.backup,'current',self.read,self.write):
                    self.api._native_call([sys.executable,'-c','import time;time.sleep(60)'],os.environ.copy(),0.2,Path('/owned/wineserver'))
        self.assertEqual(events,['-k','-w']);self.assertEqual(self.values,['previous'])
        self.assertEqual((cache/'old').read_text(),'old')

    def test_windows_paths_derive_from_configured_profile_not_a_username(self):
        drive=self.root/'prefix/drive_c';sdk=drive/'users/someone/Flash/Classes';sdk.mkdir(parents=True)
        self.assertEqual(self.api.windows_path(self.root/'prefix',sdk),'C:\\users\\someone\\Flash\\Classes')
        with self.assertRaises(ValueError):self.api.windows_path(self.root/'prefix',self.root/'outside')


@unittest.skipUnless(os.environ.get('EXHUME_FLASH8_CONFIG'),'requires user-supplied Flash8/Wine config')
class NativeTests(unittest.TestCase):
    def test_native_deadline_restores_registry_cache_and_releases_prefix_lock(self):
        import fcntl,hashlib,subprocess
        from unittest.mock import patch
        api=load('publisher');settings=json.loads(Path(os.environ['EXHUME_FLASH8_CONFIG']).read_bytes())
        prefix=Path(settings['prefix']);wine=Path(settings['wine'])
        sdk=Path(settings['sdk']) if settings.get('sdk') else next((prefix/'drive_c/users').glob('*/AppData/Local/Macromedia/Flash 8/en/Configuration/Classes'))
        environment=dict(os.environ,WINEPREFIX=str(prefix),WINEDEBUG='-all')
        def registry():return subprocess.run([str(wine),'reg','query',api.REGISTRY,'/v','Package Paths'],env=environment,check=True,capture_output=True,timeout=120).stdout
        def cache():
            directory=sdk/'aso'
            return (directory.exists(),{str(p.relative_to(directory)):hashlib.sha256(p.read_bytes()).hexdigest() for p in directory.rglob('*') if p.is_file()})
        before_registry=registry();before_cache=cache();entered=[];native_call=api._native_call
        def measured(command,*args):
            if command[1].lower().endswith('flash.exe'):entered.append(True)
            return native_call(command,*args)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);source=root/'src';source.mkdir();(source/'main.as').write_text('stop();')
            with patch.object(api,'_native_call',side_effect=measured):
                with self.assertRaises(RuntimeError):api.publish(source,'main.as',root/'timeout.swf',timeout=5,**settings)
            self.assertTrue(entered,'deadline did not reach the compiler')
            self.assertFalse((root/'timeout.swf').exists())
        self.assertEqual(registry(),before_registry);self.assertEqual(cache(),before_cache)
        self.assertEqual(list((prefix/'drive_c').glob('exhume-flash8-*')),[])
        with (prefix/'.source-build.lock').open('a+b') as guard:fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)

    def test_owned_source_edit_reaches_distinct_native_actions_and_invalid_compile_restores_state(self):
        api=load('publisher');self.assertIsNotNone(api);settings=json.loads(Path(os.environ['EXHUME_FLASH8_CONFIG']).read_bytes())
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);source=root/'src';source.mkdir();entry=source/'main.as'
            entry.write_text('_global.exhume_owned_fixture = "EXHUME_FIRST"; stop();\n')
            one=root/'one.swf';api.publish(source,'main.as',one,**settings)
            entry.write_text('_global.exhume_owned_fixture = "EXHUME_SECOND_LONGER"; stop();\n')
            two=root/'two.swf';api.publish(source,'main.as',two,**settings)
            swf=load('swf8');a=swf.read_swf(one.read_bytes())['uncompressed'];b=swf.read_swf(two.read_bytes())['uncompressed']
            self.assertIn(b'EXHUME_FIRST',a);self.assertIn(b'EXHUME_SECOND_LONGER',b);self.assertNotEqual(a,b)
            linker=load('assets');layout=linker.extract(one.read_bytes(),root/'assets')
            linked,proof=linker.compose(layout,root/'assets',two.read_bytes())
            self.assertIn(b'EXHUME_SECOND_LONGER',swf.read_swf(linked)['uncompressed'])
            self.assertTrue(proof['all_code_from_publisher_output'])
            entry.write_text('function { invalid syntax\n')
            with self.assertRaises((ValueError,RuntimeError)):api.publish(source,'main.as',root/'bad.swf',**settings)
            self.assertFalse((root/'bad.swf').exists())
