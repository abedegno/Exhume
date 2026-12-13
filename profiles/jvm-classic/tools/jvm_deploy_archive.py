"""Explicit fresh deployment members and bounded metadata-only ownership templates."""
import json,os,tempfile
from pathlib import Path
import jvm_archive as archive

FORMAT='exhume-jvm-graph-v1'
TYPES={'jar','war','ear'}


def compiled(name):return name.lower().endswith(('.class','.jar','.war','.ear'))


def compose_node(layout,resources,members):
    names=[archive.safe_name(e['name'],nested=True) for e in layout['entries']]
    if len(names)!=len(set(names)):raise ValueError('Duplicate deployment entries')
    resource_data=archive.files(resources)
    if any(compiled(n) for n in resource_data):raise ValueError('Compiled members require explicit graph producers')
    for name,data in members.items():
        archive.safe_name(name,nested=True)
        if name.endswith('/') or not isinstance(data,bytes):raise ValueError('Invalid graph-produced member')
    if set(resource_data)&set(members):raise ValueError('Resource/member ownership overlap')
    if set(resource_data)|set(members)!={n for n in names if not n.endswith('/')}:raise ValueError('Deployment member inventory differs')
    if any(compiled(n) and n not in members for n in names):raise ValueError('Missing compiled member producer')
    payloads={**resource_data,**members,**{n:b'' for n in names if n.endswith('/')}}
    return archive._encode(layout,payloads,nested=True)


def extract_tree(data,destination,kind):
    if kind not in TYPES:raise ValueError('Unsupported deployment type')
    destination=Path(destination)
    if destination.exists() or destination.is_symlink():raise ValueError('Extraction destination must be fresh')
    nodes={};contents={};budget=0
    def visit(raw,kind,depth):
        nonlocal budget
        if depth>8 or len(nodes)>=64:raise ValueError('Deployment extraction depth/node limit')
        layout,payloads=archive.read(raw,nested=True)
        budget+=sum(map(len,payloads.values()))
        if budget>128*1024*1024:raise ValueError('Deployment extraction aggregate size limit')
        key='n'+str(len(nodes));members={}
        nodes[key]=dict(kind='archive',type=kind,layout='nodes/'+key+'/layout.json',resources='nodes/'+key+'/resources',members=members)
        contents[key]=(layout,{})
        for name,payload in payloads.items():
            if name.endswith('/'):continue
            suffix=name.rsplit('.',1)[-1].lower()
            if suffix in TYPES:members[name]={'node':visit(payload,suffix,depth+1)}
            elif name.lower().endswith('.class'):members[name]={'node':'ASSIGN_SOURCE_NODE','entry':name}
            else:contents[key][1][name]=payload
        return key
    target=visit(data,kind,1);graph=dict(format=FORMAT,target=target,nodes=nodes)
    destination.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='exhume-extract-',dir=destination.parent) as td:
        stage=Path(td)/'project';stage.mkdir()
        for key,(layout,resources) in contents.items():
            node=stage/'nodes'/key;node.mkdir(parents=True);(node/'resources').mkdir()
            (node/'layout.json').write_text(json.dumps(layout,indent=2)+'\n')
            for name,payload in resources.items():
                path=node/'resources'/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(payload)
        (stage/'graph.json').write_text(json.dumps(graph,indent=2)+'\n');os.rename(stage,destination)
    return graph
