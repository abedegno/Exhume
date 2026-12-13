"""Declared unchanged historical tools over fresh classes; no payload editing."""
import io,json,os,re,shutil,zipfile
from pathlib import Path
import xml.etree.ElementTree as ET
from jvm_archive import files,safe_name,MAX_BYTES
from jvm_class import class_info
from jvm_io import local,regular,verify_pin,pin_path,sha,tree


def _names(values):
    if not isinstance(values,list) or not all(isinstance(n,str) for n in values) or len(set(values))!=len(values):raise ValueError('Declare unique class ownership names')
    for name in values:
        safe_name(name)
        if not name.endswith('.class'):raise ValueError('Ownership requires class names')
    return set(values)


def _prefixes(prefixes):
    if not isinstance(prefixes,list) or not prefixes:raise ValueError('Declare relocation prefixes')
    for row in prefixes:
        if not isinstance(row,dict) or set(row)!={'from','to'}:raise ValueError('Unknown relocation rule')
        for prefix in row.values():
            if not isinstance(prefix,str) or not re.fullmatch(r'(?:[A-Za-z_$][A-Za-z0-9_$]*/)+',prefix):raise ValueError('Unsafe relocation prefix')
    for side in ['from','to']:
        values=[row[side] for row in prefixes]
        if any(a.startswith(b) or b.startswith(a) for i,a in enumerate(values) for b in values[i+1:]):raise ValueError('Overlapping relocation prefixes')


def mapping(names,prefixes):
    _prefixes(prefixes);_names(list(names));result={}
    for name in names:
        matches=[p for p in prefixes if name.startswith(p['from'])]
        if len(matches)!=1:raise ValueError('Class must match exactly one relocation prefix')
        row=matches[0];result[name]=row['to']+name[len(row['from']):]
    if len(set(result.values()))!=len(result):raise ValueError('Relocation collision')
    return result


def definition_bytes(root,name):
    raw=regular(local(root,name))
    if len(raw)>1024*1024:raise ValueError('Binding definition size limit')
    try:text=raw.decode('utf-8-sig')
    except UnicodeDecodeError as error:raise ValueError('Binding definition must be UTF8') from error
    encoding=re.search(r'<\?xml\b[^>]*\bencoding\s*=\s*[\'"]([^\'"]+)',text,re.I)
    if encoding and encoding[1].lower() not in {'utf-8','utf8'}:raise ValueError('Binding definition must declare UTF8')
    if re.search(r'<!\s*(DOCTYPE|ENTITY)\b',text,re.I):raise ValueError('External/entity definitions unsupported')
    try:document=ET.fromstring(text)
    except ET.ParseError as error:raise ValueError('Invalid binding XML') from error
    if document.tag.rsplit('}',1)[-1]!='binding' or any(e.tag.rsplit('}',1)[-1]=='include' for e in document.iter()):raise ValueError('Expected standalone binding without includes')
    return raw


def declarations(root,steps):
    if not isinstance(steps,list) or not 1<=len(steps)<=8:raise ValueError('Declare one to eight historical steps')
    pins=[];inputs=[]
    for step in steps:
        if not isinstance(step,dict):raise ValueError('Invalid historical step')
        common={'kind','java','runtime','classpath'}
        if step.get('kind')=='relocate':
            if set(step)!=common|{'tool','prefixes'}:raise ValueError('Unknown relocation fields')
            _prefixes(step['prefixes']);tools=[step['tool']]
        elif step.get('kind')=='jibx':
            if set(step)!=common|{'tools','definition','modified','generated'}:raise ValueError('Unknown binding fields')
            modified=_names(step['modified']);generated=_names(step['generated'])
            if modified&generated:raise ValueError('Overlapping binding ownership')
            if not isinstance(step['tools'],list) or not step['tools']:raise ValueError('Declare binding tool JARs')
            tools=step['tools'];definition_bytes(root,step['definition']);inputs.append(local(root,step['definition']))
        else:raise ValueError('Unknown historical step kind')
        if not isinstance(step['runtime'],list) or not isinstance(step['classpath'],list):raise ValueError('Declare runtime/classpath pins')
        rows=[step['java'],*step['runtime'],*step['classpath'],*tools]
        for row in rows:pin_path(row)
        pins+=rows
    return pins,inputs


def paths_only(root,steps):
    """Best-effort protection of declared inputs even when validation fails."""
    result=[]
    if not isinstance(steps,list):return result
    for step in steps:
        if not isinstance(step,dict):continue
        try:result.append(local(root,step['definition']))
        except (KeyError,TypeError,ValueError):pass
        rows=[step.get('java'),step.get('tool')]
        for key in ['runtime','classpath','tools']:
            values=step.get(key)
            rows+=values if isinstance(values,list) else [values]
        for row in rows:
            # Validation may reject extra/misspelled fields; still protect the
            # plainly declared path before writing attempt bookkeeping.
            if isinstance(row,dict) and isinstance(row.get('path'),str):
                path=Path(row['path'])
                if path.is_absolute():result.append(path.resolve())
    return result


def _classes(directory):
    result=files(directory)
    if not result or sum(map(len,result.values()))>MAX_BYTES:raise ValueError('Empty/oversized historical class tree')
    for name,data in result.items():
        if not name.endswith('.class') or class_info(data,allow_empty_source=True)['name']+'.class'!=name:raise ValueError('Historical class internal name/path differs')
    return result


def _archive(path):
    raw=regular(path)
    if len(raw)>MAX_BYTES:raise ValueError('Historical archive size limit')
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            infos=archive.infolist();names=[safe_name(i.filename) for i in infos]
            if len(names)!=len(set(names)) or any(not n.endswith('.class') for n in names) or sum(i.file_size for i in infos)>MAX_BYTES:raise ValueError('Historical archive inventory differs')
            return {i.filename:archive.read(i) for i in infos}
    except (zipfile.BadZipFile,RuntimeError,NotImplementedError) as error:raise ValueError('Invalid historical class archive') from error


def _hashes(classes):return {n:sha(raw) for n,raw in sorted(classes.items())}


def apply(root,steps,before_dir,evidence_dir,environment,timeout,run):
    root=Path(root);evidence_dir=Path(evidence_dir)
    pins,inputs=declarations(root,steps)
    for row in pins:verify_pin(row)
    definitions={p:regular(p) for p in inputs}
    before=_classes(before_dir)
    if evidence_dir.exists() or evidence_dir.is_symlink():raise ValueError('Historical evidence must be fresh')
    evidence_dir.mkdir(parents=True);shutil.copytree(before_dir,evidence_dir/'compiler')
    preserved={evidence_dir/'compiler':before};artifacts={};records=[];current=before
    def check():
        if _classes(before_dir)!=before:raise ValueError('Original compiler output changed')
        if any(_classes(p)!=data for p,data in preserved.items()):raise ValueError('Prior historical evidence changed')
        if any(tree(p)!=snapshot for p,snapshot in artifacts.items()):raise ValueError('Prior historical artifacts changed')
        for p,raw in definitions.items():
            if regular(p)!=raw:raise ValueError('Binding definition changed')
        for row in pins:verify_pin(row)
    for index,step in enumerate(steps,1):
        check();directory=evidence_dir/(str(index).zfill(2)+'-'+step['kind']);directory.mkdir();output=directory/'classes'
        if step['kind']=='relocate':
            expected=mapping(current,step['prefixes']);rules=''.join('rule '+p['from'].replace('/','.')+'** '+p['to'].replace('/','.')+'@1\n' for p in step['prefixes'])
            (directory/'rules.txt').write_text(rules)
            with zipfile.ZipFile(directory/'input.jar','w') as archive:
                for name,data in sorted(current.items()):archive.writestr(zipfile.ZipInfo(name,(1980,1,1,0,0,0)),data)
            command=[str(verify_pin(step['java'])),'-jar',str(verify_pin(step['tool'])),'process',str(directory/'rules.txt'),str(directory/'input.jar'),str(directory/'output.jar')]
            run(command,directory,environment,directory/'tool.log',timeout)
            if _archive(directory/'input.jar')!=current or regular(directory/'rules.txt')!=rules.encode():raise ValueError('Relocation input changed')
            after=_archive(directory/'output.jar')
            if set(after)!=set(expected.values()):raise ValueError('Relocation output inventory differs')
            output.mkdir()
            for name,data in after.items():
                path=output/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
            ownership=dict(mapping=expected)
        else:
            modified=_names(step['modified']);generated=_names(step['generated'])
            if not modified<=set(current) or generated&set(current):raise ValueError('Binding ownership differs from input classes')
            output.mkdir()
            for name,data in current.items():
                path=output/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
            definition=directory/'binding.xml';definition.write_bytes(definitions[local(root,step['definition'])])
            cp=[output,*[verify_pin(row) for row in step['classpath']],*[verify_pin(row) for row in step['tools']]]
            command=[str(verify_pin(step['java'])),'-cp',os.pathsep.join(map(str,cp)),'org.jibx.binding.Compile','-l',str(definition)]
            run(command,directory,environment,directory/'tool.log',timeout)
            if regular(definition)!=definitions[local(root,step['definition'])]:raise ValueError('Staged binding definition changed')
            after=_classes(output)
            if set(after)!=set(current)|generated or {n for n in current if after[n]!=current[n]}!=modified:raise ValueError('Binding modified/generated inventory differs')
            ownership=dict(modified=sorted(modified),generated=sorted(generated))
        after=_classes(output);check();preserved[output]=after
        records.append(dict(kind=step['kind'],configuration=json.loads(json.dumps(step)),command=command,before=_hashes(current),after=_hashes(after),**ownership))
        stage_files=tree(directory)
        if any(p.suffix=='.class' and not p.is_relative_to(output) for p in stage_files):raise ValueError('Undeclared class outside step output')
        artifacts[directory]=stage_files
        current=after
    check()
    return current,records


def verify_evidence(report):
    """Check retained artifact inventory/hashes, not adversarial attestation."""
    evidence=report.get('evidence')
    if evidence is None:return True
    root=Path(evidence['root']);actual={p.relative_to(root).as_posix():sha(raw) for p,raw in tree(root).items()}
    if actual!=evidence['files']:raise ValueError('Retained historical evidence differs')
    return True
