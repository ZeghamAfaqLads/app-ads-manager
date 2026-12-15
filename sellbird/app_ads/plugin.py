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


def store(demo=False, profile=None):
    workspace = home()
    if profile is not None:
        from .profiles import load_profiles
        try:
            selected = next((p for p in load_profiles(workspace.root / 'appads.profiles.local.json') if p.name == profile),None)
        except (ValueError, FileNotFoundError):
            raise HTTPException(400,'Private profiles configuration unavailable') from None
        if selected is None:
            raise HTTPException(404,'Unknown account profile')
        directory = selected.root / 'data'
    else:
        directory = workspace.data_dir
    return Store(directory / ('app_ads_demo.db' if demo else 'app_ads.db'))


@router.get('/api/app-ads/report')
def latest(demo: bool = False, profile: str | None = None):
    if demo:
        from .demo import demo_report
        db = store(True,profile)
        db.save(demo_report())
    return store(demo,profile).latest() or {'empty': True}


@router.get('/api/app-ads/insights')
def insights(demo: bool = False, profile: str | None = None):
    db = store(demo,profile)
    report = db.latest()
    if report is None:
        return {'empty':True, 'imported_analysis':db.latest_analysis()}
    history = db.history(2)
    from .analytics import compare
    return {'report_id':report['id'], 'analysis':report.get('analysis'),
            'imported_analysis':db.latest_analysis(), 'sources':report.get('sources',{}),
            'comparison':compare(history[0],history[1]) if len(history)>1 else {'status':'missing_data','missing':'Previous report'},
            'changes':report.get('changes'), 'outcomes':db.outcomes()}


@router.get('/api/app-ads/history')
def report_history(demo: bool = False, limit: int = 20, profile: str | None = None):
    try:
        return store(demo,profile).history(limit)
    except ValueError as exc:
        raise HTTPException(400,str(exc)) from exc


@router.get('/api/app-ads/profiles')
def account_profiles():
    path = home().root / 'appads.profiles.local.json'
    if not path.exists():
        return []
    from .profiles import load_profiles
    try:
        return [{'name':p.name,'customer_id':p.settings.customer_id} for p in load_profiles(path)]
    except (ValueError, FileNotFoundError):
        raise HTTPException(400,'Invalid private profiles configuration') from None


class Review(BaseModel):
    report_id: str = Field(min_length=20, max_length=20)
    position: int = Field(ge=0)
    decision: str
    demo: bool = False
    profile: str | None = None


@router.post('/api/app-ads/review')
def review(body: Review):
    try:
        store(body.demo,body.profile).review(body.report_id, body.position, body.decision)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {'recorded': True, 'google_ads_changed': False}


def sync():
    from dotenv import load_dotenv
    from .google import Reader
    workspace = home()
    load_dotenv(workspace.env_file, override=False)
    settings = Settings.load(workspace.root / 'appads.local.json')
    result = Reader.from_env().fetch(settings, detailed=True)
    store().save(result)
    return result


def configure(parser):
    parser.add_argument('action', choices=['sync', 'report', 'review', 'schema', 'analyze', 'analysis', 'history', 'compare', 'profiles', 'sync-all', 'monitor-all', 'schedule-plan', 'monitor', 'outcome', 'outcomes'])
    parser.add_argument('--demo', action='store_true')
    parser.add_argument('--report-id')
    parser.add_argument('--position', type=int)
    parser.add_argument('--decision', choices=['reviewed', 'dismissed'])
    parser.add_argument('--input')
    parser.add_argument('--previous-id')
    parser.add_argument('--profiles')
    parser.add_argument('--limit', type=int, default=20)
    parser.add_argument('--cooldown-hours', type=float, default=24)
    parser.add_argument('--outcome-status', choices=['planned','implemented_externally','measured'])
    parser.add_argument('--note')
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
            elif args.action == 'review':
                if args.report_id is None or args.position is None or args.decision is None:
                    parser.error('review requires --report-id, --position and --decision')
                store(args.demo).review(args.report_id, args.position, args.decision)
                result = {'recorded': True, 'google_ads_changed': False}
            else:
                from .advanced_cli import execute
                result = execute(args, store, sync)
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
