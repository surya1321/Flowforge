"""Free, local training scenarios. Only the roles of the systems are illustrative."""
from contextlib import contextmanager
from pathlib import Path

from api_lab import lab
from connectors import Routes
from payees import EXAMPLE
from payroll import Bridge, require


def workspace(args, profile):
    if args.practice:
        require(not args.payees and not profile and args.tenant == 'Orchard',
                'Practice mode uses the built-in Orchard profile and register.')
    accounts = None
    if getattr(args, 'accounts', None):
        from accounts import Accounts
        accounts = Accounts(args.accounts, args.tenant)
    dual = accounts is not None or getattr(args,'dual_review',False)
    default = 'practice' if args.practice else 'flow'
    suffix = '-accounts' if accounts else '-review' if dual else ''
    db = args.db or Path('runtime') / (default + suffix + '.sqlite3')
    bridge = Bridge(db, args.tenant, payees=EXAMPLE if args.practice else args.payees, dual_review=dual,
                    accounts=accounts, **profile)
    return bridge


@contextmanager
def practice_routes(bridge):
    """Use local contracts and short-lived tokens. No vendor network calls."""
    with lab(str(bridge.db)+'.practice.sqlite3', oauth=True) as cfg:
        cfg['sources'] = {'UKG_demo':cfg['sources']['ShiftGrid'], 'TimeDesk':cfg['sources']['TimeDesk']}
        cfg['targets'] = {'ADP_demo':cfg['targets']['PayDesk'], 'Paycor_demo':cfg['targets']['WageHub']}
        yield Routes(cfg)
