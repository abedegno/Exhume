"""Typed passive SWF8 assets linked to unchanged freshly published AVM1 sections.

No original action bytes are stored in extracted layouts or asset objects. Code is
bound by exported symbol/timeline placement, never an old instruction digest.
"""
import hashlib,json,re,struct,zlib
from pathlib import Path
from swf8 import read_swf,tags as _tags

FORMAT='exhume-flash-avm1-layout-v1'
VISUAL_TAGS={2,6,8,10,11,13,20,21,22,32,33,35,36,48,62,73,75,83,88}
PASSIVE={0,1,9,24,28,43,56,69,78}
HEX64=re.compile(r'[0-9a-f]{64}\Z')

def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _keys(value, names):
    if not isinstance(value, dict) or set(value) != set(names.split()):
        raise ValueError('Unsupported skeleton fields or opaque literal data')


class _Bits:
    def __init__(self, data, pos):
        self.data, self.pos = data, pos * 8

    def take(self, n):
        if n < 0 or self.pos + n > len(self.data) * 8:
            raise ValueError('Truncated matrix/color data')
        value = 0
        for _ in range(n):
            value = value * 2 + ((self.data[self.pos // 8] >> (7 - self.pos % 8)) & 1)
            self.pos += 1
        return value

    def end(self):
        return (self.pos + 7) // 8


def _matrix_end(data, pos):
    bits = _Bits(data, pos)
    if bits.take(1):
        bits.take(bits.take(5) * 2)
    if bits.take(1):
        bits.take(bits.take(5) * 2)
    bits.take(bits.take(5) * 2)
    return bits.end()


def _color_end(data, pos):
    bits = _Bits(data, pos)
    add, multiply, width = bits.take(1), bits.take(1), bits.take(4)
    bits.take((add + multiply) * 4 * width)
    return bits.end()


def _placement_prefix_end(data):
    if len(data) < 3:
        raise ValueError('Truncated placement prefix')
    flags, pos = data[0], 3
    if flags & 2:
        pos += 2
    if flags & 4:
        pos = _matrix_end(data, pos)
    if flags & 8:
        pos = _color_end(data, pos)
    if flags & 16:
        pos += 2
    if flags & 32:
        try:
            pos = data.index(0, pos) + 1
        except ValueError as exc:
            raise ValueError('Truncated placement name') from exc
    if flags & 64:
        pos += 2
    if pos > len(data):
        raise ValueError('Truncated placement prefix')
    return pos


def _button_prefix_end(data):
    if len(data) < 6 or data[2] & ~1:
        raise ValueError('Invalid button prefix')
    pos = 5
    while True:
        if pos >= len(data):
            raise ValueError('Truncated button prefix')
        flags = data[pos]
        pos += 1
        if not flags:
            return pos
        if flags & ~15:
            raise ValueError('Unsupported button filter/blend prefix')
        pos += 4  # Character ID and depth, neither is an instruction.
        pos = _matrix_end(data, pos)
        pos = _color_end(data, pos)


def _clip_actions_valid(data):
    if len(data) < 10 or data[:2] != b'\0\0':
        raise ValueError('Malformed clip-action tail')
    pos = 6  # Reserved UI16 and SWF8 AllEventFlags UI32.
    while True:
        if pos + 4 > len(data):
            raise ValueError('Truncated clip-action event flags')
        flags = int.from_bytes(data[pos:pos + 4], 'little')
        pos += 4
        if not flags:
            if pos != len(data):
                raise ValueError('Trailing clip-action bytes')
            return
        if pos + 4 > len(data):
            raise ValueError('Truncated clip-action size')
        size = int.from_bytes(data[pos:pos + 4], 'little')
        pos += 4 + size
        if pos > len(data):
            raise ValueError('Truncated clip-action instructions')


def _passive_valid(code, data):
    if code == 26:
        end = _placement_prefix_end(data)
        if data[0] & 128 or end != len(data):
            raise ValueError('Executable or trailing bytes in passive placement')
    elif code not in PASSIVE:
        raise ValueError(f'Unsupported literal/passive tag {code}')
    elif code in (0, 1) and data:
        raise ValueError('Nonempty End/ShowFrame data')
    elif code == 9 and len(data) != 3:
        raise ValueError('Invalid background color')
    elif code == 28 and len(data) != 2:
        raise ValueError('Invalid removal metadata')
    elif code == 69 and (len(data) != 4 or int.from_bytes(data, 'little') & 8):
        raise ValueError('Unsupported ActionScript3 file attributes')


def _slot(kind, data):
    return dict(kind=kind, sha256=_sha(data), bytes=len(data))


def _scan(tags, visit_code, assets=None, depth=0, path='root'):
    if depth > 64:
        raise ValueError('Excessive nested sprite depth')
    nodes = []
    for index, (code, body, encoded, long) in enumerate(tags):
        locator = f'{path}/{index}:{code}'
        if code in VISUAL_TAGS:
            if assets is None:
                continue  # Publisher visual output is deliberately not reused.
            digest = _sha(encoded)
            if digest not in assets:
                raise ValueError('Original visual record missing from pinned catalogue')
            nodes.append(dict(kind='asset', sha256=digest))
        elif code in (12, 59):
            association = None
            data = body
            if code == 59:
                if len(body) < 2:
                    raise ValueError('Truncated initializer association')
                association = int.from_bytes(body[:2], 'little')
                data = body[2:]
            kind = 'action' if code == 12 else 'init_action'
            visit_code(kind, data, locator)
            node = dict(kind=kind, long=long, slot=_slot(kind, data))
            if code == 59:
                node['association_id'] = association
            node['publisher_section']=locator
            nodes.append(node)
        elif code == 39:
            if len(body) < 4:
                raise ValueError('Truncated sprite container')
            sid, frames = struct.unpack_from('<HH', body)
            children = _scan(_tags(body, 4), visit_code, assets, depth + 1, locator)
            nodes.append(dict(kind='sprite', long=long, character_id=sid,
                              frames=frames, tags=children))
        elif code == 34:
            end = _button_prefix_end(body)
            offset = int.from_bytes(body[3:5], 'little')
            tail = body[end:]
            if (offset == 0 and tail) or (offset != 0 and offset != end - 3):
                raise ValueError('Malformed button action offset/prefix')
            if bool(offset) != bool(tail):
                raise ValueError('Missing button action tail')
            slot = None
            if tail:
                visit_code('button_actions', tail, locator)
                slot = _slot('button_actions', tail)
            nodes.append(dict(kind='button', long=long, prefix_hex=body[:end].hex(), slot=slot,publisher_section=locator))
        elif code == 26 and body and body[0] & 128:
            end = _placement_prefix_end(body)
            tail = body[end:]
            _clip_actions_valid(tail)
            visit_code('clip_actions', tail, locator)
            nodes.append(dict(kind='clip', long=long, prefix_hex=body[:end].hex(),
                              slot=_slot('clip_actions', tail),publisher_section=locator))
        else:
            _passive_valid(code, body)
            nodes.append(dict(kind='data', code=code, long=long, data_hex=body.hex()))
    return nodes


def _emit_tag(code, data, long):
    if type(long) is not bool:
        raise ValueError('Invalid tag envelope selector')
    long=long or len(data)>=63
    return (struct.pack('<HI', code << 6 | 63, len(data)) if long else
            struct.pack('<H', code << 6 | len(data))) + data


def code_bindings(nodes):
    """Identify code by linkage symbol, timeline/frame and placement, never bytes.

    Anonymous code-bearing symbols use explicit authoring order. Adding/removing
    such symbols requires updating the layout; exact binding closure rejects drift.
    """
    symbols={}
    def exports(items):
        for n in items:
            if n['kind']=='data' and n['code']==56:
                data=bytes.fromhex(n['data_hex']);pos=2
                if len(data)<2:raise ValueError('Truncated export table')
                for _ in range(int.from_bytes(data[:2],'little')):
                    if pos+2>len(data):raise ValueError('Truncated export identifier')
                    identifier=int.from_bytes(data[pos:pos+2],'little');pos+=2;end=data.index(0,pos)
                    name=data[pos:end].decode('utf-8');pos=end+1
                    if identifier in symbols and symbols[identifier]!=name:raise ValueError('Ambiguous export identifier')
                    if any(i!=identifier and v==name for i,v in symbols.items()):raise ValueError('Ambiguous export name')
                    symbols[identifier]=name
                if pos!=len(data):raise ValueError('Trailing export data')
            if n['kind']=='sprite':exports(n['tags'])
    exports(nodes);result={};anonymous=[0,0,0]
    def has_code(items):return any(n['kind'] in {'action','init_action','clip'} or n['kind']=='button' and n['slot'] or n['kind']=='sprite' and has_code(n['tags']) for n in items)
    def walk(items,owner='root'):
        frame=1;ordinals={}
        for n in items:
            kind=n['kind'];key=None
            if kind=='sprite':
                if has_code(n['tags']):
                    name=symbols.get(n['character_id'])
                    if name is None:anonymous[0]+=1;name='anonymous-sprite-'+str(anonymous[0])
                    walk(n['tags'],'sprite:'+name)
            elif kind=='init_action':
                name=symbols.get(n['association_id'])
                if name is None:anonymous[1]+=1;name='anonymous-initializer-'+str(anonymous[1])
                key='initializer:'+name
            elif kind=='action':
                label='action:'+owner+':frame:'+str(frame);ordinal=ordinals.get(label,0);ordinals[label]=ordinal+1;key=label+':'+str(ordinal)
            elif kind=='clip':
                depth=int.from_bytes(bytes.fromhex(n['prefix_hex'])[1:3],'little');label='clip:'+owner+':frame:'+str(frame)+':depth:'+str(depth)
                ordinal=ordinals.get(label,0);ordinals[label]=ordinal+1;key=label+':'+str(ordinal)
            elif kind=='button' and n['slot']:
                identifier=int.from_bytes(bytes.fromhex(n['prefix_hex'])[:2],'little');name=symbols.get(identifier)
                if name is None:anonymous[2]+=1;name='anonymous-button-'+str(anonymous[2])
                key='button:'+name
            if key is not None:
                if key in result:raise ValueError('Ambiguous native code binding: '+key)
                result[key]=n
            if kind=='data' and n['code']==1:frame+=1
    walk(nodes);return result



def _walk(nodes):
    for node in nodes:
        yield node
        if node['kind']=='sprite':yield from _walk(node['tags'])


def extract(reference, directory):
    """One-time migration of user-supplied passive data and structural bindings."""
    swf=read_swf(reference);directory=Path(directory)
    if directory.exists() or directory.is_symlink():raise ValueError('Asset destination must be fresh')
    blobs={}
    def visuals(records):
        for code,body,encoded,long in records:
            if code in VISUAL_TAGS:
                if len(body)<2:raise ValueError('Truncated primitive visual asset')
                blobs[_sha(encoded)]=encoded
            elif code==39:
                if len(body)<4:raise ValueError('Truncated sprite')
                visuals(_tags(body,4))
    visuals(swf['tags'])
    nodes=_scan(swf['tags'],lambda *args:None,blobs)
    for binding,node in code_bindings(nodes).items():
        node['slot']={'kind':node['slot']['kind'],'binding':binding}
    for node in _walk(nodes):node.pop('publisher_section',None)
    level=None
    if swf['compression']=='CWS':
        body=swf['uncompressed'][8:]
        level=next((n for n in range(10) if zlib.compress(body,n)==reference[8:]),None)
        if level is None:raise ValueError('CWS compression not reproducible with supported zlib levels')
    layout=dict(format=FORMAT,version=8,compression=swf['compression'],compression_level=level,
                frame_header_hex=swf['frame_header'].hex(),tags=nodes)
    directory.mkdir(parents=True)
    for digest,raw in blobs.items():(directory/(digest+'.swftag')).write_bytes(raw)
    return layout


def _assets(layout,directory):
    wanted=set()
    for node in _walk(layout['tags']):
        if node['kind']=='asset':
            _keys(node,'kind sha256');digest=node['sha256']
            if not isinstance(digest,str) or not HEX64.fullmatch(digest):raise ValueError('Invalid asset path binding')
            wanted.add(digest)
    directory=Path(directory)
    if directory.is_symlink() or not directory.is_dir():raise ValueError('Missing or linked asset directory')
    actual={p.name for p in directory.iterdir()}
    if actual!={d+'.swftag' for d in wanted}:raise ValueError('Passive asset inventory differs')
    result={}
    for digest in wanted:
        path=directory/(digest+'.swftag')
        if path.is_symlink() or not path.is_file():raise ValueError('Nonregular passive asset')
        raw=path.read_bytes()
        if _sha(raw)!=digest:raise ValueError('Passive asset changed')
        # A single primitive record cannot be an action or mixed container.
        if len(raw)<2:raise ValueError('Truncated primitive record')
        packed=int.from_bytes(raw[:2],'little');code,size=packed>>6,packed&63;start=2
        if size==63:
            if len(raw)<6:raise ValueError('Truncated primitive header')
            size=int.from_bytes(raw[2:6],'little');start=6
        if code not in VISUAL_TAGS or start+size!=len(raw) or size<2:raise ValueError('Invalid primitive record')
        result[digest]=raw
    return result


def compose(layout,directory,published):
    """Link typed assets with every unchanged publisher action, retaining no old code."""
    _keys(layout,'format version compression compression_level frame_header_hex tags')
    if layout['format']!=FORMAT or layout['version']!=8:raise ValueError('Unsupported layout format')
    assets=_assets(layout,directory);swf=read_swf(published);fields={}
    def collect(kind,data,locator):fields[locator]=(kind,data)
    nodes=_scan(swf['tags'],collect)
    pool={}
    for binding,node in code_bindings(nodes).items():
        kind,data=fields[node['publisher_section']];pool[(kind,binding)]=(data,node['publisher_section'])
    required=set()
    for binding,node in code_bindings(layout['tags']).items():
        _keys(node['slot'],'kind binding')
        if node['slot']['binding']!=binding:raise ValueError('Layout action binding does not match its symbol/timeline')
        required.add((node['slot']['kind'],binding))
    if set(pool)!=required:raise ValueError('Publisher/layout action bindings differ; update authoring layout')
    proof=[]
    def resolve(slot,kind,locator):
        _keys(slot,'kind binding')
        if slot['kind']!=kind:raise ValueError('Wrong action binding kind')
        data,origin=pool[(kind,slot['binding'])]
        proof.append(dict(target_section=locator,publisher_section=origin,binding=slot['binding'],
                          kind=kind,sha256=_sha(data),bytes=len(data)))
        return data
    def render(nodes,path='root',depth=0):
        if depth>64:raise ValueError('Excessive sprite depth')
        records=[]
        for index,node in enumerate(nodes):
            kind=node.get('kind');code={'action':12,'init_action':59,'sprite':39,'button':34,'clip':26}.get(kind,node.get('code'))
            locator=f'{path}/{index}:{code}'
            if kind=='asset':records.append(assets[node['sha256']]);continue
            long=node.get('long')
            if kind=='data':
                _keys(node,'kind code long data_hex');data=bytes.fromhex(node['data_hex']);_passive_valid(code,data)
            elif kind in {'action','init_action'}:
                _keys(node,'kind long slot'+(' association_id' if kind=='init_action' else ''))
                data=resolve(node['slot'],kind,locator)
                if kind=='init_action':data=struct.pack('<H',node['association_id'])+data
            elif kind=='sprite':
                _keys(node,'kind long character_id frames tags')
                data=struct.pack('<HH',node['character_id'],node['frames'])+render(node['tags'],locator,depth+1)
            elif kind in {'button','clip'}:
                _keys(node,'kind long prefix_hex slot');prefix=bytes.fromhex(node['prefix_hex'])
                if kind=='button':
                    if _button_prefix_end(prefix)!=len(prefix):raise ValueError('Executable/trailing button prefix')
                    offset=len(prefix)-3 if node['slot'] is not None else 0
                    if int.from_bytes(prefix[3:5],'little')!=offset:raise ValueError('Button action offset differs')
                    data=prefix+(resolve(node['slot'],'button_actions',locator) if node['slot'] else b'')
                else:
                    if not prefix or not prefix[0]&128 or _placement_prefix_end(prefix)!=len(prefix):raise ValueError('Invalid clip prefix')
                    tail=resolve(node['slot'],'clip_actions',locator);_clip_actions_valid(tail);data=prefix+tail
            else:raise ValueError('Unsupported literal/mixed node')
            records.append(_emit_tag(code,data,long))
        stream=b''.join(records);list(_tags(stream));return stream
    header=bytes.fromhex(layout['frame_header_hex'])
    if not header or len(header)!=(5+4*(header[0]>>3)+7)//8+4:raise ValueError('Invalid frame geometry')
    body=header+render(layout['tags'])
    if layout['compression']=='CWS':
        level=layout['compression_level']
        if type(level) is not int or not 0<=level<=9:raise ValueError('Invalid compression level')
        encoded=zlib.compress(body,level)
    elif layout['compression']=='FWS' and layout['compression_level'] is None:encoded=body
    else:raise ValueError('Unsupported compression recipe')
    output=layout['compression'].encode()+b'\x08'+struct.pack('<I',len(body)+8)+encoded
    actual=[];_scan(read_swf(output)['tags'],lambda kind,data,where:actual.append((kind,data,where)))
    if len(actual)!=len(proof):raise ValueError('Composed action coverage differs')
    for (kind,data,where),row in zip(actual,proof):
        if kind!=row['kind'] or where!=row['target_section'] or data!=fields[row['publisher_section']][1]:
            raise ValueError('Publisher action changed during composition')
    return output,dict(all_code_from_publisher_output=True,publisher_sha256=_sha(published),
                       output_sha256=_sha(output),code_fields=proof)
