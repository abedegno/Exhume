"""Flash8/AVM1 whole-movie publication and passive asset migration CLI."""
import argparse
import json
from pathlib import Path
import sys
import subprocess
from assets import extract,_scan
from swf8 import read_swf
from project import build


def main(cfg,args,mode='gate'):
    parser=argparse.ArgumentParser(prog='Flash8/AVM1 '+mode,description=__doc__)
    parser.add_argument('--all',action='store_true',help='whole declared movie (no per-function matcher)')
    parser.parse_args(args)
    try:
        report=build(cfg,exact=mode in {'gate','match','verify','merge'},accept=mode=='merge')
    except (ValueError,RuntimeError,OSError,KeyError,TypeError,subprocess.SubprocessError) as error:
        print('Flash8/AVM1:',error,file=sys.stderr);return 1
    print(json.dumps(report,indent=2,sort_keys=True));return 0


def cli(args):
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    inspect=sub.add_parser('inspect');inspect.add_argument('movie',type=Path)
    migrate=sub.add_parser('extract');migrate.add_argument('movie',type=Path);migrate.add_argument('--assets',type=Path,required=True);migrate.add_argument('--layout',type=Path,required=True)
    options=parser.parse_args(args)
    try:
        data=options.movie.read_bytes()
        if options.command=='inspect':
            parsed=read_swf(data);fields=[];_scan(parsed['tags'],lambda kind,raw,path:fields.append(dict(kind=kind,path=path,bytes=len(raw))))
            print(json.dumps(dict(version=8,compression=parsed['compression'],action_sections=len(fields),sections=fields),indent=2));return 0
        if options.layout.exists() or options.layout.is_symlink():raise ValueError('Layout output must be fresh')
        layout=extract(data,options.assets);options.layout.parent.mkdir(parents=True,exist_ok=True)
        with options.layout.open('x') as stream:json.dump(layout,stream,indent=2);stream.write('\n')
        return 0
    except (ValueError,OSError,KeyError,TypeError) as error:print(str(error),file=sys.stderr);return 1


if __name__=='__main__':raise SystemExit(cli(sys.argv[1:]))
