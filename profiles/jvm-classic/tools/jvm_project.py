"""Pinned historical source compilation and fresh classic JAR publication."""
import fcntl,json,math,os,signal,subprocess,tempfile,uuid
from pathlib import Path
from jvm_archive import compose,read,compare_classes,files
from jvm_class import class_info
import jvm_transforms
from jvm_io import sha,regular,local,tree,pin_path,verify_pin,atomic

TOOLS=Path(__file__).resolve().parent
OUTPUTS=['application.jar','build.json','gate.json','accepted.json']


def _spec(root,cfg,folder,dependencies=()):
    manifest=local(root,cfg.raw['jvm']['manifest']);raw=regular(manifest);spec=json.loads(raw)
    base={'schema','sources','resources','layout','timeout','toolchain'}
    if not isinstance(spec,dict) or type(spec.get('schema')) is not int or spec['schema'] not in {1,2} or set(spec)!=(base if spec['schema']==1 else base|{'transforms'}):raise ValueError('Unsupported JVM manifest schema')
    tc=spec['toolchain']
    if not isinstance(tc,dict) or set(tc)!={'kind','java','compiler','platform','runtime','classpath','source','target','debug','proc_none'}:raise ValueError('Unknown compiler declaration')
    levels={('1.3','1.2'),('1.5','1.5'),('1.5','1.6'),('1.6','1.5'),('1.6','1.6')}
    if tc['kind'] not in {'javac','ecj'} or (tc['source'],tc['target']) not in levels or tc['debug'] not in {'all','none'} or type(tc['proc_none']) is not bool:raise ValueError('Unqualified compiler settings')
    if not isinstance(tc['runtime'],list) or not isinstance(tc['classpath'],list):raise ValueError('Declare runtime/classpath file pins')
    if not isinstance(spec['sources'],list) or not spec['sources'] or len(set(spec['sources']))!=len(spec['sources']):raise ValueError('Declare unique source roots')
    if isinstance(spec['timeout'],bool) or not isinstance(spec['timeout'],(float,int)) or not math.isfinite(spec['timeout']) or not 0<spec['timeout']<=3600:raise ValueError('Invalid compiler deadline')
    pins=[tc[k] for k in ['java','compiler','platform']]+tc['runtime']+tc['classpath']
    step_pins,step_inputs=jvm_transforms.declarations(root,spec['transforms']) if spec['schema']==2 else ([],[])
    pins+=step_pins+list(dependencies)
    protected=[*step_inputs,manifest,Path(cfg.file).resolve(),Path(cfg.profile_dir).resolve(),local(root,spec['layout']),local(root,spec['resources']),*[local(root,n) for n in spec['sources']],*[pin_path(row) for row in pins]]
    if cfg.image:protected.append(Path(cfg.image).resolve())
    if any(p==folder or folder in p.parents or p in folder.parents for p in protected):raise ValueError('Output overlaps a protected input')
    return spec,manifest,raw,pins


def _journal_safe(root,cfg,folder,dependencies=()):
    """Conservatively identify journal inputs even when schema validation fails."""
    paths=[Path(cfg.file).resolve(),Path(cfg.profile_dir).resolve()]
    if cfg.image:paths.append(Path(cfg.image).resolve())
    try:
        manifest=local(root,cfg.raw['jvm']['manifest']);paths.append(manifest)
        spec=json.loads(regular(manifest))
        if isinstance(spec,dict):
            paths+=jvm_transforms.paths_only(root,spec.get('transforms'))
            names=[spec.get('resources'),spec.get('layout')]
            if isinstance(spec.get('sources'),list):names+=spec['sources']
            for name in names:
                try:paths.append(local(root,name))
                except (TypeError,ValueError):pass
            tc=spec.get('toolchain',{})
            if isinstance(tc,dict):
                rows=[tc.get(k) for k in ['java','compiler','platform']]
                for key in ['runtime','classpath']:
                    if isinstance(tc.get(key),list):rows+=tc[key]
                for row in rows:
                    try:paths.append(pin_path(row))
                    except (KeyError,TypeError,ValueError):pass
    except (OSError,KeyError,TypeError,ValueError):pass
    for row in dependencies:
        if isinstance(row,dict) and isinstance(row.get('path'),str) and Path(row['path']).is_absolute():paths.append(Path(row['path']).resolve())
    controls=[folder/'attempt.json',folder/'attempt.json.tmp']
    return not any(p==control or p in control.parents or control in p.parents for p in paths for control in controls)


def _invalidate(folder):
    # If a journal has become an input, preserve it. An exclusive, unique marker
    # invalidates the old receipt IDs without replacing any preexisting file.
    attempts=set()
    for name in ['attempt.json','build.json','gate.json','accepted.json']:
        try:
            value=json.loads(regular(folder/name)).get('attempt')
            if isinstance(value,str):attempts.add(value)
        except (OSError,ValueError,AttributeError):pass
    if attempts:
        path=folder/('invalidation-'+uuid.uuid4().hex+'.json')
        with path.open('x') as stream:json.dump(dict(format='exhume-jvm-invalidation-v1',attempts=sorted(attempts)),stream)


def receipt_current(folder,receipt):
    """Read-only currency check, including failed preflights with protected journals."""
    folder=Path(folder)
    try:
        journal=json.loads(regular(folder/'attempt.json'))
        if journal['status'] not in {'PUBLISHED','EXACT_FILE','ACCEPTED'} or journal['attempt']!=receipt['attempt']:return False
        for path in folder.glob('invalidation-*.json'):
            marker=json.loads(regular(path))
            if set(marker)!={'format','attempts'} or marker['format']!='exhume-jvm-invalidation-v1' or not isinstance(marker['attempts'],list):return False
            if receipt['attempt'] in marker['attempts']:return False
        return True
    except (OSError,ValueError,KeyError,TypeError):return False


def build(cfg,exact=False,accept=False,*,dependencies=()):
    original=Path(cfg.root).absolute();root=original.resolve();output=Path(cfg.build)
    if not output.is_absolute():output=original/output
    if output==original or not output.is_relative_to(original):raise ValueError('Build must be contained in project')
    folder=local(root,output.relative_to(original).as_posix())/'jvm-classic'
    if not folder.exists():_spec(root,cfg,folder,dependencies)
    folder.mkdir(parents=True,exist_ok=True)
    if folder.is_symlink() or (folder/'.lock').is_symlink() or (folder/'attempt.json').is_symlink():raise ValueError('Linked build metadata')
    with (folder/'.lock').open('a+b') as guard:
        fcntl.flock(guard,fcntl.LOCK_EX);attempt=uuid.uuid4().hex
        def state(status):atomic(folder/'attempt.json',(json.dumps(dict(attempt=attempt,status=status))+'\n').encode())
        cleared=False
        try:
            spec,manifest,raw,pins=_spec(root,cfg,folder,dependencies)
            state('BUILDING')
            if any((folder/n).is_symlink() for n in OUTPUTS):raise ValueError('Linked canonical output')
            cleared=True
            for n in OUTPUTS:(folder/n).unlink(missing_ok=True)
            report=_build(cfg,root,folder,spec,manifest,raw,pins,exact,accept,attempt,dependencies)
            state('ACCEPTED' if accept else 'EXACT_FILE' if exact else 'PUBLISHED');return report
        except BaseException:
            if cleared:
                for n in OUTPUTS:(folder/n).unlink(missing_ok=True)
            if not cleared:_invalidate(folder)
            if _journal_safe(root,cfg,folder,dependencies):state('FAILED')
            raise


def _run(command,cwd,environment,log,timeout):
    with log.open('wb') as stream,subprocess.Popen(command,cwd=cwd,env=environment,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True) as process:
        try:process.wait(timeout=timeout)
        except BaseException:
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            process.wait();raise
        if process.returncode:raise RuntimeError('Historical compiler failed; see '+str(log))


def _build(cfg,root,folder,spec,manifest,raw,pins,exact,accept,attempt,dependencies):
    tc=spec['toolchain'];launcher=TOOLS/('LegacyJavac.java' if tc['kind']=='javac' else 'LegacyEcj.java')
    roots=[local(root,n) for n in spec['sources']]
    def sources():
        result={}
        for source in roots:
            for path,data in tree(source).items():
                if path.suffix!='.java':raise ValueError('Source roots may contain only .java files')
                relative=path.relative_to(root)
                if relative in result:raise ValueError('Overlapping source roots')
                result[relative]=data
        if not result:raise ValueError('No Java sources')
        return result
    current=sources();resources=local(root,spec['resources']);resource_snapshot=tree(resources)
    layout_path=local(root,spec['layout']);layout_raw=regular(layout_path);layout=json.loads(layout_raw)
    metadata={manifest:raw,layout_path:layout_raw,Path(cfg.file):regular(cfg.file),Path(cfg.profile_dir)/'profile.toml':regular(Path(cfg.profile_dir)/'profile.toml')}
    metadata.update({p:regular(p) for p in TOOLS.iterdir() if p.suffix in {'.py','.java'}})
    for attribute,path in [('config_raw',Path(cfg.file)),('profile_raw',Path(cfg.profile_dir)/'profile.toml')]:
        if hasattr(cfg,attribute) and getattr(cfg,attribute)!=metadata[path]:raise ValueError('Loaded configuration changed')
    reference=None
    if exact:
        expected=cfg.raw.get('binary',{}).get('sha256')
        if not cfg.image or not isinstance(expected,str) or len(expected)!=64:raise ValueError('Exact gate needs a SHA-256-pinned reference')
        reference=regular(cfg.image)
        if sha(reference)!=expected:raise ValueError('Reference hash differs')
    steps=spec.get('transforms',[])
    _,step_inputs=jvm_transforms.declarations(root,steps) if steps else ([],[])
    metadata.update({p:regular(p) for p in step_inputs})
    pinned=[verify_pin(row) for row in pins]
    # Do not offer the reference application as a compiler input.
    if cfg.image and Path(cfg.image).resolve() in pinned:raise ValueError('Reference archive cannot be a compiler dependency')
    def check():
        if sources()!=current or tree(resources)!=resource_snapshot:raise ValueError('Source/resources changed during compilation')
        if any(regular(p)!=data for p,data in metadata.items()):raise ValueError('Build metadata changed during compilation')
        for row in pins:verify_pin(row)
        if reference is not None and regular(cfg.image)!=reference:raise ValueError('Reference changed during compilation')
    with tempfile.TemporaryDirectory(prefix='compile-',dir=folder) as td:
        work=Path(td);stage=work/'src';stage.mkdir();classes_dir=work/'classes';classes_dir.mkdir()
        for relative,data in current.items():
            p=stage/relative;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
        staged_launcher=work/launcher.name;staged_launcher.write_bytes(regular(launcher))
        # Empty explicit source/class paths prevent implicit source discovery.
        empty=work/'empty';empty.mkdir()
        command=[str(verify_pin(tc['java'])),str(staged_launcher),str(verify_pin(tc['compiler'])),
                 '-source',tc['source'],'-target',tc['target'],'-g' if tc['debug']=='all' else '-g:none','-encoding','UTF-8',
                 *(['-proc:none'] if tc['proc_none'] else []),'-bootclasspath',str(verify_pin(tc['platform'])),
                 '-classpath',os.pathsep.join(map(str,[empty,*[verify_pin(p) for p in [*tc['classpath'],*dependencies]]])),
                 '-sourcepath',str(empty),'-d',str(classes_dir),*[str(stage/p) for p in sorted(current)]]
        home=work/'home';home.mkdir();temporary=work/'tmp';temporary.mkdir()
        environment=dict(PATH=os.defpath,HOME=str(home),TMPDIR=str(temporary)+'/',TMP=str(temporary),TEMP=str(temporary),LANG='C',LC_ALL='C',TZ='UTC',PYTHONDONTWRITEBYTECODE='1')
        _run(command,stage,environment,folder/'compiler.log',spec['timeout'])
        if {p.relative_to(stage):v for p,v in tree(stage).items()}!=current:raise ValueError('Staged source changed')
        if regular(staged_launcher)!=metadata[launcher]:raise ValueError('Compiler launcher changed')
        check();classes=files(classes_dir)
        groups={}
        for name,data in classes.items():
            info=class_info(data)
            if name!=info['name']+'.class' or not name.endswith('.class'):raise ValueError('Compiler class name/path differs')
            if info['source_file'] is not None:
                source=Path(name).parent/info['source_file']
                if not any(p.parts[-len(source.parts):]==source.parts for p in current):raise ValueError('SourceFile has no declared source')
                groups[name]=source.as_posix()
        transformations=[];evidence=None
        if steps:
            def checked_run(*args):
                check();_run(*args);check()
            classes,transformations=jvm_transforms.apply(root,steps,classes_dir,work/'evidence',environment,spec['timeout'],checked_run)
            evidence=dict(root=str(folder/'evidence'/attempt),files={p.relative_to(work/'evidence').as_posix():sha(raw) for p,raw in tree(work/'evidence').items()})
        data=compose(layout,resources,classes);check()
        comparison=None
        if exact:
            _,payloads=read(reference);comparison=compare_classes({n:v for n,v in payloads.items() if n.endswith('.class')},classes)
            if not comparison['equal'] or data!=reference:raise ValueError('Raw class/whole JAR identity differs')
        if accept and not exact:raise ValueError('Acceptance requires exact identity')
        report=dict(profile='jvm-classic',attempt=attempt,status='EXACT_FILE' if exact else 'PUBLISHED',
                    output=str(folder/'application.jar'),sha256=sha(data),whole_file_identity=exact,classes=comparison,
                    fresh_source_build=True,complete_source_coverage=False,runtime_tested=False,command=command,
                    source_groups=groups,dependency_inputs=list(dependencies),transformations=transformations,evidence=evidence,source_hashes={str(p):sha(v) for p,v in current.items()},
                    resource_hashes={str(p.relative_to(resources)):sha(v) for p,v in resource_snapshot.items()},
                    metadata_hashes={str(p):sha(v) for p,v in metadata.items()},toolchain=tc,
                    scope='Fresh compilation and declared input consistency; classpath ownership, complete source coverage and runtime behavior are not proven')
        check()
        if evidence is not None:
            parent=folder/'evidence'
            if parent.is_symlink():raise ValueError('Linked historical evidence directory')
            parent.mkdir(exist_ok=True);destination=parent/attempt
            if destination.exists() or destination.is_symlink():raise ValueError('Historical evidence attempt already exists')
            (work/'evidence').rename(destination);jvm_transforms.verify_evidence(report)
        atomic(folder/'application.jar',data)
        encoded=(json.dumps(report,indent=2,sort_keys=True)+'\n').encode();atomic(folder/'build.json',encoded)
        if exact:atomic(folder/'gate.json',encoded)
        if accept:atomic(folder/'accepted.json',encoded)
        return report
