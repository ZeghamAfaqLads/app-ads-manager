"""Invented sample data; never mixed into a live customer database."""
from datetime import date
from .core import Settings, report


def demo_report():
    settings = Settings('0000000000', apps={
        'demo.gps': {'target_cpi': 1, 'install_actions': ['customers/0000000000/conversionActions/1']},
        'demo.video': {'target_cpa': 5, 'target_roas': 1.5}})
    rows = [dict(campaign=dict(id='1', name='GPS · sample installs', status='ENABLED',
                appCampaignSetting={'appId': 'demo.gps'}), metrics=dict(costMicros='240000000',
                impressions='32000', clicks='900', conversions=100, conversionsValue=75)),
            dict(campaign=dict(id='2', name='AI Video · sample purchases', status='ENABLED',
                appCampaignSetting={'appId': 'demo.video'}), metrics=dict(costMicros='600000000',
                impressions='50000', clicks='1300', conversions=60, conversionsValue=500))]
    installs = [dict(campaign={'id': '1'}, segments={'conversionAction':
        'customers/0000000000/conversionActions/1'}, metrics={'conversions': 100})]
    return report(rows, installs, settings, *settings.period(date.today()), demo=True)
