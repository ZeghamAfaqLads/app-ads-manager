"""Google Ads SDK adapter exposing only SearchStream reads."""
from datetime import datetime
from zoneinfo import ZoneInfo
from .core import report

APP_FILTER = """campaign.advertising_channel_type = 'MULTI_CHANNEL'
AND campaign.advertising_channel_sub_type IN
('APP_CAMPAIGN', 'APP_CAMPAIGN_FOR_ENGAGEMENT', 'APP_CAMPAIGN_FOR_PRE_REGISTRATION')"""


class Reader:
    def __init__(self, client):
        self.service = client.get_service('GoogleAdsService')

    @classmethod
    def from_env(cls):
        import os
        from google.ads.googleads.client import GoogleAdsClient
        # Explicit allowlist avoids loading arbitrary config files or logging secrets.
        required = ('developer_token', 'client_id', 'client_secret', 'refresh_token')
        missing = [key for key in required if not os.getenv('GOOGLE_ADS_' + key.upper())]
        if missing:
            raise ValueError('Missing environment variables: ' + ', '.join('GOOGLE_ADS_' + x.upper() for x in missing))
        config = {key: os.environ['GOOGLE_ADS_' + key.upper()] for key in required}
        config['use_proto_plus'] = True
        if os.getenv('GOOGLE_ADS_LOGIN_CUSTOMER_ID'):
            from .core import customer_id
            config['login_customer_id'] = customer_id(os.environ['GOOGLE_ADS_LOGIN_CUSTOMER_ID'])
        return cls(GoogleAdsClient.load_from_dict(config))

    def search(self, cid, query):
        from google.protobuf.json_format import MessageToDict
        for batch in self.service.search_stream(customer_id=cid, query=query, timeout=60):
            for row in batch.results:
                yield MessageToDict(row._pb)

    def fetch(self, settings):
        account = next(self.search(settings.customer_id,
            'SELECT customer.currency_code, customer.time_zone FROM customer LIMIT 1'))['customer']
        today = datetime.now(ZoneInfo(account['timeZone'])).date()
        start, end = settings.period(today)
        where = f"{APP_FILTER} AND segments.date BETWEEN '{start}' AND '{end}'"
        rows = list(self.search(settings.customer_id, f"""SELECT campaign.id, campaign.name,
            campaign.status, campaign.app_campaign_setting.app_id, segments.date,
            metrics.cost_micros, metrics.impressions, metrics.clicks,
            metrics.conversions, metrics.conversions_value FROM campaign WHERE {where}"""))
        installs = list(self.search(settings.customer_id, f"""SELECT campaign.id,
            segments.conversion_action, metrics.conversions FROM campaign WHERE {where}"""))
        return report(rows, installs, settings, start, end,
                      currency=account['currencyCode'], timezone=account['timeZone'])
