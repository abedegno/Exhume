"""Fresh project-owned publication, typed asset linkage and separate exact-file gate.

The publisher is trusted project code, not a sandboxed source-coverage oracle.
Receipts explicitly do not establish complete source coverage or runtime behavior.
"""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path,PurePosixPath
import re
import shutil
import signal
import uuid
import subprocess
import tempfile
from assets import compose


def sha(data):return hashlib.sha256(data).hexdigest()


def _regular(path):
    if path.is_symlink() or not path.is_file():raise ValueError('Expected regular file: '+str(path))
    return path.read_bytes()


def _local(root,name):
    if not isinstance(name,str) or not name or '\\' in name or '\0' in name:raise ValueError('Invalid project path')
    parts=name.split('/')
    if any(p in {'','.','..'} for p in parts) or PurePosixPath(name).is_absolute():raise ValueError('Project path escapes root')
    path=root/name
    for parent in [path,*path.parents]:
        if parent==root:break
        if parent.is_symlink():raise ValueError('Linked project path: '+name)
    return path


def _files(root):
    if root.is_symlink():raise ValueError('Linked input tree')
    if root.is_file():return {root:_regular(root)}
    if not root.is_dir():raise ValueError('Missing input tree: '+str(root))
    result={}
    for path in root.rglob('*'):
        if path.is_symlink():raise ValueError('Linked input: '+str(path))
        if path.is_file():result[path]=_regular(path)
        elif not path.is_dir():raise ValueError('Special input: '+str(path))
    return result


def _tree_pin(row):
    path=Path(row['path'])
    if not path.is_absolute():raise ValueError('Dependency paths must be absolute')
    if 'files' in row:
        expected=row['files']
        if not isinstance(expected,dict) or not expected:raise ValueError('Dependency file inventory must be explicit')
        for name in expected:_local(path,name)
        actual={p.relative_to(path).as_posix():sha(raw) for p,raw in _files(path).items()}
        if actual!=expected:raise ValueError('Dependency inventory differs: '+str(path))
    elif set(row)=={'path','sha256'}:
        if sha(_regular(path))!=row['sha256']:raise ValueError('Dependency identity differs: '+str(path))
    else:raise ValueError('Dependency needs sha256 or files')
    return path


def _atomic(path,data):
    temporary=path.with_name(path.name+'.tmp')
    try:
        with temporary.open('xb') as stream:stream.write(data)
        temporary.replace(path)
    finally:
        if temporary.exists():temporary.unlink()


def build(cfg,exact=False,accept=False):
    original_root=Path(cfg.root).absolute();root=original_root.resolve();output=Path(cfg.build)
    if not output.is_absolute():output=original_root/output
    if not output.is_relative_to(original_root) or output==original_root:raise ValueError('Build output must be project-contained')
    output=_local(root,output.relative_to(original_root).as_posix())
    folder=output/'flash-avm1'
    def protected_paths():
        manifest=_local(root,cfg.raw.get('flash',{})['manifest']);spec=json.loads(_regular(manifest))
        protected=[manifest,Path(cfg.file).resolve(),Path(cfg.profile_dir).resolve()/'profile.toml',
                   _local(root,spec['layout']),_local(root,spec['assets']),
                   *[_local(root,n) for n in spec['inputs']]]
        if cfg.image:protected.append(Path(cfg.image).resolve())
        for group in ['tools','dependencies']:
            for row in spec[group].values():
                path=Path(row['path'])
                if not path.is_absolute():raise ValueError('Dependency paths must be absolute')
                protected.append(path.resolve())
        for path in protected:
            if path==folder or folder in path.parents or path in folder.parents:
                raise ValueError('Build output overlaps a protected input')
    # Do not create managed output inside a source tree on a first invalid attempt.
    if not folder.exists():protected_paths()
    folder.mkdir(parents=True,exist_ok=True)
    if folder.is_symlink():raise ValueError('Linked build directory')
    if (folder/'.lock').is_symlink():raise ValueError('Linked build lock')
    with (folder/'.lock').open('a+b') as descriptor:
        fcntl.flock(descriptor,fcntl.LOCK_EX)
        # This journal is authoritative even when an unreadable manifest prevents
        # identifying which old artifacts have since become declared inputs.
        attempt=uuid.uuid4().hex
        journal=folder/'attempt.json'
        if journal.is_symlink():raise ValueError('Linked attempt journal')
        def state(status):_atomic(journal,(json.dumps(dict(attempt=attempt,status=status))+'\n').encode())
        state('BUILDING')
        cleared=False
        try:
            protected_paths()
            for name in ['build.json','gate.json','accepted.json','movie.swf']:
                path=folder/name
                if path.is_symlink():raise ValueError('Linked canonical build output')
            cleared=True
            for name in ['build.json','gate.json','accepted.json','movie.swf']:(folder/name).unlink(missing_ok=True)
            report=_build(cfg,root,folder,exact,accept,attempt)
            state('ACCEPTED' if accept else 'EXACT_FILE' if exact else 'PUBLISHED')
            return report
        except BaseException:
            if cleared:
                for name in ['build.json','gate.json','accepted.json','movie.swf']:(folder/name).unlink(missing_ok=True)
            state('FAILED')
            raise


def _run_publisher(command,**kwargs):
    timeout=kwargs.pop('timeout')
    # SIGTERM asks a cooperative native supervisor to unwind its state context.
    # Never SIGKILL that supervisor: cleanup must finish before releasing locks.
    with subprocess.Popen(command,start_new_session=True,**kwargs) as process:
        try:
            process.wait(timeout=timeout)
        except BaseException:
            if process.poll() is None:process.terminate()
            process.wait()
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            raise
        return process


def _build(cfg,root,folder,exact,accept,attempt):
    manifest=_local(root,cfg.raw.get('flash',{})['manifest']);manifest_raw=_regular(manifest);spec=json.loads(manifest_raw)
    if type(spec.get('schema')) is not int or spec['schema']!=1:raise ValueError('Unsupported Flash project schema')
    if set(spec)!={'schema','inputs','tools','dependencies','publisher','layout','assets'}:raise ValueError('Unknown Flash project fields')
    inputs=spec['inputs']
    if not isinstance(inputs,list) or not inputs:raise ValueError('Declare current publisher/source inputs')
    paths=[_local(root,n) for n in inputs]
    if any(p==folder or p in folder.parents or folder in p.parents for p in paths):raise ValueError('Source and build output overlap')
    def source_bytes():
        result={}
        for p in paths:
            for f,raw in _files(p).items():
                relative=f.relative_to(root)
                if relative in result:raise ValueError('Duplicate source input')
                result[relative]=raw
        return result
    sources=source_bytes()
    if not sources:raise ValueError('Empty publisher/source input set')
    layout_path=_local(root,spec['layout']);layout_raw=_regular(layout_path);layout=json.loads(layout_raw)
    assets=_local(root,spec['assets']);asset_files=_files(assets)
    config_path=Path(cfg.file);profile_path=Path(cfg.profile_dir)/'profile.toml'
    metadata={p:_regular(p) for p in [manifest,layout_path,config_path,profile_path]}
    for p in Path(__file__).parent.iterdir():
        if p.suffix=='.py' or p.name.endswith('.jsfl.in'):metadata[p]=_regular(p)
    if hasattr(cfg,'config_raw') and metadata[config_path]!=cfg.config_raw:raise ValueError('Configuration changed after loading')
    if hasattr(cfg,'profile_raw') and metadata[profile_path]!=cfg.profile_raw:raise ValueError('Profile changed after loading')
    tools=spec['tools'];dependencies=spec['dependencies']
    if not isinstance(tools,dict) or not tools or not isinstance(dependencies,dict):raise ValueError('Declare tools and dependencies')
    actual_tools={}
    def check_tools():
        for name,row in tools.items():
            if not re.fullmatch('[A-Za-z][A-Za-z0-9_]*',name) or set(row)!={'path','sha256'}:raise ValueError('Invalid executable declaration')
            actual_tools[name]=_tree_pin(row)
        for row in dependencies.values():_tree_pin(row)
    check_tools()
    reference=None;reference_path=None
    if exact:
        reference_path=Path(cfg.image) if cfg.image else None
        expected=cfg.raw.get('binary',{}).get('sha256')
        if reference_path is None or not isinstance(expected,str) or not re.fullmatch('[0-9a-f]{64}',expected):raise ValueError('Exact gate requires a pinned reference SWF')
        reference=_regular(reference_path)
        if sha(reference)!=expected:raise ValueError('Reference SWF identity differs')
    def check_inputs():
        if source_bytes()!=sources:raise ValueError('Project source changed during publication')
        if _files(assets)!=asset_files:raise ValueError('Passive assets changed during publication')
        for p,raw in metadata.items():
            if _regular(p)!=raw:raise ValueError('Project configuration/layout changed during publication')
        if reference_path is not None and _regular(reference_path)!=reference:raise ValueError('Reference changed during publication')
        check_tools()
    publisher=spec['publisher']
    if set(publisher)!={'command','timeout'} or not isinstance(publisher['command'],list) or not publisher['command'] or not all(isinstance(a,str) for a in publisher['command']):raise ValueError('Publisher must be an argument vector')
    timeout=publisher['timeout']
    if isinstance(timeout,bool) or not isinstance(timeout,(int,float)) or not 0<timeout<=3600:raise ValueError('Invalid publisher timeout')
    with tempfile.TemporaryDirectory(prefix='publish-',dir=folder) as directory:
        work=Path(directory);stage=work/'inputs';stage.mkdir();published=work/'published.swf'
        for relative,raw in sources.items():
            p=stage/relative;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw)
        variables={'stage':str(stage),'output':str(published),**{'tool_'+n:str(p) for n,p in actual_tools.items()}}
        command=[a.format_map(variables) for a in publisher['command']]
        if Path(command[0]) not in actual_tools.values():raise ValueError('Publisher executable is not a pinned tool')
        home=work/'home';temporary=work/'tmp';home.mkdir();temporary.mkdir()
        environment=dict(PATH=os.defpath,HOME=str(home),TMPDIR=str(temporary)+'/',TMP=str(temporary),TEMP=str(temporary),LANG='C',LC_ALL='C',TZ='UTC',PYTHONDONTWRITEBYTECODE='1')
        with (folder/'publisher.log').open('wb') as log:
            completed=_run_publisher(command,cwd=stage,env=environment,stdout=log,stderr=subprocess.STDOUT,timeout=timeout)
        if completed.returncode:raise RuntimeError('Flash publisher failed; see '+str(folder/'publisher.log'))
        staged={p.relative_to(stage):raw for p,raw in _files(stage).items()}
        if staged!=sources:raise ValueError('Staged source changed during publication')
        check_inputs();published_raw=_regular(published)
        data,proof=compose(layout,assets,published_raw)
        check_inputs()
        if exact and data!=reference:raise ValueError('Whole SWF is not byte-identical to reference')
        report=dict(attempt=attempt,profile='flash-avm1',status='EXACT_FILE' if exact else 'PUBLISHED',output=str(folder/'movie.swf'),
                    sha256=sha(data),whole_file_identity=exact,fresh_publisher_output=True,
                    complete_source_coverage=False,runtime_tested=False,publisher_command=command,
                    declared_inputs={str(p):sha(v) for p,v in sources.items()},
                    metadata_inputs={str(p):sha(v) for p,v in metadata.items()},tools=tools,dependencies=dependencies,
                    action_provenance=proof,
                    scope='All actions come from the fresh declared publisher output; project driver source coverage and live behavior are not proven')
        _atomic(folder/'movie.swf',data)
        check_inputs()
        encoded=(json.dumps(report,indent=2,sort_keys=True)+'\n').encode()
        _atomic(folder/'build.json',encoded)
        if exact:_atomic(folder/'gate.json',encoded)
        if accept:
            if not exact:raise ValueError('Acceptance requires exact-file identity')
            _atomic(folder/'accepted.json',encoded)
        return report
