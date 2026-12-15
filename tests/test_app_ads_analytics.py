"""Synthetic tests for analytical correctness and missing-data boundaries."""
from datetime import date, timedelta
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sellbird.app_ads.analytics import Bundle, analyze, budget_plan, compare, Curve
from sellbird.app_ads.store import Store


def bundle(**kwargs):
    return Bundle.model_validate(dict(customer_id='0000000000',currency='USD',timezone='Asia/Karachi',
        start='2026-01-01',end='2026-02-01',fetched_at='2026-02-02T00:00:00+00:00',
        attribution_definition='test',value_basis='test',demo=True,**kwargs))


def test_missing_data_never_becomes_zero_or_healthy():
    report = analyze(bundle())
    assert report['google_ads_changed'] is False
    assert all(section['status']=='missing_data' for section in report.values() if isinstance(section,dict))
    json.dumps(report,allow_nan=False)


@pytest.mark.parametrize('changes',[
    {'countries':[{'campaign_id':'a','country':'PK','spend':10,'installs':3}]},
    {'cohorts':[{'cohort_id':'x','campaign_id':'a','installed':'2026-01-01','age_days':3,'installs':10,'spend':10,'revenue_d7':20}]},
    {'daily':[{'campaign_id':'a','date':'2026-03-01','spend':1}]},
    {'countries':[{'campaign_id':'a','country':'PK','spend':float('nan')}]},
    {'assets':[{'asset_id':'a','campaign_id':'x','type':'VIDEO','current_impressions':1,'current_clicks':3}]},
    {'funnels':[{'campaign_id':'x','stages':{'install':10,'purchase':20},'sequential_unique_users':True}]},
])
def test_rejects_invalid_data(changes):
    with pytest.raises((ValueError,ValidationError)):
        bundle(**changes)


def test_audit_flags_purchase_values_and_possible_duplicate_goals():
    c=dict(action_id='1',campaign_id='a',category='PURCHASE',source='FIREBASE',primary=True,count=5,value=0,event_key='purchase')
    out=analyze(bundle(conversions=[c,{**c,'action_id':'2'}]))['tracking']['rows']
    assert sum(r['kind']=='purchase_value' for r in out)==2
    assert any(r['kind']=='possible_duplicate_goal' for r in out)


def test_country_installs_require_mapping_and_ratios_preserve_unknowns():
    report=analyze(bundle(countries=[dict(campaign_id='a',country='PK',spend=20,conversions=4,conversion_value=10,installs=2,install_action='action')]))
    c=report['countries']['rows'][0]
    assert (c['cpi'],c['cpa'],c['roas'])==(10,5,.5)
    c=analyze(bundle(countries=[dict(campaign_id='a',country='PK',spend=20)]))['countries']['rows'][0]
    assert c['cpi'] is c['cpa'] is c['roas'] is None


def snapshot(**kwargs):
    return dict(customer_id='0000000000',currency='USD',timezone='UTC',demo=True,attribution_definition='same',
        value_basis='same',start='2026-01-01',end='2026-01-07',campaigns=[dict(id='a',spend=10,installs=None,conversions=0,conversion_value=5)],**kwargs)


def test_compare_cannot_mix_accounts_currencies_or_definitions():
    current=snapshot()
    for field in ('customer_id','currency','timezone','demo','attribution_definition','value_basis'):
        previous={**current,field:'different'}
        assert compare(current,previous)['status']=='missing_data'
    assert compare({k:v for k,v in current.items() if k!='attribution_definition'},current)['status']=='missing_data'


def test_comparison_labels_overlaps_and_zero_baselines():
    previous=snapshot()
    current={**previous,'start':'2026-01-04','end':'2026-01-10','campaigns':[dict(id='a',spend=20,conversions=10)]}
    output=compare(current,previous)
    assert output['comparison_type']=='overlapping_windows'
    assert output['trend_comparable'] is False
    assert output['rows'][0]['changes']['conversions']['relative_change'] is None
    assert compare({**current,'start':'2026-01-08','end':'2026-01-14'},previous)['trend_comparable']
    assert compare(previous,previous)['comparison_type']=='snapshot_revision'


def test_budget_scenario_respects_cap_and_diminishing_returns():
    curves=[Curve(campaign_id='a',increments=[(10,20),(10,5)],evidence='experiment'),Curve(campaign_id='b',increments=[(10,10)],evidence='observational_model')]
    rows=budget_plan(curves,25)['rows']
    assert [r['campaign_id'] for r in rows]==['a','b','a']
    assert sum(r['additional_spend'] for r in rows)==25
    assert sum(r['scenario_value'] for r in rows)==32.5
    with pytest.raises(ValidationError):
        Curve(campaign_id='a',increments=[(10,1),(10,2)],evidence='experiment')


def cohort(i,**kwargs):
    return dict(cohort_id=str(i),campaign_id='a',installed=str(date(2025,10,1)+timedelta(days=i)),
        age_days=60,installs=10,spend=10,revenue_d7=5,revenue_d30=10,**kwargs)


def test_cohort_payback_unknown_retention_and_forecast_holdout():
    rows=[cohort(i) for i in range(6)]
    rows.append({**cohort(7),'age_days':7,'revenue_d30':None})
    report=analyze(bundle(cohorts=rows))
    assert report['cohorts']['rows'][0]['observed_payback_by_day']==30
    assert report['cohorts']['rows'][0]['retention_d7'] is None
    forecast=report['forecast']['rows'][0]
    assert forecast['training_cohorts']==4 and forecast['holdout_cohorts']==2
    assert forecast['holdout_mae']==0
    assert forecast['predictions'][0]['projected_revenue_d30']==10
    assert analyze(bundle(cohorts=rows[:2]))['forecast']['rows'][0]['status']=='insufficient_data'


def test_fatigue_requires_comparable_periods_and_exposure():
    a=dict(asset_id='a',campaign_id='x',type='VIDEO',prior_impressions=2000,prior_clicks=100,current_impressions=2000,current_clicks=30)
    assert not analyze(bundle(assets=[a]))['creatives']['rows'][0]['possible_fatigue']
    assert analyze(bundle(assets=[{**a,'comparable_periods':True}]))['creatives']['rows'][0]['possible_fatigue']


def test_anomaly_excludes_partial_days_and_matches_weekdays():
    rows=[dict(campaign_id='a',date=str(date(2026,1,1)+timedelta(days=i*7)),spend=10 if i<3 else 30) for i in range(4)]
    report=analyze(bundle(daily=rows),today=date(2026,2,2))
    assert len(report['anomalies']['rows'])==1
    assert not analyze(bundle(daily=[*rows[:-1],{**rows[-1],'complete':False}]))['anomalies']['rows']


def test_pacing_requires_whole_elapsed_month():
    rows=[dict(campaign_id='a',date=f'2026-01-{i:02}',spend=10) for i in range(1,11)]
    b=bundle(daily=rows,monthly_budget=300,monthly_data_complete=True)
    b.end=date(2026,1,10)
    result=analyze(b,today=date(2026,1,11))['pacing']
    assert result['rows'][0]['linear_projection']==310
    b.daily.pop(0)
    assert analyze(b,today=date(2026,1,11))['pacing']['status']=='missing_data'


def test_revenue_cannot_be_reconciled_across_currency_or_basis():
    r=dict(period='2026-01',source='AdMob',currency='PKR',source_value=50,imported_value=40,same_basis=True)
    assert analyze(bundle(reconciliations=[r]))['reconciliation']['rows'][0]['difference'] is None
    assert analyze(bundle(reconciliations=[{**r,'currency':'USD'}]))['reconciliation']['rows'][0]['difference']==10


def test_experiment_plan_and_funnel_no_causal_claims():
    report=analyze(bundle(experiment={'baseline_rate':.1,'relative_mde':.2},
        funnels=[{'campaign_id':'a','stages':{'installs':100,'trial':20,'purchase':5},'sequential_unique_users':True}]))
    assert report['incrementality_plan']['rows'][0]['approx_users_per_arm']>3000
    assert report['funnels']['rows'][0]['transitions'][0]['rate']==.2


def test_alert_deduplication_recovery_and_reactivation(tmp_path):
    db=Store(tmp_path/'a.db')
    alerts=[{'key':'a','kind':'tracking'}]
    assert db.alert_transitions(alerts,observed_at='2026-01-01T00:00:00+00:00')[0]['state']=='active'
    assert db.alert_transitions(alerts,observed_at='2026-01-01T01:00:00+00:00')==[]
    assert db.alert_transitions([],observed_at='2026-01-01T02:00:00+00:00')[0]['state']=='recovered'
    assert db.alert_transitions(alerts,observed_at='2026-01-01T03:00:00+00:00')[0]['state']=='active'


def test_analysis_storage_is_separate_from_campaign_reports(tmp_path):
    db=Store(tmp_path/'a.db')
    result=analyze(bundle())
    identifier=db.save_analysis(result)
    assert db.latest_analysis()['id']==identifier
    assert db.latest() is None


def test_profiles_validate_all_before_sync_and_isolate_failures(tmp_path):
    from sellbird.app_ads.profiles import load_profiles,sync_profiles
    for i in (1,2):
        root=tmp_path/str(i)
        root.mkdir()
        (root/'appads.local.json').write_text(json.dumps({'customer_id':str(i)*10}))
    path=tmp_path/'profiles.json'
    path.write_text(json.dumps({'profiles':{'one':'1','two':'2'}}))
    class Fake:
        def fetch(self,settings,detailed=False):
            if settings.customer_id.startswith('2'):
                raise RuntimeError('SECRET must not escape')
            return {'id':'a','recommendations':[],'customer_id':settings.customer_id}
    out=sync_profiles(path,lambda values:Fake())
    assert [r['status'] for r in out['accounts']]==['synced','failed']
    assert 'SECRET' not in json.dumps(out)
    assert load_profiles(path)[0].db.latest()['id']=='a'


def test_outcomes_append_without_changing_review_decisions(tmp_path):
    db=Store(tmp_path/'a.db')
    db.save({'id':'a','recommendations':[{'kind':'tracking'}]})
    db.record_outcome('a',0,'planned','Check Firebase values')
    db.record_outcome('a',0,'measured','Values now arrive')
    assert len(db.outcomes())==2
    assert db.latest()['recommendations'][0]['decision']=='pending'
    with pytest.raises(ValueError):
        db.record_outcome('a',1,'planned','Invalid')


def test_live_details_optional_failures_are_visible_and_do_not_fake_zero():
    from sellbird.app_ads.google import Reader
    from sellbird.app_ads.core import Settings
    class Fake(Reader):
        def __init__(self):
            pass
        def search(self,cid,query):
            if 'FROM customer' in query:
                return iter([{'customer':{'currencyCode':'USD','timeZone':'UTC'}}])
            if 'metrics.impressions' in query and 'FROM campaign' in query:
                return iter([{'campaign':{'id':'1','name':'Test','appCampaignSetting':{'appId':'test.app'}},'metrics':{'costMicros':'10000000'},'segments':{'date':str(Settings('0000000000').period(date.today())[0])}}])
            if 'SELECT campaign.id,' in query and 'segments.conversion_action, metrics.conversions FROM campaign' in query:
                return iter([])
            raise RuntimeError('Secret provider error must not escape')
    out=Fake().fetch(Settings('0000000000'),detailed=True)
    assert out['campaigns'][0]['spend']==10
    assert out['sources']['countries']['status']=='unavailable'
    assert out['analysis']['countries']['status']=='missing_data'
    assert 'Secret provider' not in json.dumps(out)


def test_live_details_installs_and_tracking_join_without_duplicating_costs():
    from sellbird.app_ads.live_details import enrich
    from sellbird.app_ads.core import Settings
    report=dict(customer_id='0000000000',start='2026-01-01',end='2026-01-07',currency='USD',timezone='UTC',
        fetched_at='2026-01-08T00:00:00+00:00',value_basis='google_ads_attributed_conversion_value',
        campaigns=[{'id':'1','app_id':'test.app'}])
    action='customers/0000000000/conversionActions/1'
    class Fake:
        def search(self,cid,query):
            if 'FROM conversion_action' in query:
                return iter([{'conversionAction':{'resourceName':action,'category':'PURCHASE','primaryForGoal':True,'type':'FIREBASE_ANDROID_CUSTOM'}}])
            if 'FROM user_location_view' in query:
                if 'segments.conversion_action' in query:
                    return iter([{'campaign':{'id':'1'},'userLocationView':{'countryCriterionId':'2586'},'segments':{'conversionAction':action},'metrics':{'conversions':2}}])
                return iter([{'campaign':{'id':'1'},'userLocationView':{'countryCriterionId':'2586'},'metrics':{'costMicros':'10000000','conversions':3}}])
            if 'metrics.all_conversions' in query:
                return iter([{'campaign':{'id':'1'},'segments':{'conversionAction':action},'metrics':{'allConversions':2}}])
            return iter([])
    enrich(Fake(),report,[],Settings('0000000000',apps={'test.app':{'install_actions':[action]}}),date(2026,1,8))
    country=report['analysis']['countries']['rows'][0]
    assert country['spend']==10 and country['installs']==2 and country['cpi']==5
    assert report['analysis']['tracking']['rows'][0]['kind']=='purchase_value'
    assert report['attribution_definition']


def test_nowcasts_need_enough_history_and_preserve_observed_values():
    revisions=[dict(metric_key='purchase',age_days=1,observed=10,final=20,cohort_date=f'2026-01-0{i}') for i in range(1,6)]
    b=bundle(revisions=revisions,nowcasts=[dict(metric_key='purchase',age_days=1,observed=4)])
    row=analyze(b)['conversion_delay']['rows'][0]
    assert row['multiplier']==2
    assert row['estimates']==[{'observed':4,'projected_final':8}]
    assert b.nowcasts[0].observed==4
    assert analyze(bundle(revisions=revisions[:2]))['conversion_delay']['rows'][0]['multiplier'] is None


def test_cli_analysis_saves_demo_only_and_schema_is_available(tmp_path,monkeypatch,capsys):
    import argparse
    from sellbird.app_ads import plugin
    monkeypatch.setattr(plugin,'home',lambda:SimpleNamespace(data_dir=tmp_path))
    path=tmp_path/'input.json'
    path.write_text(bundle().model_dump_json())
    parser=argparse.ArgumentParser()
    run=plugin.configure(parser)
    run(parser.parse_args(['analyze','--input',str(path),'--demo']))
    assert json.loads(capsys.readouterr().out)['demo'] is True
    assert plugin.store(False).latest_analysis() is None
    assert plugin.store(True).latest_analysis()['demo'] is True
    with pytest.raises(SystemExit):
        run(parser.parse_args(['analyze','--input',str(path)]))


def test_dashboard_new_routes_require_existing_authentication():
    from fastapi.testclient import TestClient
    import sellbird.dashboard as dash
    with TestClient(dash.app,base_url='http://127.0.0.1:5555') as client:
        for route in ('insights','history'):
            assert client.get('/api/app-ads/'+route).status_code==401


def test_retry_does_not_duplicate_rows_from_partial_stream(monkeypatch):
    from google.api_core.exceptions import ServiceUnavailable
    from sellbird.app_ads.google import Reader
    from google.ads.googleads.v26.services.types.google_ads_service import GoogleAdsRow
    row=GoogleAdsRow()
    row.campaign.id=1
    class Service:
        attempts=0
        def search_stream(self,**kwargs):
            self.attempts+=1
            yield SimpleNamespace(results=[row])
            if self.attempts==1:
                raise ServiceUnavailable('transient')
    service=Service()
    reader=Reader(SimpleNamespace(get_service=lambda name:service))
    monkeypatch.setattr('time.sleep',lambda seconds:None)
    assert len(list(reader.search('0000000000','test')))==1
    assert service.attempts==2


def test_profile_selector_does_not_accept_arbitrary_filesystem_paths(tmp_path,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from sellbird.app_ads import plugin
    account=tmp_path/'account'
    account.mkdir()
    (account/'appads.local.json').write_text(json.dumps({'customer_id':'0000000000'}))
    (tmp_path/'appads.profiles.local.json').write_text(json.dumps({'profiles':{'example':'account'}}))
    monkeypatch.setattr(plugin,'home',lambda:SimpleNamespace(root=tmp_path,data_dir=tmp_path/'data'))
    app=FastAPI()
    app.include_router(plugin.router)
    client=TestClient(app)
    assert client.get('/api/app-ads/profiles').json()==[{'name':'example','customer_id':'0000000000'}]
    assert client.get('/api/app-ads/report?profile=../../etc').status_code==404
    assert client.get('/api/app-ads/report?profile=example').json()=={'empty':True}
    assert plugin.store(False,'example').path==account/'data'/'app_ads.db'


def test_imported_analysis_visible_without_campaign_report(tmp_path,monkeypatch):
    from sellbird.app_ads import plugin
    monkeypatch.setattr(plugin,'home',lambda:SimpleNamespace(root=tmp_path,data_dir=tmp_path))
    plugin.store(True).save_analysis(analyze(bundle()))
    assert plugin.insights(True)['imported_analysis']['demo'] is True
    assert plugin.insights(False)=={'empty':True,'imported_analysis':None}


def test_monitor_does_not_resolve_alerts_when_source_unavailable(tmp_path,monkeypatch,capsys):
    import argparse
    from sellbird.app_ads import plugin
    monkeypatch.setattr(plugin,'home',lambda:SimpleNamespace(root=tmp_path,data_dir=tmp_path))
    db=plugin.store(False)
    db.alert_transitions([{'key':'existing'}],observed_at='2026-01-01T00:00:00+00:00')
    monkeypatch.setattr(plugin,'sync',lambda:{'sources':{},'analysis':{}})
    parser=argparse.ArgumentParser()
    run=plugin.configure(parser)
    run(parser.parse_args(['monitor']))
    assert json.loads(capsys.readouterr().out)['status']=='incomplete'
    assert db.alert_transitions([{'key':'existing'}],observed_at='2026-01-01T01:00:00+00:00')==[]


def test_schedule_plan_never_activates_a_task(tmp_path,monkeypatch,capsys):
    import argparse
    from sellbird.app_ads import plugin
    monkeypatch.setattr(plugin,'home',lambda:SimpleNamespace(root=tmp_path,data_dir=tmp_path/'data'))
    (tmp_path/'appads.local.json').write_text(json.dumps({'customer_id':'0000000000'}))
    path=tmp_path/'profiles.json'
    path.write_text(json.dumps({'profiles':{'example':'.'}}))
    parser=argparse.ArgumentParser()
    run=plugin.configure(parser)
    run(parser.parse_args(['schedule-plan','--profiles',str(path)]))
    result=json.loads(capsys.readouterr().out)
    assert result['active'] is False
    assert 'monitor-all' in result['command']


def test_optional_normalization_failure_retains_essential_report(monkeypatch):
    from sellbird.app_ads import live_details
    from sellbird.app_ads.core import Settings
    from sellbird.app_ads.google import Reader
    def fail(*args):
        raise ValueError('private provider payload')
    monkeypatch.setattr(live_details,'enrich',fail)
    class Fake(Reader):
        def __init__(self):
            pass
        def search(self,cid,query):
            if 'FROM customer' in query:
                return iter([{'customer':{'currencyCode':'USD','timeZone':'UTC'}}])
            if 'metrics.cost_micros' in query:
                return iter([{'campaign':{'id':'1','name':'Test'},'metrics':{'costMicros':'1000000'}}])
            return iter([])
    result=Fake().fetch(Settings('0000000000'),detailed=True)
    assert result['campaigns'][0]['spend']==1
    assert result['sources']['advanced_processing']['status']=='unavailable'
    assert 'private provider payload' not in json.dumps(result)
