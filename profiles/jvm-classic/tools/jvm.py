"""Classic JVM whole-JAR source builds and one-time metadata/resource extraction."""
import argparse,json,subprocess,sys
from pathlib import Path
from jvm_archive import extract,read
from jvm_project import build


def main(cfg,args,mode='gate'):
    parser=argparse.ArgumentParser(prog='JVM '+mode,description=__doc__)
    parser.add_argument('--all',action='store_true',help='whole declared JAR')
    parser.parse_args(args)
    try:
        if 'graph' in cfg.raw.get('jvm',{}):
            from jvm_graph import build as run
        else:run=build
        report=run(cfg,exact=mode in {'gate','match','verify','merge'},accept=mode=='merge')
    except (ValueError,RuntimeError,OSError,KeyError,TypeError,subprocess.SubprocessError) as error:
        print('JVM:',error,file=sys.stderr);return 1
    print(json.dumps(report,indent=2,sort_keys=True));return 0


def cli(argv):
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    inspect=sub.add_parser('inspect');inspect.add_argument('jar',type=Path)
    unpack=sub.add_parser('extract');unpack.add_argument('jar',type=Path);unpack.add_argument('--resources',type=Path,required=True);unpack.add_argument('--layout',type=Path,required=True)
    deployment=sub.add_parser('extract-deployment');deployment.add_argument('jar',type=Path);deployment.add_argument('--output',type=Path,required=True);deployment.add_argument('--type',choices=['jar','war','ear'],required=True)
    args=parser.parse_args(argv);data=args.jar.read_bytes()
    if args.command=='extract-deployment':
        from jvm_deploy_archive import extract_tree
        extract_tree(data,args.output,args.type);return 0
    if args.command=='inspect':
        layout,payloads=read(data);print(json.dumps(dict(entries=len(payloads),classes=sum(n.endswith('.class') for n in payloads),compression_level=layout['compression_level']),indent=2));return 0
    if args.layout.exists() or args.layout.is_symlink():raise ValueError('Layout output must be fresh')
    layout=extract(data,args.resources);args.layout.parent.mkdir(parents=True,exist_ok=True)
    with args.layout.open('x') as output:json.dump(layout,output,indent=2);output.write('\n')
    return 0


if __name__=='__main__':
    try:sys.exit(cli(sys.argv[1:]))
    except (ValueError,RuntimeError,OSError,KeyError,TypeError) as error:sys.exit(str(error))
