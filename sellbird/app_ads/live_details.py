"""Optional independent read queries. A failed optional source is explicit, not zero."""
import hashlib
import json
from collections import defaultdict
from datetime import date, timedelta
from .google import APP_FILTER
from .analytics import Bundle, analyze


def enrich(reader, report, daily_rows, settings, today):
    cid, start, end = settings.customer_id, report['start'], report['end']
    where = f"{APP_FILTER} AND segments.date BETWEEN '{start}' AND '{end}'"
    queries = {
        'countries':f'''SELECT campaign.id, user_location_view.country_criterion_id,
            metrics.cost_micros, metrics.conversions, metrics.conversions_value
            FROM user_location_view WHERE {where}''',
        'country_installs':f'''SELECT campaign.id, user_location_view.country_criterion_id,
            segments.conversion_action, metrics.conversions FROM user_location_view WHERE {where}''',
        'conversion_definitions':'''SELECT conversion_action.resource_name, conversion_action.name,
            conversion_action.category, conversion_action.type, conversion_action.primary_for_goal,
            conversion_action.click_through_lookback_window_days, conversion_action.view_through_lookback_window_days,
            conversion_action.counting_type, conversion_action.attribution_model_settings.attribution_model,
            conversion_action.app_id, conversion_action.firebase_settings.event_name,
            conversion_action.value_settings.default_currency_code, conversion_action.status
            FROM conversion_action''',
        'conversion_metrics':f'''SELECT campaign.id, segments.conversion_action,
            metrics.all_conversions, metrics.all_conversions_value FROM campaign WHERE {where}''',
        'assets':f'''SELECT campaign.id, ad_group_ad_asset_view.asset,
            ad_group_ad_asset_view.performance_label, ad_group_ad_asset_view.policy_summary.approval_status, asset.type, metrics.impressions,
            metrics.clicks FROM ad_group_ad_asset_view WHERE {where}''',
        'budgets':f'''SELECT campaign.id, campaign_budget.amount_micros,
            campaign.target_roas.target_roas, campaign.bidding_strategy_type,
            campaign.selective_optimization.conversion_actions
            FROM campaign WHERE {APP_FILTER}''',
        'changes':f'''SELECT change_event.change_date_time, change_event.change_resource_name,
            change_event.change_resource_type, change_event.resource_change_operation,
            change_event.changed_fields FROM change_event
            WHERE change_event.change_date_time >= '{today-timedelta(days=29)}'
            AND change_event.change_date_time < '{today+timedelta(days=1)}'
            ORDER BY change_event.change_date_time DESC LIMIT 10000''',
    }
    period_start, period_end = date.fromisoformat(start), date.fromisoformat(end)
    prior_end = period_start - timedelta(days=1)
    prior_start = prior_end - (period_end-period_start)
    queries['prior_assets'] = queries['assets'].replace(f"BETWEEN '{start}' AND '{end}'",f"BETWEEN '{prior_start}' AND '{prior_end}'")
    data, status = {}, {}
    for key, query in queries.items():
        try:
            data[key] = list(reader.search(cid,query))
            status[key] = {'status':'available', 'rows':len(data[key])}
            if key == 'changes':
                status[key]['note'] = 'Account-level changes over the past 29 days; not filtered to app campaigns. Actor identifiers omitted.'
                status[key]['possibly_truncated'] = len(data[key]) == 10000
        except Exception:
            status[key] = {'status':'unavailable', 'message':'Query failed; check access and API field compatibility. No zero values substituted.'}
    report['sources'] = status
    report['changes'] = data.get('changes')
    app_by_campaign = {r['id']:r['app_id'] for r in report['campaigns']}
    definition_rows = data.get('conversion_definitions')
    if definition_rows is not None and 'budgets' in data:
        canonical = {'campaign_goal_selection':sorted([{'id':str(r['campaign']['id']), 'actions':sorted(r['campaign'].get('selectiveOptimization',{}).get('conversionActions',[]))} for r in data['budgets']],key=lambda x:x['id']),
                     'definitions':sorted(definition_rows,key=lambda x:x['conversionAction']['resourceName']),
                     'install_mapping':{k:v.get('install_actions',[]) for k,v in settings.apps.items()}}
        report['attribution_definition'] = hashlib.sha256(json.dumps(canonical,sort_keys=True).encode()).hexdigest()
    payload = dict(customer_id=cid, currency=report['currency'], timezone=report['timezone'],
        start=start, end=end, fetched_at=report['fetched_at'], demo=False,
        attribution_definition=report.get('attribution_definition','unknown'), value_basis=report['value_basis'])
    # Campaign/date rows are already unsegmented: costs appear exactly once per date.
    payload['daily'] = [dict(campaign_id=str(r['campaign']['id']),date=r['segments']['date'],
        spend=int(r.get('metrics',{}).get('costMicros',0))/1e6,
        conversions=float(r.get('metrics',{}).get('conversions',0)),
        conversion_value=float(r.get('metrics',{}).get('conversionsValue',0))) for r in daily_rows if 'date' in r.get('segments',{})]
    installs = defaultdict(float)
    for r in data.get('country_installs',[]):
        campaign = str(r['campaign']['id'])
        allowed = settings.apps.get(app_by_campaign.get(campaign,''),{}).get('install_actions',[])
        if r['segments']['conversionAction'] in allowed:
            installs[(campaign,str(r['userLocationView']['countryCriterionId']))] += float(r.get('metrics',{}).get('conversions',0))
    countries = []
    for r in data.get('countries',[]):
        campaign, country = str(r['campaign']['id']), str(r['userLocationView']['countryCriterionId'])
        mapped = settings.apps.get(app_by_campaign.get(campaign,''),{}).get('install_actions',[])
        m = r.get('metrics',{})
        countries.append(dict(campaign_id=campaign,country=country,spend=int(m.get('costMicros',0))/1e6,
            conversions=float(m.get('conversions',0)),conversion_value=float(m.get('conversionsValue',0)),
            installs=installs[(campaign,country)] if mapped and status['country_installs']['status']=='available' else None,
            install_action=';'.join(mapped) if mapped else None))
    grouped_countries = {}
    for row in countries:
        key = (row['campaign_id'],row['country'])
        if key not in grouped_countries:
            grouped_countries[key] = row
        else:
            for metric in ('spend','conversions','conversion_value'):
                grouped_countries[key][metric] += row[metric]
            # Install totals were joined at campaign/country, not repeated per location type.
    payload['countries'] = list(grouped_countries.values())
    definitions = {r['conversionAction']['resourceName']:r['conversionAction'] for r in definition_rows or []}
    conversions = []
    for row in data.get('conversion_metrics',[]):
        action = row['segments']['conversionAction']
        definition = definitions.get(action)
        if not definition:
            continue
        m = row.get('metrics',{})
        conversions.append(dict(action_id=action,campaign_id=str(row['campaign']['id']),category=definition.get('category','UNKNOWN'),
            source=definition.get('type','UNKNOWN'),primary=definition.get('primaryForGoal',False),
            count=float(m.get('allConversions',0)),value=float(m.get('allConversionsValue',0)),currency=report['currency'],
            window_days=int(definition.get('clickThroughLookbackWindowDays',0)),
            event_key=definition.get('appId','')+':'+definition.get('firebaseSettings',{}).get('eventName','') if definition.get('firebaseSettings',{}).get('eventName') else None))
    payload['conversions'] = conversions
    # Assets may appear in more than one ad: aggregate delivery at campaign/asset level.
    previous_assets = defaultdict(lambda: {'impressions':0,'clicks':0})
    for r in data.get('prior_assets',[]):
        key = (str(r['campaign']['id']),r['adGroupAdAssetView']['asset'])
        for metric in ('impressions','clicks'):
            previous_assets[key][metric] += int(r.get('metrics',{}).get(metric,0))
    assets = {}
    for r in data.get('assets',[]):
        campaign = str(r['campaign']['id'])
        view = r['adGroupAdAssetView']
        key = (campaign,view['asset'])
        a = assets.setdefault(key,dict(campaign_id=campaign,asset_id=view['asset'],type=r.get('asset',{}).get('type','UNKNOWN'),
            label=view.get('performanceLabel'),policy=view.get('policySummary',{}).get('approvalStatus'),
            prior_impressions=previous_assets[key]['impressions'],prior_clicks=previous_assets[key]['clicks'],
            comparable_periods=status['prior_assets']['status']=='available',current_impressions=0,current_clicks=0))
        if a['policy'] != view.get('policySummary',{}).get('approvalStatus'):
            a['policy'] = 'MIXED'
        if a['label'] != view.get('performanceLabel'):
            a['label'] = 'MIXED'
        a['current_impressions'] += int(r.get('metrics',{}).get('impressions',0))
        a['current_clicks'] += int(r.get('metrics',{}).get('clicks',0))
    payload['assets'] = list(assets.values())
    budgets = {str(r['campaign']['id']):r for r in data.get('budgets',[])}
    for c in report['campaigns']:
        b = budgets.get(c['id'],{})
        c['daily_budget'] = int(b['campaignBudget'].get('amountMicros',0))/1e6 if 'campaignBudget' in b else None
        c['target_roas'] = b.get('campaign',{}).get('targetRoas',{}).get('targetRoas')
        c['bid_strategy_type'] = b.get('campaign',{}).get('biddingStrategyType')
    report['analysis_input'] = payload
    report['analysis'] = analyze(Bundle.model_validate(payload),today=today)
