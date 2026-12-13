"""Classic JAR metadata recipes and raw identity; no reference payload fallback."""
import hashlib
import io
import json
from pathlib import Path,PurePosixPath
import stat
import struct
import tempfile
import zipfile
from locked_zip import write_locked_zip

FORMAT='exhume-classic-jar-v1'
MAX_BYTES=64*1024*1024
FIELDS={'name','date_time','compress_type','flag_bits','create_system','create_version',
        'extract_version','external_attr','internal_attr','extra','comment'}


def sha(data):return hashlib.sha256(data).hexdigest()


def safe_name(name,*,nested=False):
    if not isinstance(name,str) or not name or any(c in name for c in ['\\',':','\0']):raise ValueError('Unsafe JAR member')
    if PurePosixPath(name).is_absolute() or any(p in {'','.','..'} for p in name.removesuffix('/').split('/')):raise ValueError('Unsafe JAR member')
    upper=name.upper()
    if upper.endswith('.ZIP') or (not nested and upper.endswith(('.JAR','.WAR','.EAR'))) or (upper.startswith('META-INF/') and upper.endswith(('.SF','.RSA','.DSA','.EC'))):raise ValueError('Nested/signed archives are outside this profile')
    return name


def files(root):
    root=Path(root)
    if root.is_symlink() or not root.is_dir():raise ValueError('Expected regular resource/class directory')
    result={}
    for path in root.rglob('*'):
        if path.is_symlink():raise ValueError('Linked input')
        if path.is_file():result[safe_name(path.relative_to(root).as_posix())]=path.read_bytes()
        elif not path.is_dir():raise ValueError('Special input')
    return result


def _encode(layout,payloads,*,nested=False):
    if set(layout)!={'format','entries','local_order','comment','compression_level'} or layout['format']!=FORMAT:raise ValueError('Unsupported JAR recipe')
    entries=layout['entries']
    if not isinstance(entries,list) or not entries:raise ValueError('Empty JAR recipe')
    for row in entries:
        if set(row)!=FIELDS:raise ValueError('Unknown JAR metadata')
        safe_name(row['name'],nested=nested)
        mode=(row['external_attr']>>16)&0xffff
        if mode and stat.S_IFMT(mode) not in {0,stat.S_IFREG,stat.S_IFDIR}:raise ValueError('Special/linked ZIP member')
        if row['extract_version']>20 or row['create_version']>20:raise ValueError('Unqualified ZIP feature version')
        if row['name'].endswith('/') and payloads.get(row['name'])!=b'':raise ValueError('Directory member contains payload')
    if sum(map(len,payloads.values()))>MAX_BYTES:raise ValueError('JAR payload size limit')
    with tempfile.TemporaryDirectory(prefix='exhume-jar-') as td:
        output=Path(td)/'fresh.jar'
        write_locked_zip(output,entries,payloads,comment=bytes.fromhex(layout['comment']),
                         compression_level=layout['compression_level'],local_order=layout['local_order'])
        data=output.read_bytes()
    if len(data)>MAX_BYTES:raise ValueError('JAR encoded size limit')
    return data


def read(data,*,nested=False):
    if not isinstance(data,bytes) or len(data)>MAX_BYTES or not data.startswith(b'PK\x03\x04'):raise ValueError('Unsupported JAR envelope')
    # Classic EOCD must end at EOF. ZIP64, suffixes and split archives are excluded.
    end=data.rfind(b'PK\x05\x06')
    if end<0 or len(data)-end<22:raise ValueError('Missing ZIP end record')
    disk,start,count_disk,count,size,offset,comment=struct.unpack_from('<4H2IH',data,end+4)
    if disk or start or count_disk!=count or count==65535 or size==0xffffffff or offset==0xffffffff or end+22+comment!=len(data) or offset+size!=end:raise ValueError('Unsupported ZIP end record')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos=archive.infolist();names=[safe_name(i.filename,nested=nested) for i in infos]
            if len(names)!=len(set(names)) or len(names)!=count or not names:raise ValueError('Ambiguous ZIP inventory')
            if sum(i.file_size for i in infos)>MAX_BYTES:raise ValueError('Expanded JAR size limit')
            entries=[];payloads={}
            for i in infos:
                if i.compress_type not in {0,8} or i.flag_bits&~0x808:raise ValueError('Unsupported ZIP compression/flags')
                if i.file_size>MAX_BYTES or i.compress_size>MAX_BYTES:raise ValueError('ZIP member size limit')
                row={field:getattr(i,field) for field in FIELDS-{'name'}}
                row.update(name=i.filename,date_time=list(i.date_time),extra=i.extra.hex(),comment=i.comment.hex())
                entries.append(row);payloads[i.filename]=archive.read(i)
            layout=dict(format=FORMAT,entries=entries,local_order=[i.filename for i in sorted(infos,key=lambda i:i.header_offset)],comment=archive.comment.hex(),compression_level=6)
    except (zipfile.BadZipFile,RuntimeError,NotImplementedError) as error:raise ValueError('Invalid classic JAR: '+str(error)) from error
    for level in [6,0,1,2,3,4,5,7,8,9]:
        layout['compression_level']=level
        if _encode(layout,payloads,nested=nested)==data:return layout,payloads
    raise ValueError('JAR envelope/compression is not reproducible with supported recipe')


def extract(data,resources):
    layout,payloads=read(data);resources=Path(resources)
    if resources.exists() or resources.is_symlink():raise ValueError('Extraction directory must be fresh')
    resources.mkdir(parents=True)
    for name,raw in payloads.items():
        if name.endswith(('.class','/')):continue
        path=resources/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
    return layout


def compose(layout,resources,classes):
    names=[safe_name(e['name']) for e in layout['entries']]
    expected={n for n in names if n.endswith('.class')}
    if set(classes)!=expected:raise ValueError('Fresh class inventory differs')
    data=files(resources)
    if set(data)!={n for n in names if not n.endswith(('.class','/'))}:raise ValueError('Resource inventory differs')
    data.update(classes);data.update({n:b'' for n in names if n.endswith('/')})
    return _encode(layout,data)


def compare_classes(expected,actual):
    differences={}
    for name in sorted(set(expected)&set(actual)):
        old,new=expected[name],actual[name]
        position=next((i for i,(a,b) in enumerate(zip(old,new)) if a!=b),None)
        if position is None and len(old)!=len(new):position=min(len(old),len(new))
        differences[name]=dict(equal=old==new,first_difference=position,expected_sha256=sha(old),actual_sha256=sha(new))
    missing=sorted(set(expected)-set(actual));extra=sorted(set(actual)-set(expected))
    return dict(equal=not missing and not extra and all(v['equal'] for v in differences.values()),missing=missing,unexpected=extra,files=differences)
