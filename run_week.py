"""Run one local, synthetic integration cycle. Never grant payroll approval."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sqlite3

from api_lab import lab
from connectors import Routes
from payroll import Invalid, iso, require, review_status
from practice import practice_routes, workspace
from server import read_profile


def cycle(bridge, routes, source, target, period, *, release=False):
    """Reuse a reviewed batch on repeat invocations. Never replace a draft."""
    end = iso(period)
    _, _, route = routes.resolve(bridge,source,target,period)
    runs = [r for r in bridge.view()['runs'] if not r.get('superseded')
            and abs((iso(r['period'])-end).days)<7]
    if runs:
        require(len(runs)==1 and runs[0].get('route') == route,
                'Another route, file or overlapping week needs review.')
        run = runs[0]
    else:
        rid = routes.pull(bridge,source,target,period,replace_open=False)
        with bridge.tx() as conn:
            run = bridge.load(conn,rid)
    rid = run['id']
    if review_status(run) in ('payment hold','payee review','awaiting review','returned'):
        release = False
    if release and run['state']=='approved':
        bridge.change(rid,run['version'],'deliver')
        with bridge.tx() as conn:
            run = bridge.load(conn,rid)
    if release and run['state']=='delivered':
        routes.sync(bridge,rid,run['version'])
        with bridge.tx() as conn:
            run = bridge.load(conn,rid)
    check = run.get('payee_check',{}).get('status','off')
    return dict(payee_check=check,run=rid,period=period,source=source,target=target,
                state=review_status(run),payee_issues=run.get('payee_check',{}).get('count',0),
                entries=len(run['rows']),hours=run['hours'],exceptions=len(run['rows'])-run['valid'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--practice',action='store_true')
    parser.add_argument('--payees',type=Path)
    parser.add_argument('--dual-review',action='store_true',help='Use the dual workspace as preparer only')
    mode.add_argument('--api-lab',action='store_true')
    mode.add_argument('--connectors',type=Path)
    parser.add_argument('--tenant',default='Orchard')
    parser.add_argument('--profile',type=Path)
    parser.add_argument('--db',type=Path)
    parser.add_argument('--release-approved',action='store_true',
                        help='Stage and send only a previously approved export, or check its receipt')
    parser.add_argument('source')
    parser.add_argument('target')
    parser.add_argument('period',help='Week ending YYYY-MM-DD')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        pause = Path('runtime/PAUSE')
        require(not pause.exists() and not pause.is_symlink(),'Local processing is paused.')
        with ExitStack() as stack:
            profile = read_profile(args.profile) if args.profile else {}
            bridge = workspace(args,profile)
            if args.practice:
                routes = stack.enter_context(practice_routes(bridge))
            elif args.api_lab:
                routes = Routes(stack.enter_context(lab(str(bridge.db)+'.providers.sqlite3')))
            else:
                routes = Routes.from_file(args.connectors,bridge.tenant)
            report = cycle(bridge,routes,args.source,args.target,args.period,
                           release=args.release_approved)
        print(json.dumps(report))
        return 0 if report['state']=='reconciled' else 2
    except Invalid as exc:
        print(json.dumps(dict(state='held',reason=str(exc))))
    except (OSError,sqlite3.Error,ValueError,RecursionError):
        print(json.dumps(dict(state='held',reason='Review local configuration and storage.')))
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
