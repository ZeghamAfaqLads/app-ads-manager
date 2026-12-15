"""Validated configuration, reporting metrics and explainable recommendations."""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path


def customer_id(value):
    value = str(value).replace('-', '')
    if not re.fullmatch(r'\d{10}', value):
        raise ValueError('Customer ID must contain exactly 10 digits')
    return value


@dataclass
class Settings:
    customer_id: str
    days: int = 30
    lag_days: int = 3
    min_conversions: float = 30
    min_spend: float = 50
    apps: dict = field(default_factory=dict)

    def __post_init__(self):
        self.customer_id = customer_id(self.customer_id)
        if not isinstance(self.days, int) or not 1 <= self.days <= 90:
            raise ValueError('days must be an integer between 1 and 90')
        if not isinstance(self.lag_days, int) or not 0 <= self.lag_days <= 30:
            raise ValueError('lag_days must be an integer between 0 and 30')
        for key in ('min_conversions', 'min_spend'):
            if not math.isfinite(float(getattr(self, key))) or getattr(self, key) <= 0:
                raise ValueError(f'{key} must be positive and finite')
        if not isinstance(self.apps, dict):
            raise ValueError('apps must be an object keyed by app ID')
        for app in self.apps.values():
            if not isinstance(app, dict):
                raise ValueError('Each app must be an object')
            for key in ('target_cpi', 'target_cpa', 'target_roas'):
                if key in app and (not math.isfinite(float(app[key])) or float(app[key]) <= 0):
                    raise ValueError(f'{key} must be positive and finite')
            for action in app.get('install_actions', []):
                if not re.fullmatch(r'customers/\d{10}/conversionActions/\d+', action):
                    raise ValueError('install_actions must contain full conversion action resource names')
                if action.split('/')[1] != self.customer_id:
                    raise ValueError('Install action belongs to a different customer')

    @classmethod
    def load(cls, path: Path):
        return cls(**json.loads(path.read_text(encoding='utf-8')))

    def period(self, today: date):
        # Today is the account-local date, never the host UTC date for live data.
        end = today - timedelta(days=self.lag_days + 1)
        return end - timedelta(days=self.days - 1), end


def ratio(a, b):
    return a / b if b else None


def summarize(rows, install_rows, settings: Settings):
    """Sum unsegmented costs once; join install actions separately to avoid duplication."""
    campaigns = {}
    for row in rows:
        c, m = row['campaign'], row.get('metrics', {})
        cid = str(c['id'])
        app_id = c.get('appCampaignSetting', {}).get('appId', '')
        item = campaigns.setdefault(cid, dict(id=cid, name=c['name'], app_id=app_id,
            status=c.get('status', ''), spend=0., impressions=0, clicks=0,
            conversions=0., conversion_value=0., installs=0.))
        item['spend'] += int(m.get('costMicros', 0)) / 1_000_000
        for key, remote in [('impressions', 'impressions'), ('clicks', 'clicks'),
                            ('conversions', 'conversions'), ('conversion_value', 'conversionsValue')]:
            item[key] += float(m.get(remote, 0))
    for row in install_rows:
        item = campaigns.get(str(row['campaign']['id']))
        if item is None:
            continue
        allowed = settings.apps.get(item['app_id'], {}).get('install_actions', [])
        if row.get('segments', {}).get('conversionAction') in allowed:
            item['installs'] += float(row.get('metrics', {}).get('conversions', 0))
    for item in campaigns.values():
        configured = bool(settings.apps.get(item['app_id'], {}).get('install_actions'))
        item['install_measurement_configured'] = configured
        if not configured:
            item['installs'] = None
        item['cpi'] = ratio(item['spend'], item['installs']) if configured else None
        item['cpa'] = ratio(item['spend'], item['conversions'])
        item['roas'] = ratio(item['conversion_value'], item['spend'])
        item['ctr'] = ratio(item['clicks'], item['impressions'])
    return list(campaigns.values())


def recommendations(campaigns, settings):
    output = []
    for c in campaigns:
        app = settings.apps.get(c['app_id'], {})
        findings = []
        if not c['install_measurement_configured']:
            findings.append(('measurement', 'Map your install conversion actions before evaluating CPI.'))
        if c['spend'] >= settings.min_spend and not c['conversions']:
            findings.append(('no_conversions', 'Spend has no recorded primary conversions. Check tracking and conversion delay before changing delivery.'))
        if c['status'] == 'ENABLED' and c['spend'] >= settings.min_spend:
            for metric, target_key, count in [('cpi', 'target_cpi', c['installs']),
                                               ('cpa', 'target_cpa', c['conversions'])]:
                target = app.get(target_key)
                value = c[metric]
                if target and value is not None and count >= settings.min_conversions and value > float(target) * 1.25:
                    findings.append((metric, f'{metric.upper()} {value:.2f} exceeds target {float(target):.2f} by more than 25%. Review conversion mix, assets and targeting before considering a budget change.'))
            target = app.get('target_roas')
            if target and c['conversions'] >= settings.min_conversions and c['roas'] < float(target) * .8:
                findings.append(('roas', 'Reported conversion-value ROAS is below 80% of your target. Verify value tracking and attribution before reducing spend.'))
        for kind, text in findings:
            output.append(dict(campaign_id=c['id'], kind=kind, message=text))
    return output


def report(rows, installs, settings, start, end, *, demo=False, currency='USD', timezone='UTC'):
    campaigns = summarize(rows, installs, settings)
    result = dict(customer_id=settings.customer_id, start=str(start), end=str(end),
                  demo=demo, currency=currency, timezone=timezone, campaigns=campaigns,
                  recommendations=recommendations(campaigns, settings))
    result['id'] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()[:20]
    return result
