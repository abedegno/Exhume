"""Owned timeline AS2 publication in a dedicated normally initialized Flash8/Wine prefix.

No tool installation, activation handling, binary patching or live-runtime proof.
Larger authoring documents use a project-owned publisher under the same gate.
"""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
from swf8 import read_swf

FLASH8_SHA256='ac443ce0541ad569e753ab7abd22e37d91928e7045fc12be440fe8cd6c6b7a91'
REGISTRY=r'HKCU\Software\Macromedia\Flash 8\ActionsInspector'


def windows_path(prefix,path):
    drive=Path(prefix).resolve()/'drive_c';path=Path(path).resolve()
    if not path.is_relative_to(drive):raise ValueError('Flash SDK/job must be inside configured Wine C: drive')
    return 'C:\\'+str(path.relative_to(drive)).replace('/','\\')


def _restore(actions):
    errors=[]
    for name,action in actions:
        try:action()
        except Exception as error:errors.append(name+': '+str(error))
    if errors:raise RuntimeError('Flash compiler state restoration failed: '+'; '.join(errors))


@contextmanager
def deferred_cancellation():
    previous=signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGTERM,signal.SIGINT})
    try:yield
    finally:signal.pthread_sigmask(signal.SIG_SETMASK,previous)


@contextmanager
def compiler_context(sdk,backup,classpath,read_registry,write_registry):
    sdk=Path(sdk);cache=sdk/'aso';backup=Path(backup)
    if cache.is_symlink() or backup.exists() or backup.is_symlink():raise ValueError('Aliased cache or preexisting backup')
    before=read_registry();had_cache=cache.exists();moved=False
    try:
        with deferred_cancellation():
            if had_cache:
                if not cache.is_dir():raise ValueError('Compiler cache is not a directory')
                shutil.move(cache,backup);moved=True
        write_registry(classpath)
        yield
    finally:
        def restore_cache():
            if had_cache and not moved:return
            if cache.is_symlink():raise ValueError('Generated cache was replaced by a symlink')
            if cache.exists():shutil.rmtree(cache)
            if moved:shutil.move(backup,cache)
        with deferred_cancellation():
            _restore([('registry',lambda:write_registry(before)),('cache',restore_cache)])


@contextmanager
def cancellation_context():
    """One cooperative cancellation; restoration is protected from repeats."""
    def cancel(signum,frame):
        signal.signal(signal.SIGTERM,signal.SIG_IGN)
        signal.signal(signal.SIGINT,signal.SIG_IGN)
        raise RuntimeError('Native publication cancelled; restoring compiler state')
    previous={sig:signal.signal(sig,cancel) for sig in [signal.SIGTERM,signal.SIGINT]}
    try:yield
    finally:
        for sig,handler in previous.items():signal.signal(sig,handler)


def _native_call(command,environment,timeout,wineserver):
    with subprocess.Popen(command,env=environment,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True) as process:
        try:
            stdout,stderr=process.communicate(timeout=timeout)
        except BaseException:
            # Wine can detach children into the prefix server. This prefix is
            # dedicated: stop and wait for that server before touching SDK state.
            with deferred_cancellation():
                try:os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                subprocess.run([str(wineserver),'-k'],env=environment,check=True)
                subprocess.run([str(wineserver),'-w'],env=environment,check=True)
                process.communicate()
            raise
        if process.returncode:
            with deferred_cancellation():
                subprocess.run([str(wineserver),'-k'],env=environment,check=True)
                subprocess.run([str(wineserver),'-w'],env=environment,check=True)
            raise subprocess.CalledProcessError(process.returncode,command,stdout,stderr)
        return subprocess.CompletedProcess(command,process.returncode,stdout,stderr)


def _source_files(root):
    if root.is_symlink() or not root.is_dir():raise ValueError('Source root must be a regular directory')
    result={}
    for path in root.rglob('*'):
        if path.is_symlink():raise ValueError('Linked ActionScript input')
        if path.is_file():result[path.relative_to(root)]=path.read_bytes()
        elif not path.is_dir():raise ValueError('Special ActionScript input')
    return result


def publish(*args,**kwargs):
    with cancellation_context():return _publish(*args,**kwargs)


def _publish(source_root,entry,output,*,wine,prefix,sdk=None,executable=None,timeout=120):
    source_root=Path(source_root);sources=_source_files(source_root);output=Path(output)
    relative=Path(entry)
    if relative.is_absolute() or any(p in {'.','..'} for p in relative.parts) or relative not in sources or relative.suffix.lower()!='.as':raise ValueError('Entry must name a declared .as file')
    if output.exists() or output.is_symlink() or output.resolve().is_relative_to(source_root.resolve()):raise ValueError('Output must be fresh and outside source')
    prefix=Path(prefix).resolve();wine=Path(wine).resolve()
    if not wine.is_file() or not prefix.is_dir() or not (prefix/'drive_c').is_dir():raise ValueError('Missing Wine executable or initialized prefix')
    if sdk is None:
        candidates=list((prefix/'drive_c/users').glob('*/AppData/Local/Macromedia/Flash 8/en/Configuration/Classes'))
        if len(candidates)!=1:raise ValueError('Configure SDK explicitly when zero or multiple profiles exist')
        sdk=candidates[0]
    sdk=Path(sdk).resolve();windows_path(prefix,sdk)
    if not sdk.is_dir():raise ValueError('Missing Flash8 SDK classes')
    executable=Path(executable).resolve() if executable else prefix/'drive_c/Program Files (x86)/Macromedia/Flash 8/Flash.exe'
    if executable.is_symlink() or not executable.is_file() or hashlib.sha256(executable.read_bytes()).hexdigest()!=FLASH8_SHA256:raise ValueError('Unmeasured Flash8 executable')
    exe=windows_path(prefix,executable)
    environment=dict(os.environ,WINEPREFIX=str(prefix),WINEDLLOVERRIDES='mscoree,mshtml=d',WINEDEBUG='-all',MVK_CONFIG_LOG_LEVEL='0')
    wineserver=wine.with_name('wineserver')
    if not wineserver.is_file():raise ValueError('Matching wineserver is required for cancellation cleanup')
    def call(arguments):
        # Registry restoration may need a cold Wine-server startup after cancellation.
        deadline=max(120,timeout) if arguments[0]=='reg' else timeout
        return _native_call([str(wine),*arguments],environment,deadline,wineserver)
    def read_registry():
        text=call(['reg','query',REGISTRY,'/v','Package Paths']).stdout.decode('utf-8')
        values=re.findall(r'^\s*Package Paths\s+REG_SZ[ \t]+([^\r\n]*)',text,re.M)
        if len(values)!=1:raise ValueError('Initialize Flash8 classpath normally before publication')
        return values[0]
    def write_registry(value):
        call(['reg','add',REGISTRY,'/v','Package Paths','/t','REG_SZ','/d',value,'/f'])
        if read_registry()!=value:raise ValueError('Flash8 registry classpath write failed')
    lock=prefix/'.source-build.lock'
    if lock.is_symlink():raise ValueError('Linked prefix lock')
    with lock.open('a+b') as guard:
        fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with tempfile.TemporaryDirectory(prefix='exhume-flash8-',dir=prefix/'drive_c') as directory:
            job=Path(directory);stage=job/'src';stage.mkdir()
            for name,raw in sources.items():
                path=stage/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
            base='file:///C|/'+job.name+'/'
            script=(Path(__file__).with_name('publisher.jsfl.in')).read_text()
            script=script.replace('@BASE@',json.dumps(base)).replace('@ENTRY@',json.dumps('src/'+relative.as_posix()))
            (job/'publish.jsfl').write_text(script)
            try:
                with compiler_context(sdk,job/'cache-before',windows_path(prefix,stage)+';'+windows_path(prefix,sdk),read_registry,write_registry):
                    call([exe,windows_path(prefix,job/'publish.jsfl')])
                    result=(job/'result.txt').read_text()
                    diagnostics=(job/'compiler.txt').read_text(encoding='utf-8-sig')
                    if result!='PUBLISHED' or diagnostics.strip():raise RuntimeError('Flash8 source compilation failed: '+result+' '+diagnostics)
                    data=(job/'published.swf').read_bytes();read_swf(data)
                    if _source_files(stage)!=sources or _source_files(source_root)!=sources:raise ValueError('Source changed during native publication')
            except (subprocess.SubprocessError,OSError) as error:raise RuntimeError('Native Flash8 publication failed: '+str(error)) from error
            output.parent.mkdir(parents=True,exist_ok=True)
            with output.open('xb') as stream:stream.write(data)
            return dict(publisher='Flash8/Wine',flash_executable_sha256=FLASH8_SHA256,output=str(output),sha256=hashlib.sha256(data).hexdigest(),registry_and_cache_restored=True,runtime_tested=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ['source-root','entry','output','wine','prefix']:parser.add_argument('--'+name,required=True)
    parser.add_argument('--sdk');parser.add_argument('--executable');parser.add_argument('--timeout',type=int,default=120)
    args=parser.parse_args()
    try:print(json.dumps(publish(args.source_root,args.entry,args.output,wine=args.wine,prefix=args.prefix,sdk=args.sdk,executable=args.executable,timeout=args.timeout),indent=2))
    except (ValueError,RuntimeError,OSError) as error:parser.exit(1,str(error)+'\n')
