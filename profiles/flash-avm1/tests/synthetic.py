"""Original small packet fixtures, not extracted application or vendor data."""
import struct
import zlib

HEADER = b'\x08\0\0\x18\x01\0'


def tag(code, data=b'', long=False):
    return (struct.pack('<HI', code << 6 | 63, len(data)) if long or len(data)>=63
            else struct.pack('<H', code << 6 | len(data))) + data


def movie(records, compression='FWS'):
    body=HEADER+b''.join(records)+tag(0)
    return compression.encode()+b'\x08'+struct.pack('<I',len(body)+8)+(zlib.compress(body,6) if compression=='CWS' else body)


def action(value='original'):
    data=b'\0'+value.encode()+b'\0'
    return b'\x96'+struct.pack('<H',len(data))+data+b'\x00'


def sprite(identifier, records):
    return tag(39,struct.pack('<HH',identifier,1)+b''.join(records)+tag(0))


def exports(names):
    return tag(56,struct.pack('<H',len(names))+b''.join(struct.pack('<H',i)+name.encode()+b'\0' for i,name in names))


def sample(value='original', second='original', ids=(7,8), compression='FWS'):
    # DefineShape's opaque primitive body is deliberately not a renderer fixture.
    return movie([tag(2,b'\x01\0PRIMITIVE'),exports([(ids[0],'First'),(ids[1],'Second')]),
                  sprite(ids[0],[tag(12,action(value)),tag(1)]),
                  sprite(ids[1],[tag(12,action(second)),tag(1)]),tag(1)],compression)
