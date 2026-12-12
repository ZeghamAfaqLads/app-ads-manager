"""Sellbird dashboard and CLI integration. No outreach loop is required."""
import argparse
import json
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from .core import Settings
from .store import Store

router = APIRouter()


def home():
    from sellbird.workspace_home import current_home
    workspace = current_home()
    if workspace.hosted:
        raise HTTPException(409, "Google Ads reporting requires a local workspace")
    return workspace


def store(demo=False):
    return Store(home().data_dir / ('app_ads_demo.db' if demo else 'app_ads.db'))


@router.get('/api/app-ads/report')
def latest(demo: bool = False):
    if demo:
        from .demo import demo_report
        db = store(True)
        db.save(demo_report())
    return store(demo).latest() or {'empty': True}


class Review(BaseModel):
    report_id: str = Field(min_length=20, max_length=20)
    position: int = Field(ge=0)
    decision: str
    demo: bool = False


@router.post('/api/app-ads/review')
def review(body: Review):
    try:
        store(body.demo).review(body.report_id, body.position, body.decision)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {'recorded': True, 'google_ads_changed': False}


def sync():
    from dotenv import load_dotenv
    from .google import Reader
    workspace = home()
    load_dotenv(workspace.env_file, override=False)
    settings = Settings.load(workspace.root / 'appads.local.json')
    result = Reader.from_env().fetch(settings)
    store().save(result)
    return result


def configure(parser):
    parser.add_argument('action', choices=['sync', 'report', 'review'])
    parser.add_argument('--demo', action='store_true')
    parser.add_argument('--report-id')
    parser.add_argument('--position', type=int)
    parser.add_argument('--decision', choices=['reviewed', 'dismissed'])
    def run(args):
        try:
            if args.action == 'sync':
                if args.demo:
                    from .demo import demo_report
                    result = demo_report()
                    store(True).save(result)
                else:
                    result = sync()
            elif args.action == 'report':
                result = store(args.demo).latest()
            else:
                if args.report_id is None or args.position is None or args.decision is None:
                    parser.error('review requires --report-id, --position and --decision')
                store(args.demo).review(args.report_id, args.position, args.decision)
                result = {'recorded': True, 'google_ads_changed': False}
            print(json.dumps(result, indent=2, allow_nan=False))
        except (ValueError, FileNotFoundError, ImportError) as exc:
            parser.exit(1, f'App Ads: {exc}\n')
        except Exception:
            # Provider exceptions may include request metadata. Never print credential-bearing dumps.
            parser.exit(1, 'App Ads sync failed. Check account access, credentials, API/SDK compatibility and network. Previous report retained.\n')
    return run


def install(registry):
    registry.add_router(router)
    registry.add_cli_command('ads', configure, help='Google Ads reports and recommendation reviews')
    # Agents can read reports, but the dashboard owner records review decisions.
    registry.add_agent_route('GET', r'/api/app-ads/report')


def main():
    parser = argparse.ArgumentParser(prog='app-ads')
    run = configure(parser)
    run(parser.parse_args())
