"""Bounded SWF8 FWS/CWS envelope reader; not an ActionScript verifier or renderer."""
import struct
import zlib

MAX_BYTES=128*1024*1024


def read_swf(data: bytes) -> dict:
    if len(data)<9 or data[:3] not in (b'FWS',b'CWS') or data[3]!=8:
        raise ValueError('Only SWF8 FWS/CWS is supported')
    declared=struct.unpack_from('<I',data,4)[0]
    if not 9<=declared<=MAX_BYTES:raise ValueError('SWF declared size outside supported bound')
    if data[:3]==b'CWS':
        decoder=zlib.decompressobj()
        try:body=decoder.decompress(data[8:],declared-8+1)
        except zlib.error as error:raise ValueError('Malformed CWS compression') from error
        if len(body)!=declared-8 or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise ValueError('CWS length, end or trailing data differs')
    else:body=data[8:]
    if len(body)!=declared-8:raise ValueError('SWF length differs')
    rect=(5+4*(body[0]>>3)+7)//8;offset=rect+4
    if offset>len(body):raise ValueError('Truncated SWF frame header')
    records=list(tags(body,offset))
    return dict(version=8,compression=data[:3].decode(),frame_header=body[:offset],
                uncompressed=b'FWS'+data[3:8]+body,tags=records)


def tags(data, pos=0):
    while pos<len(data):
        start=pos
        if pos+2>len(data):raise ValueError('Truncated tag header')
        packed=int.from_bytes(data[pos:pos+2],'little');pos+=2
        code,size=packed>>6,packed&63;long=size==63
        if long:
            if pos+4>len(data):raise ValueError('Truncated long tag header')
            size=int.from_bytes(data[pos:pos+4],'little');pos+=4
        end=pos+size
        if end>len(data):raise ValueError('Truncated tag body')
        yield code,data[pos:end],data[start:end],long
        pos=end
        if code==0:
            if size or pos!=len(data):raise ValueError('Malformed End or trailing tags')
            return
    raise ValueError('Missing End tag')
