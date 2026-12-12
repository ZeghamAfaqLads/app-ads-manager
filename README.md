# App Ads Manager

Google Ads app campaign reporting and recommendation reviews, built on [Sellbird](https://github.com/ethanplusai/sellbird).

This fork adds a read-only Google Ads integration for GPS, Quran/Qibla, AI video and other apps. It preserves Sellbird's upstream history, license, and outreach features.

## What works

- Read Google Ads app campaign performance using the official Python SDK.
- Report spend, impressions, clicks, primary conversions, CPA and reported conversion-value ROAS.
- Calculate installs and CPI from the install conversion actions you explicitly map for each app.
- Separate apps, account currency, account timezone, and configurable reporting delay.
- Explainable rules for missing measurement, spend without conversions, high CPI/CPA and low ROAS.
- Store report snapshots and review decisions in a separate SQLite database.
- Dashboard at `/static/app-ads.html`, protected by Sellbird's existing dashboard sign-in.
- Invented demo data in a separate database. No credentials required for demo mode.

**Google Ads writes are not implemented.** Reviewing a recommendation records your decision locally; it never changes Google Ads. Automated creative generation, asset-level reporting, campaign creation, budget updates, and bidding changes remain future work. Recommendations are deterministic rules, not AI predictions.

## Quick start

Python 3.11+:

```bash
git clone https://github.com/ZeghamAfaqLads/app-ads-manager.git
cd app-ads-manager
python -m venv .venv
# macOS/Linux:
source .venv/bin/activate
# Windows PowerShell instead: .venv\Scripts\Activate.ps1
python -m pip install -e ".[ads,dev]"
app-ads sync --demo
app-ads report --demo
sellbird dashboard
```

Open the private dashboard link printed by Sellbird, then visit `/static/app-ads.html` on that same origin. Enable **Show invented demo data** to preview. You do not need a mailbox, Claude, Codex, or the outreach heartbeat to use this reporting module.

For live reports, follow [Google Ads setup](docs/app-ads.md). Run `app-ads sync` manually or with your operating system scheduler. `sellbird ads` provides the same commands.

## Validation

```bash
python -m pytest tests/test_app_ads.py
```

Live API calls require your own Google Ads credentials and account access. Offline tests use fixtures and mocked SDK responses; they do not verify your account's conversion configuration or Google Ads access.

## Upstream and license

Derived from Sellbird by its contributors. Retains **AGPL-3.0-only**, [LICENSE](LICENSE), and [NOTICE](NOTICE). This is an independent fork, not an official Sellbird or Google product. Upstream outreach documentation is retained in [the original README](docs/UPSTREAM_README.md) and the existing `docs/` folder; relative links in the archived README are relative to the original repository root.
