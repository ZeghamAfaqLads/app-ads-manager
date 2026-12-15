"""Offline analytics, private profiles and scheduler-friendly local monitoring."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .analytics import Bundle, analyze, compare


def execute(args, get_store, sync):
    db = get_store(args.demo)
    if args.action == 'schema':
        return Bundle.model_json_schema()
    if args.action == 'history':
        return db.history(args.limit)
    if args.action == 'compare':
        history = db.history(200)
        current = db.get(args.report_id) if args.report_id else (history[0] if history else None)
        previous = db.get(args.previous_id) if args.previous_id else next((r for r in history if current and r['id'] != current['id']),None)
        if current is None or previous is None:
            raise ValueError('Two saved reports are required; use --report-id and --previous-id to select them')
        result = compare(current,previous)
        result.update(current_report_id=current['id'],previous_report_id=previous['id'])
        return result
    if args.action == 'analyze':
        if args.input is None:
            raise ValueError('analyze requires --input with a normalized aggregate JSON bundle')
        bundle = Bundle.model_validate_json(Path(args.input).read_text(encoding='utf-8'))
        if bundle.demo != args.demo:
            raise ValueError('Demo input requires --demo; live input must not use --demo')
        result = analyze(bundle)
        result['analysis_id'] = db.save_analysis(result)
        return result
    if args.action == 'analysis':
        return db.latest_analysis() or {'empty':True}
    if args.action in ('profiles','sync-all','monitor-all','schedule-plan'):
        if args.profiles is None:
            raise ValueError('Supply --profiles with your private profiles configuration path')
        from .profiles import load_profiles, portfolio, sync_profiles
        if args.action == 'profiles':
            return portfolio(args.profiles)
        if args.demo:
            raise ValueError('Multi-account sync and scheduling do not accept --demo')
        if args.action in ('sync-all','monitor-all'):
            return sync_profiles(args.profiles,monitor=args.action=='monitor-all')
        load_profiles(args.profiles)
        return {'active':False, 'command':[sys.executable,'-m','sellbird.app_ads.advanced_cli','monitor-all','--profiles',str(Path(args.profiles).resolve())],
                'instructions':'Run this command once per day using your OS scheduler under the same user. Configure the scheduler timezone explicitly. No scheduler or external alerts were activated.'}
    if args.action == 'outcome':
        if args.report_id is None or args.position is None or args.outcome_status is None or args.note is None:
            raise ValueError('outcome requires --report-id, --position, --outcome-status and --note')
        return db.record_outcome(args.report_id,args.position,args.outcome_status,args.note)
    if args.action == 'outcomes':
        return db.outcomes()
    if args.action == 'monitor':
        if args.demo:
            raise ValueError('monitor does not accept --demo')
        report = sync()
        analysis = report.get('analysis',{})
        source_status = report.get('sources',{})
        required = ('conversion_definitions','conversion_metrics')
        if any(source_status.get(key,{}).get('status') != 'available' for key in required):
            return {'status':'incomplete', 'events':[], 'message':'Tracking source unavailable; existing alert state retained.', 'google_ads_changed':False}
        alerts = []
        for r in analysis.get('tracking',{}).get('rows',[]):
            alerts.append({'key':f"{report['customer_id']}:tracking:{r.get('action_id',r.get('campaign_id','account'))}:{r['kind']}", 'finding':r})
        for r in analysis.get('anomalies',{}).get('rows',[]):
            alerts.append({'key':f"{report['customer_id']}:spend:{r['date']}", 'finding':r})
        return {'status':'checked', 'report_id':report['id'], 'events':db.alert_transitions(alerts,
            observed_at=datetime.now(timezone.utc).isoformat(),cooldown_hours=args.cooldown_hours),
            'delivery':'local_stdout_only', 'google_ads_changed':False}
    raise ValueError('Unknown advanced action')


if __name__ == '__main__':
    from .plugin import main
    main()
