"""Private per-account homes and a run-once scheduler entry point."""
from __future__ import annotations
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from .core import Settings
from .store import Store


@dataclass(frozen=True)
class Profile:
    name: str
    root: Path
    settings: Settings

    @property
    def db(self):
        return Store(self.root / 'data' / 'app_ads.db')


def load_profiles(path):
    path = Path(path).resolve()
    config = json.loads(path.read_text(encoding='utf-8'))
    if set(config) != {'profiles'} or not isinstance(config['profiles'], dict) or not config['profiles']:
        raise ValueError('Profiles configuration requires a nonempty profiles object')
    output = []
    roots, customers = set(), set()
    for name, value in config['profiles'].items():
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', name):
            raise ValueError('Profile names must contain letters, numbers, underscores or hyphens')
        if not isinstance(value, str):
            raise ValueError('Profile value must be a home directory path')
        root = (path.parent / value).resolve()
        settings = Settings.load(root / 'appads.local.json')
        if root in roots or settings.customer_id in customers:
            raise ValueError('Profiles must have distinct homes and customer accounts')
        roots.add(root)
        customers.add(settings.customer_id)
        output.append(Profile(name,root,settings))
    return output


def sync_profiles(path, reader_factory=None, monitor=False):
    # Parse/validate every profile before starting any remote requests.
    import os
    from dotenv import dotenv_values
    from .google import Reader
    profiles = load_profiles(path)
    results = []
    for profile in profiles:
        try:
            values = {**dotenv_values(profile.root / '.env'), **os.environ}
            reader = reader_factory(values) if reader_factory else Reader.from_mapping(values)
            report = reader.fetch(profile.settings, detailed=True)
            if str(report.get('customer_id')) != profile.settings.customer_id or report.get('demo') is True:
                raise ValueError('Report account or data mode does not match profile')
            profile.db.save(report)
            result = {'profile':profile.name, 'customer_id':profile.settings.customer_id, 'status':'synced', 'report_id':report['id']}
            if monitor:
                sources = report.get('sources',{})
                ready = all(sources.get(k,{}).get('status')=='available' for k in ('conversion_definitions','conversion_metrics'))
                if ready:
                    alerts = [{'key':f"{profile.settings.customer_id}:tracking:{r.get('action_id',r.get('campaign_id','account'))}:{r['kind']}",'finding':r}
                              for r in report.get('analysis',{}).get('tracking',{}).get('rows',[])]
                    alerts.extend({'key':f"{profile.settings.customer_id}:spend:{r['date']}",'finding':r} for r in report.get('analysis',{}).get('anomalies',{}).get('rows',[]))
                    result['alert_events'] = profile.db.alert_transitions(alerts,observed_at=datetime.now(timezone.utc).isoformat())
                    result['alert_delivery'] = 'local_stdout_only'
                else:
                    result['monitor_status'] = 'incomplete_sources_alert_state_retained'
            results.append(result)
        except Exception:
            # SDK exception dumps can include sensitive metadata; retain private reports.
            results.append({'profile':profile.name, 'customer_id':profile.settings.customer_id, 'status':'failed',
                            'message':'Sync failed; check access, credentials, SDK compatibility and network. Previous snapshot retained.'})
    return {'checked_at':datetime.now(timezone.utc).isoformat(), 'accounts':results, 'google_ads_changed':False}


def portfolio(path):
    # No cross-account currency aggregation.
    return [{'profile':p.name, 'customer_id':p.settings.customer_id, 'report':p.db.latest()} for p in load_profiles(path)]
