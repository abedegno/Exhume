"""Candidate-only native line reconstruction; fresh raw compilation is the gate."""
import argparse
from pathlib import Path
import re
from jvm_lex import tokenize,probe_source,project
from jvm_for import probe_source as for_probe


def methods(text):
    result = {}
    current = None
    in_body = False
    for line in text.splitlines():
        if line == '{':
            in_body = True
            continue
        if line == '}':
            break
        if not in_body:
            continue
        if re.match(r'^  \S', line) and (re.search(r'\(.*\).*;$', line) or line.strip() == 'static {};'):
            current = line.strip()
            result[current] = {'code': [], 'lines': {}}
        elif current:
            if re.match(r'^\s+(?:-?\d+|default):\s+\S+', line):
                head, sep, comment = line.strip().partition(' //')
                # javap aligns comments using the original pool-index width.
                # Ignore that presentation padding, preserving literal/member text.
                result[current]['code'].append(re.sub(r'#\d+', '#', head).rstrip() + sep + comment)
            match = re.match(r'^\s+line (\d+): (\d+)$', line)
            if match:
                result[current]['lines'][int(match[2])] = int(match[1])
    return result



def reports(texts):
    """Combine every class emitted by one SourceFile without aliasing constructors."""
    result={};seen=set()
    if not texts:raise ValueError('No native class reports')
    for text in texts:
        names=re.findall(r'^\s+this_class:\s+#\d+\s+// (\S+)',text,re.M)
        if len(names)!=1 or names[0] in seen:raise ValueError('Ambiguous native class reports')
        seen.add(names[0]);records=methods(text)
        if not records:raise ValueError('Missing native method records')
        for name,record in records.items():result[names[0]+':'+name]=record
    return result


def cli(argv):
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    probe=sub.add_parser('probe');probe.add_argument('source',type=Path);probe.add_argument('--for-headers',action='store_true')
    projection=sub.add_parser('project');projection.add_argument('source',type=Path);projection.add_argument('--original',type=Path,action='append',required=True);projection.add_argument('--probe',type=Path,action='append',required=True)
    for child in [probe,projection]:child.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    source=args.source.read_text(encoding='utf-8')
    if args.command=='probe':result=(for_probe if args.for_headers else probe_source)(source)
    else:
        original=reports([p.read_text() for p in args.original]);rebuilt=reports([p.read_text() for p in args.probe])
        if not original or not rebuilt:raise ValueError('Expected javap report for one class')
        result,_=project(source,original,rebuilt)
    with args.output.open('x',encoding='utf-8') as output:output.write(result)
    return 0


if __name__=='__main__':
    import sys
    try:sys.exit(cli(sys.argv[1:]))
    except (ValueError,OSError) as error:sys.exit(str(error))
