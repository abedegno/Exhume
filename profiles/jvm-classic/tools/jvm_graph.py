"""Fresh source dependency DAGs and explicitly owned nested deployment members."""
import copy,fcntl,json,re,uuid
from pathlib import Path
import jvm_archive as archive
import jvm_deploy_archive as deploy
import jvm_project as module
import jvm_transforms
from jvm_io import local,regular,tree,sha,verify_pin,pin_path,atomic

OUTPUTS=['application.jar','application.war','application.ear','build.json','gate.json','accepted.json']
MAX_TOTAL=128*1024*1024


def _child(cfg,manifest,build=None):
    child=copy.copy(cfg);child.raw=copy.deepcopy(cfg.raw);child.raw['jvm']={'manifest':manifest}
    if build is not None:child.build=str(build);child.image=None
    return child


def _shape(graph):
    if not isinstance(graph,dict) or set(graph)!={'format','nodes','target'} or graph['format']!=deploy.FORMAT:raise ValueError('Unsupported deployment graph')
    nodes=graph['nodes']
    if not isinstance(nodes,dict) or not 1<=len(nodes)<=64 or any(not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*',n) for n in nodes):raise ValueError('Invalid graph node inventory')
    edges={}
    for key,node in nodes.items():
        if not isinstance(node,dict):raise ValueError('Invalid graph node')
        kind=node.get('kind')
        if kind=='module':
            if set(node)!={'kind','manifest','dependencies'} or not isinstance(node['dependencies'],list) or len(set(node['dependencies']))!=len(node['dependencies']):raise ValueError('Invalid module node')
            edges[key]=node['dependencies']
        elif kind=='supplied':
            if set(node)!={'kind','type','role','artifact'} or node['type'] not in deploy.TYPES or node['role'] not in {'vendor','compile-only'}:raise ValueError('Invalid supplied artifact')
            pin_path(node['artifact']);edges[key]=[]
        elif kind=='archive':
            if set(node)!={'kind','type','layout','resources','members'} or node['type'] not in deploy.TYPES or not isinstance(node['members'],dict):raise ValueError('Invalid archive node')
            edges[key]=[]
            for name,producer in node['members'].items():
                archive.safe_name(name,nested=True)
                if name.endswith('/') or not isinstance(producer,dict) or set(producer) not in ({'node'},{'node','entry'}):raise ValueError('Invalid member producer')
                if 'entry' in producer:
                    archive.safe_name(producer['entry'],nested=True)
                    if producer['entry'].endswith('/'):raise ValueError('Directory entry producer unsupported')
                edges[key].append(producer['node'])
        else:raise ValueError('Unknown graph node kind')
    for key,refs in edges.items():
        for ref in refs:
            if not isinstance(ref,str) or ref not in nodes:raise ValueError('Missing graph node')
            dependency=nodes[ref]
            if nodes[key]['kind']=='module' and (dependency['kind']=='archive' or (dependency['kind']=='supplied' and dependency['type']!='jar')):raise ValueError('Compiler dependencies require module/supplied JARs')
            if nodes[key]['kind']=='archive' and dependency.get('role')=='compile-only':raise ValueError('Compile-only input cannot be packaged')
    if not isinstance(graph['target'],str) or graph['target'] not in nodes:raise ValueError('Missing graph target')
    if nodes[graph['target']]['kind']!='archive':raise ValueError('Deployment target must be archive node')
    order=[];active=set();done=set();heights={}
    def visit(key):
        if key in active:raise ValueError('Cyclic dependency graph')
        if key in done:return
        active.add(key)
        for ref in edges[key]:visit(ref)
        height=1+max((heights[r] for r in edges[key]),default=0)
        if height>8:raise ValueError('Graph depth limit')
        active.remove(key);done.add(key);order.append(key);heights[key]=height
    visit(graph['target'])
    if done!=set(nodes):raise ValueError('Unused graph nodes')
    return order,edges


def _prepare(root,cfg,folder):
    if set(cfg.raw.get('jvm',{}))!={'graph'}:raise ValueError('Use either jvm.graph or jvm.manifest')
    path=local(root,cfg.raw['jvm']['graph']);raw=regular(path);graph=json.loads(raw);order,edges=_shape(graph)
    metadata={path:raw,Path(cfg.file):regular(cfg.file),Path(cfg.profile_dir)/'profile.toml':regular(Path(cfg.profile_dir)/'profile.toml')}
    metadata.update({p:regular(p) for p in Path(__file__).parent.iterdir() if p.suffix in {'.py','.java'}})
    for attr,p in [('config_raw',Path(cfg.file)),('profile_raw',Path(cfg.profile_dir)/'profile.toml')]:
        if hasattr(cfg,attr) and getattr(cfg,attr)!=metadata[p]:raise ValueError('Loaded graph configuration changed')
    roots=[];pins=[];protected=list(metadata)
    if cfg.image:protected.append(Path(cfg.image).resolve())
    for key in order:
        node=graph['nodes'][key]
        if node['kind']=='module':
            child=_child(cfg,node['manifest']);spec,manifest,source_raw,rows=module._spec(root,child,folder)
            metadata[manifest]=source_raw;pins+=rows
            paths=[local(root,spec['layout']),local(root,spec['resources']),*[local(root,n) for n in spec['sources']]]
            _,definitions=jvm_transforms.declarations(root,spec['transforms']) if spec.get('transforms') else ([],[])
            paths+=definitions
            for p in paths:
                if p not in roots:roots.append(p)
        elif node['kind']=='supplied':pins.append(node['artifact'])
        else:
            for field in ['layout','resources']:
                p=local(root,node[field])
                if p not in roots:roots.append(p)
    protected+=roots+[pin_path(p) for p in pins]
    if any(p==folder or p in folder.parents or folder in p.parents for p in protected):raise ValueError('Graph output overlaps protected input')
    for pin in pins:
        p=verify_pin(pin)
        if cfg.image and p==Path(cfg.image).resolve():raise ValueError('Reference deployment cannot be a build dependency')
    snapshots={p:tree(p) for p in roots}
    if sum(len(v) for snapshot in snapshots.values() for v in snapshot.values())>MAX_TOTAL:raise ValueError('Graph source/resource size limit')
    return graph,order,edges,metadata,snapshots,pins


def _journal_safe(root,cfg,folder):
    # Collect each declaration independently: an earlier missing/malformed node
    # must not hide a later input that aliases reserved bookkeeping.
    paths=[Path(cfg.file).resolve(),Path(cfg.profile_dir).resolve()]
    if cfg.image:paths.append(Path(cfg.image).resolve())
    def project_path(name):
        try:
            p=local(root,name);paths.append(p);return p
        except (TypeError,ValueError):return None
    def pin(row):
        if isinstance(row,dict) and isinstance(row.get('path'),str) and Path(row['path']).is_absolute():paths.append(Path(row['path']).resolve())
    for key in ['graph','manifest']:project_path(cfg.raw.get('jvm',{}).get(key))
    try:graph=json.loads(regular(local(root,cfg.raw['jvm']['graph'])))
    except (OSError,KeyError,TypeError,ValueError):graph={}
    nodes=graph.get('nodes',{}) if isinstance(graph,dict) else {}
    for node in nodes.values() if isinstance(nodes,dict) else []:
        if not isinstance(node,dict):continue
        pin(node.get('artifact'))
        for field in ['layout','resources']:project_path(node.get(field))
        manifest=project_path(node.get('manifest'))
        if manifest is None:continue
        try:spec=json.loads(regular(manifest))
        except (OSError,TypeError,ValueError):continue
        if not isinstance(spec,dict):continue
        for name in [spec.get('layout'),spec.get('resources'),*(spec.get('sources') if isinstance(spec.get('sources'),list) else [])]:project_path(name)
        paths+=jvm_transforms.paths_only(root,spec.get('transforms'))
        tc=spec.get('toolchain',{})
        if not isinstance(tc,dict):continue
        for field in ['java','compiler','platform']:pin(tc.get(field))
        for field in ['runtime','classpath']:
            rows=tc.get(field,[])
            for row in rows if isinstance(rows,list) else [rows]:pin(row)
    return not any(p==control or p in control.parents or control in p.parents for p in paths for control in [folder/'attempt.json',folder/'attempt.json.tmp'])


def _level(expected,actual,depth=1,budget=None):
    if depth>8:raise ValueError('Nested archive depth limit')
    if budget is None:budget=[0]
    _,old=archive.read(expected,nested=True);_,new=archive.read(actual,nested=True)
    budget[0]+=sum(map(len,old.values()))+sum(map(len,new.values()))
    if budget[0]>2*MAX_TOTAL:raise ValueError('Nested comparison size limit')
    names=set(old)|set(new);members={n:dict(equal=old.get(n)==new.get(n),expected_sha256=sha(old[n]) if n in old else None,actual_sha256=sha(new[n]) if n in new else None) for n in sorted(names)}
    nested={n:_level(old[n],new[n],depth+1,budget) for n in sorted(set(old)&set(new)) if n.rsplit('.',1)[-1].lower() in deploy.TYPES}
    classes=archive.compare_classes({n:v for n,v in old.items() if n.lower().endswith('.class')},{n:v for n,v in new.items() if n.lower().endswith('.class')})
    return dict(whole_file_identity=expected==actual,members=members,classes=classes,nested=nested)


def build(cfg,exact=False,accept=False):
    original=Path(cfg.root).absolute();root=original.resolve();output=Path(cfg.build)
    if not output.is_absolute():output=original/output
    if output==original or not output.is_relative_to(original):raise ValueError('Graph build must be project-contained')
    folder=local(root,output.relative_to(original).as_posix())/'jvm-graph'
    if not folder.exists():_prepare(root,cfg,folder)
    folder.mkdir(parents=True,exist_ok=True)
    if folder.is_symlink() or (folder/'.lock').is_symlink() or (folder/'attempt.json').is_symlink():raise ValueError('Linked graph bookkeeping')
    with (folder/'.lock').open('a+b') as guard:
        fcntl.flock(guard,fcntl.LOCK_EX);attempt=uuid.uuid4().hex;cleared=False
        def state(status):atomic(folder/'attempt.json',(json.dumps(dict(attempt=attempt,status=status))+'\n').encode())
        try:
            prepared=_prepare(root,cfg,folder);state('BUILDING')
            if any((folder/n).is_symlink() for n in OUTPUTS):raise ValueError('Linked graph output')
            cleared=True
            for n in OUTPUTS:(folder/n).unlink(missing_ok=True)
            report=_build(cfg,root,folder,attempt,prepared,exact,accept)
            state('ACCEPTED' if accept else 'EXACT_FILE' if exact else 'PUBLISHED');return report
        except BaseException:
            if cleared:
                for n in OUTPUTS:(folder/n).unlink(missing_ok=True)
            else:module._invalidate(folder)
            if _journal_safe(root,cfg,folder):state('FAILED')
            raise


def _build(cfg,root,folder,attempt,prepared,exact,accept):
    graph,order,edges,metadata,snapshots,pins=prepared;nodes=graph['nodes'];reference=None
    if exact:
        expected=cfg.raw.get('binary',{}).get('sha256')
        if not cfg.image or not isinstance(expected,str) or len(expected)!=64:raise ValueError('Exact graph needs a pinned reference deployment')
        reference=regular(cfg.image)
        if sha(reference)!=expected:raise ValueError('Reference deployment hash differs')
    def check():
        if any(regular(p)!=data for p,data in metadata.items()) or any(tree(p)!=data for p,data in snapshots.items()):raise ValueError('Graph inputs changed during build')
        for row in pins:verify_pin(row)
        if reference is not None and regular(cfg.image)!=reference:raise ValueError('Reference deployment changed')
    parent=folder/'attempts'
    if parent.is_symlink():raise ValueError('Linked graph attempts')
    parent.mkdir(exist_ok=True);work=parent/attempt;work.mkdir();artifacts={};records={};payloads={};total=0
    def sealed():
        for key,data in artifacts.items():
            if regular(records[key]['path'])!=data:raise ValueError('Fresh dependency artifact changed')
    def closure(key):
        result=set()
        def visit(k):
            for ref in edges[k]:
                if ref not in result:result.add(ref);visit(ref)
        visit(key);return [k for k in order if k in result]
    for key in order:
        check();sealed();node=nodes[key];kind=node['kind'];generated=set();member_records={}
        if kind=='module':
            deps=closure(key);rows=[dict(path=records[k]['path'],sha256=sha(artifacts[k])) for k in deps]
            child=_child(cfg,node['manifest'],work/'nodes'/key);result=module.build(child,dependencies=rows)
            data=regular(result['output']);path=Path(result['output']);type_='jar'
            for step in result['transformations']:
                if step['kind']=='jibx':generated.update(step['generated'])
                else:generated={step['mapping'][n] for n in generated}
            extra=dict(dependencies={k:dict(path=records[k]['path'],sha256=sha(artifacts[k]),ownership=records[k]['ownership']) for k in deps},module_receipt=str(path.parent/'build.json'),generated_classes=sorted(generated))
            ownership='source-built'
        elif kind=='supplied':
            data=regular(verify_pin(node['artifact']));path=work/'artifacts'/(key+'.'+node['type']);path.parent.mkdir(exist_ok=True);atomic(path,data);type_=node['type'];ownership='supplied-'+node['role'];extra=dict(pin=node['artifact'])
            _level(data,data)
        else:
            members={}
            for name,producer in node['members'].items():
                ref=producer['node'];entry=producer.get('entry')
                if entry is None:
                    if name.rsplit('.',1)[-1].lower()!=records[ref]['type']:raise ValueError('Packaged artifact suffix/type differs')
                    members[name]=artifacts[ref];owner=records[ref]['ownership']
                else:
                    if ref not in payloads:_,payloads[ref]=archive.read(artifacts[ref],nested=True)
                    if entry not in payloads[ref]:raise ValueError('Missing selected artifact member')
                    members[name]=payloads[ref][entry]
                    if records[ref]['kind']=='module':owner=('generated' if entry in records[ref].get('generated_classes',[]) else 'source-built') if entry.endswith('.class') else 'declared-resource'
                    elif records[ref]['kind']=='archive':owner=records[ref].get('members',{}).get(entry,{}).get('ownership','declared-resource')
                    else:owner=records[ref]['ownership']
                    if entry.endswith('.class') and Path(name).parts[-len(Path(entry).parts):]!=Path(entry).parts:raise ValueError('Selected class path differs from internal artifact entry')
                member_records[name]=dict(node=ref,entry=entry,ownership=owner,sha256=sha(members[name]))
            layout=json.loads(regular(local(root,node['layout'])));data=deploy.compose_node(layout,local(root,node['resources']),members)
            type_=node['type'];ownership='assembled';path=work/'artifacts'/(key+'.'+type_);path.parent.mkdir(exist_ok=True);atomic(path,data);extra=dict(members=member_records)
        total+=len(data)
        if len(data)>archive.MAX_BYTES or total>MAX_TOTAL:raise ValueError('Graph artifact size limit')
        artifacts[key]=data;records[key]=dict(kind=kind,type=type_,path=str(path),sha256=sha(data),ownership=ownership,**extra)
        check();sealed()
    target=graph['target'];levels={};refs={}
    if exact:
        def compare(key,expected):
            if key in refs:
                if refs[key]!=expected:raise ValueError('Conflicting reference occurrences for one graph artifact')
                return
            refs[key]=expected;levels[key]=_level(expected,artifacts[key])
            if nodes[key]['kind']=='archive':
                _,members=archive.read(expected,nested=True)
                for name,producer in nodes[key]['members'].items():
                    if name not in members:raise ValueError('Reference member missing')
                    if 'entry' not in producer:compare(producer['node'],members[name])
                    else:
                        ref=producer['node'];entry=producer['entry'];selected=levels.setdefault(ref,dict(whole_file_identity=False,selected_entries={}))
                        selected.setdefault('selected_entries',{})[entry]=dict(equal=members[name]==payloads[ref][entry],expected_sha256=sha(members[name]),actual_sha256=sha(payloads[ref][entry]))
        compare(target,reference)
        if artifacts[target]!=reference:raise ValueError('Deployment whole-file/member identity differs')
    if accept and not exact:raise ValueError('Acceptance requires exact deployment identity')
    check();sealed();output=folder/('application.'+records[target]['type']);atomic(output,artifacts[target])
    report=dict(profile='jvm-classic-graph',attempt=attempt,status='EXACT_FILE' if exact else 'PUBLISHED',output=str(output),sha256=sha(artifacts[target]),whole_file_identity=exact,order=order,nodes=records,levels=levels,
                complete_source_coverage=False,runtime_tested=False,metadata_hashes={str(p):sha(v) for p,v in metadata.items()},scope='Fresh dependency attempts and explicit member ownership; vendor/source ownership, complete runtime read set, deployment/runtime behavior are not proven')
    encoded=(json.dumps(report,indent=2,sort_keys=True)+'\n').encode();atomic(folder/'build.json',encoded)
    if exact:atomic(folder/'gate.json',encoded)
    if accept:atomic(folder/'accepted.json',encoded)
    return report
