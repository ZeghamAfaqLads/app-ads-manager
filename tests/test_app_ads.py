"""Offline behavior tests; no advertising accounts or money involved."""
import argparse
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from sellbird.app_ads.core import Settings, recommendations, summarize
from sellbird.app_ads.demo import demo_report
from sellbird.app_ads.store import Store
from sellbird.app_ads import plugin


def test_period_excludes_incomplete_and_lag_days():
    assert Settings('123-456-7890', days=14, lag_days=3).period(date(2026, 12, 12)) == (date(2026, 11, 25), date(2026, 12, 8))


@pytest.mark.parametrize('change', [dict(customer_id='x'), dict(days=0), dict(days=1.2),
    dict(lag_days=-1), dict(min_spend=0), dict(min_conversions=float('nan')),
    dict(apps={'a': {'target_cpi': -1}}), dict(apps={'a': {'install_actions': ['bad']}}),
    dict(apps={'a': {'install_actions': ['customers/9999999999/conversionActions/1']}})])
def test_invalid_configuration(change):
    args = dict(customer_id='1234567890')
    args.update(change)
    with pytest.raises(ValueError):
        Settings(**args)


def test_costs_not_duplicated_and_only_mapped_installs_count():
    row = dict(campaign={'id': '1', 'name': '<script>', 'appCampaignSetting': {'appId': 'a'}},
               metrics={'costMicros': '10000000', 'conversions': 4, 'conversionsValue': 8})
    action = 'customers/1234567890/conversionActions/1'
    installs = [dict(campaign={'id': '1'}, segments={'conversionAction': action}, metrics={'conversions': 2}),
                dict(campaign={'id': '1'}, segments={'conversionAction': action+'2'}, metrics={'conversions': 9})]
    settings = Settings('1234567890', apps={'a': {'install_actions': [action]}})
    c = summarize([row, row], installs, settings)[0]
    assert c['spend'] == 20
    assert c['installs'] == 2
    assert c['cpi'] == 10
    assert c['cpa'] == 2.5
    assert c['roas'] == .8
    assert c['ctr'] is None
    unknown = summarize([row], installs, Settings('1234567890'))[0]
    assert unknown['installs'] is None and unknown['cpi'] is None


def test_recommendations_require_sample_and_enabled_campaign():
    c = demo_report()['campaigns'][0]
    settings = Settings('0000000000', apps={'demo.gps': {'target_cpi': 1}})
    assert any(r['kind'] == 'cpi' for r in recommendations([c], settings))
    assert not recommendations([{**c, 'installs': 2}], settings)
    assert not recommendations([{**c, 'status': 'PAUSED'}], settings)


def test_zero_denominators_are_unknown():
    row = dict(campaign={'id': '1', 'name': 'empty'}, metrics={})
    c = summarize([row], [], Settings('1234567890'))[0]
    assert all(c[k] is None for k in ('ctr', 'cpi', 'cpa', 'roas'))
    json.dumps(c, allow_nan=False)


def test_review_is_validated_persistent_and_does_not_overwrite(tmp_path):
    db = Store(tmp_path / 'ads.db')
    result = demo_report()
    db.save(result)
    db.review(result['id'], 0, 'reviewed')
    db.save(result)
    assert db.latest()['recommendations'][0]['decision'] == 'reviewed'
    with pytest.raises(ValueError):
        db.review(result['id'], 0, 'dismissed')
    with pytest.raises(ValueError):
        db.review(result['id'], 500, 'reviewed')
    with pytest.raises(ValueError):
        db.review(result['id'], 1, 'apply')


def test_demo_routes_and_live_database_are_separate(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin, 'home', lambda: SimpleNamespace(data_dir=tmp_path))
    app = FastAPI()
    app.include_router(plugin.router)
    client = TestClient(app)
    assert client.get('/api/app-ads/report').json() == {'empty': True}
    report = client.get('/api/app-ads/report?demo=true').json()
    assert report['demo'] is True
    response = client.post('/api/app-ads/review', json=dict(report_id=report['id'], position=0, decision='reviewed', demo=True))
    assert response.json() == {'recorded': True, 'google_ads_changed': False}
    assert client.get('/api/app-ads/report').json() == {'empty': True}
    assert client.post('/api/app-ads/review', json=dict(report_id=report['id'], position=-1, decision='reviewed')).status_code == 422


def test_registration_allows_agent_reads_only():
    from sellbird.extensions import Registry
    registry = Registry()
    plugin.install(registry)
    assert registry.agent_routes == [('GET', r'/api/app-ads/report')]
    assert 'ads' in registry.cli_commands
    assert not registry.tick_steps


def test_cli_demo_needs_no_credentials(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(plugin, 'home', lambda: SimpleNamespace(data_dir=tmp_path))
    parser = argparse.ArgumentParser()
    run = plugin.configure(parser)
    run(parser.parse_args(['sync', '--demo']))
    assert json.loads(capsys.readouterr().out)['demo']


def test_sdk_queries_account_timezone_and_separate_install_actions():
    from sellbird.app_ads.google import Reader
    class FakeReader(Reader):
        def __init__(self):
            self.queries = []
        def search(self, cid, query):
            self.queries.append(query)
            if 'FROM customer' in query:
                return iter([{'customer': {'currencyCode': 'PKR', 'timeZone': 'Asia/Karachi'}}])
            if 'metrics.cost_micros' in query:
                return iter([{'campaign': {'id': '1', 'name': 'GPS'}, 'metrics': {'costMicros': '1000000'}}])
            return iter([])
    reader = FakeReader()
    result = reader.fetch(Settings('1234567890'))
    assert result['currency'] == 'PKR'
    assert result['timezone'] == 'Asia/Karachi'
    assert result['campaigns'][0]['spend'] == 1
    assert len(reader.queries) == 3
    assert 'metrics.cost_micros' not in reader.queries[2]
    assert 'segments.conversion_action' in reader.queries[2]


def test_failed_sync_keeps_previous_report(tmp_path, monkeypatch):
    from sellbird.app_ads.google import Reader
    from dataclasses import asdict
    (tmp_path / 'appads.local.json').write_text(json.dumps(asdict(Settings('1234567890'))))
    monkeypatch.setattr(plugin, 'home', lambda: SimpleNamespace(root=tmp_path, data_dir=tmp_path, env_file=tmp_path/'.env'))
    db = plugin.store()
    old = {**demo_report(), 'demo': False}
    db.save(old)
    def failure():
        raise RuntimeError('API unavailable')
    monkeypatch.setattr(Reader, 'from_env', failure)
    with pytest.raises(RuntimeError):
        plugin.sync()
    assert db.latest()['id'] == old['id']


def test_real_dashboard_requires_authentication_and_serves_public_shell(tmp_path, monkeypatch):
    import sellbird.dashboard as dash
    monkeypatch.setattr(plugin, 'home', lambda: SimpleNamespace(data_dir=tmp_path))
    with TestClient(dash.app, base_url='http://127.0.0.1:5555') as client:
        assert client.get('/api/app-ads/report').status_code == 401
        assert client.post('/api/app-ads/review', json={}).status_code == 401
        shell = client.get('/static/app-ads.html')
        assert shell.status_code == 200
        assert 'authFetch' in shell.text
        assert 'app-ads/review' in shell.text
        token = dash.token_store.get()
        response = client.get('/api/app-ads/report?demo=true', headers={'Authorization': f'Bearer {token}'})
        assert response.status_code == 200
        assert response.json()['demo'] is True


def test_hosted_workspaces_are_refused(tmp_path):
    from sellbird.workspace_home import Home, use_home
    with use_home(Home.for_root(tmp_path, mode='hosted')):
        with pytest.raises(Exception) as exc:
            plugin.home()
        assert exc.value.status_code == 409


def test_real_sdk_row_conversion():
    pytest.importorskip('google.ads.googleads')
    from google.ads.googleads.client import _DEFAULT_VERSION
    from sellbird.app_ads.google import Reader
    # Construct a real SDK row without authenticating or reaching Google.
    import importlib
    version = _DEFAULT_VERSION
    resources = importlib.import_module(f'google.ads.googleads.{version}.services.types.google_ads_service')
    row = resources.GoogleAdsRow()
    row.campaign.id = 1
    row.campaign.name = 'fixture'
    row.metrics.cost_micros = 1000000
    batch = SimpleNamespace(results=[row])
    service = SimpleNamespace(search_stream=lambda **kwargs: [batch])
    client = SimpleNamespace(get_service=lambda name: service)
    result = list(Reader(client).search('1234567890', 'SELECT campaign.id FROM campaign'))
    assert result[0]['metrics']['costMicros'] == '1000000'
