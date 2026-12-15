# Google Ads setup

## Credentials

1. Obtain a Google Ads API developer token with access appropriate for the account you will report on.
2. Create a Google Cloud OAuth client and authorize a Google account with access to your Ads customer. Use a Google Ads **Read-only** account role for this reporting version. OAuth scopes themselves do not provide a read-only Ads scope.
3. Generate a refresh token using Google's documented OAuth flow. Keep it local.
4. Copy `.env.example` to `.env` and fill `GOOGLE_ADS_DEVELOPER_TOKEN`, `GOOGLE_ADS_CLIENT_ID`, `GOOGLE_ADS_CLIENT_SECRET`, and `GOOGLE_ADS_REFRESH_TOKEN`. Set `GOOGLE_ADS_LOGIN_CUSTOMER_ID` only when accessing a client through a manager account. Credentials are loaded only for an explicit live sync. An existing process environment takes precedence over `.env`.

Official guides:
- https://developers.google.com/google-ads/api/docs/get-started/introduction
- https://developers.google.com/google-ads/api/docs/oauth/single-user-authentication
- https://developers.google.com/google-ads/api/docs/client-libs/python/configuration
- https://developers.google.com/google-ads/api/docs/app-campaigns/reporting

## App mapping

Copy `appads.example.json` to `appads.local.json` in the Sellbird home (the checkout directory by default). Replace the sample customer ID and app package IDs. Replace the nonnumeric conversion action placeholder with a real action ID or remove that list entry. Targets and minimum spend are **examples**, in your account currency. Set them to your actual business targets.

The integration retrieves all app campaigns in that customer account. The `apps` mapping supplies targets and install measurement; it is not a campaign filter. If you manage multiple customer accounts, use a separate `SELLBIRD_HOME` and configuration for each account. Reports never combine currencies or customers.

`install_actions` contains full resource names for **primary install conversions**, for example `customers/1234567890/conversionActions/987654321`. Get these names from your account's conversion action configuration or an Ads API conversion action report. Choose one measurement source per install event; mapping duplicate Firebase/Google Play actions can double count. Secondary install actions are not included because this version uses `metrics.conversions`. No mapping means installs/CPI are unknown, never an assumed zero or total conversions relabeled as installs. iOS SKAdNetwork reporting is not implemented.

CPA uses all primary conversions selected in the account, which may mix different outcomes. Use a CPA target only when that conversion mix matches your objective. Conversion-value ROAS uses values as reported by Ads; these may include configured proxy values, not actual revenue. Subscription revenue, retention, LTV and AdMob revenue imports require your existing measurement setup and are not pulled separately.

## Reporting

```bash
app-ads sync
app-ads report
sellbird dashboard
```

Open the private dashboard link, then `/static/app-ads.html`. The report shows its date range, currency, account timezone and sync timestamp. It remains a snapshot until you sync again. Reports are saved only after both campaign and conversion-action requests finish successfully; an API failure retains the last successful report.

`days` is the number of reporting days. `lag_days: 3` excludes today and the preceding three days, using the Ads account timezone. It does not guarantee all late conversions have arrived. The rules require minimum spend and sample size; they do not predict campaign performance. Spending without conversions triggers a tracking review, never an automatic pause.

Scheduled reports: use Task Scheduler on Windows, cron on Linux/macOS, or another scheduler to run the absolute path to your virtual environment's `app-ads sync` once daily. Set `SELLBIRD_HOME` explicitly and use the same OS user as your local setup. The process exits after each sync. This does not start Sellbird's outreach loop or send email.

## Review and access

```bash
app-ads review --report-id REPORT_ID --position 0 --decision reviewed
# For the separate demo database, add --demo.
```

`reviewed` and `dismissed` are final local review decisions for a recommendation within a report. The CLI and dashboard can record them. They are never approval to change an advertising account. This version exposes no Google Ads mutation method, resume control, or budget endpoint.

The dashboard owner can read reports and review recommendations. Sellbird's agent token is allowed to read `/api/app-ads/report`; its existing route policy blocks POST reviews. Hosted workspaces are refused because credentials belong to the local account, not a hosted tenant. All dashboard access uses upstream authentication. Campaign names are rendered as text, not HTML. Demo and live reports are held in different databases.

## Limits and upgrades

Offline validation used google-ads 35.2.0 (default API v26). The dependency is constrained to SDK major 35. The SDK is optional (`pip install -e ".[ads]"`) and uses its default API version. Keep it updated to a Google-supported SDK/API release. API access levels, quotas and field compatibility can cause live sync failures. This version is offline-tested; your first live sync is still required to validate credentials, query compatibility, and measurement setup. It has no automatic retries or background refresh. Use a single scheduled sync per account and do not publish local databases or credentials.

The original Sellbird Windows/Codex restrictions still apply to its AI outreach engine. This reporting module uses no AI engine and supports Python on Windows, Linux and macOS independently.

## Advanced reviews

See [Advanced app campaign review](app-ads-advanced.md) for detailed live query coverage, private account profiles, snapshot comparisons, analytical imports, cohort/forecast baselines, budget scenarios, local monitoring and dashboard insights. Features requiring additional provider data explicitly report missing inputs. Scheduling produces a plan; no scheduler or external notifications are activated automatically.
