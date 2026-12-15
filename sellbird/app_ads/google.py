"""Google Ads SDK adapter exposing only SearchStream reads."""
from datetime import datetime, timezone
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
        # Explicit allowlist avoids loading arbitrary config files or logging secrets.
        return cls.from_mapping(os.environ)

    @classmethod
    def from_mapping(cls, values):
        from google.ads.googleads.client import GoogleAdsClient
        required = ('developer_token', 'client_id', 'client_secret', 'refresh_token')
        missing = [key for key in required if not values.get('GOOGLE_ADS_' + key.upper())]
        if missing:
            raise ValueError('Missing environment variables: ' + ', '.join('GOOGLE_ADS_' + x.upper() for x in missing))
        config = {key: values['GOOGLE_ADS_' + key.upper()] for key in required}
        config['use_proto_plus'] = True
        if values.get('GOOGLE_ADS_LOGIN_CUSTOMER_ID'):
            from .core import customer_id
            config['login_customer_id'] = customer_id(values['GOOGLE_ADS_LOGIN_CUSTOMER_ID'])
        return cls(GoogleAdsClient.load_from_dict(config))

    def search(self, cid, query):
        from google.protobuf.json_format import MessageToDict
        from google.api_core.exceptions import ServiceUnavailable, DeadlineExceeded, TooManyRequests
        import time
        for attempt in range(3):
            try:
                # Buffer a whole read before exposing rows: retries cannot duplicate partial results.
                result = [MessageToDict(row._pb) for batch in self.service.search_stream(
                    customer_id=cid, query=query, timeout=60) for row in batch.results]
                yield from result
                return
            except (ServiceUnavailable, DeadlineExceeded, TooManyRequests):
                if attempt == 2:
                    raise
                time.sleep(2 ** attempt)

    def fetch(self, settings, detailed=False):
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
        result = report(rows, installs, settings, start, end,
                        currency=account['currencyCode'], timezone=account['timeZone'])
        result['fetched_at'] = datetime.now(timezone.utc).isoformat()
        result['value_basis'] = 'google_ads_attributed_conversion_value'
        if detailed:
            from copy import deepcopy
            from .live_details import enrich
            candidate = deepcopy(result)
            try:
                enrich(self, candidate, rows, settings, today)
                result = candidate
            except Exception:
                # Optional normalization must never destroy the essential successful read.
                result['sources'] = {'advanced_processing':{'status':'unavailable',
                    'message':'Advanced data could not be normalized. Essential campaign report retained; validate source schema.'}}
        import hashlib
        import json
        result['id'] = hashlib.sha256(json.dumps(result,sort_keys=True,allow_nan=False).encode()).hexdigest()[:20]
        return result
