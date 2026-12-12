"""Bounded classic class envelope/name/SourceFile inspection, not JVM verification."""
from jvm_archive import safe_name


def class_info(data,*,allow_empty_source=False):
    position=0
    def take(n):
        nonlocal position
        if n<0 or position+n>len(data):raise ValueError('Truncated class envelope')
        raw=data[position:position+n];position+=n;return raw
    def number(n):return int.from_bytes(take(n),'big')
    if take(4)!=b'\xca\xfe\xba\xbe':raise ValueError('Missing class magic')
    minor=number(2);major=number(2)
    if not 45<=major<=50:raise ValueError('Unqualified class file version')
    count=number(2);pool={};index=1
    while index<count:
        tag=number(1)
        if tag==1:pool[index]=(tag,take(number(2)))
        elif tag in {7,8}:pool[index]=(tag,number(2))
        elif tag in {3,4,9,10,11,12}:take(4)
        elif tag in {5,6}:
            take(8);index+=1
            if index>=count:raise ValueError('Invalid wide constant slot')
        else:raise ValueError('Unqualified class constant')
        index+=1
    def text(i):
        if pool.get(i,(None,))[0]!=1:raise ValueError('Missing class metadata string')
        # ASCII metadata is a deliberate measured subset of modified UTF-8.
        try:return pool[i][1].decode('ascii')
        except UnicodeDecodeError as error:raise ValueError('Non-ASCII class metadata is unqualified') from error
    access=number(2);this=number(2);superclass=number(2)
    if pool.get(this,(None,))[0]!=7:raise ValueError('Missing class name')
    name=text(pool[this][1]);safe_name(name+'.class');take(2*number(2))
    def attributes():
        return [(text(number(2)),take(number(4))) for _ in range(number(2))]
    for _ in range(2):
        for _ in range(number(2)):take(6);attributes()
    source=None
    for key,value in attributes():
        if key=='SourceFile':
            if source is not None or len(value)!=2:raise ValueError('Ambiguous SourceFile attribute')
            source=text(int.from_bytes(value,'big'))
            if source=='' and allow_empty_source:continue
            if '/' in source or not source.endswith('.java'):raise ValueError('Unsafe SourceFile attribute')
            safe_name(source)
    if position!=len(data):raise ValueError('Trailing class bytes')
    return dict(name=name,major=major,minor=minor,source_file=source)
