# Advanced app campaign review

This extension adds analytical code, an authenticated dashboard, private account profiles, and a scheduler-friendly run-once worker. It never changes Google Ads delivery. All supplied examples are invented; no campaign figures, customer profiles, or credentials belong in this repository.

## Capability coverage

| Feature | Implemented behavior | Required inputs / limits |
| --- | --- | --- |
| Multi-account profiles | Isolated account homes, dashboard account selector, `profiles`, `sync-all` | Per-account local configuration and authorized credentials |
| History and comparison | Immutable dated detailed snapshots, `history`, `compare` | Comparable account, currency, attribution and value metadata; overlapping windows explicitly labeled |
| Tracking audit | Zero purchase-value checks, missing currency, possible overlapping event goals | Conversion metadata and event values; this does not inspect app source code |
| Country reporting | Physical-user country IDs, spend, mapped installs, CPI, CPA, reported ROAS | Optional Google Ads country and separate conversion-action queries |
| Creative review | Asset delivery and labels; conservative CTR-decline fatigue signal and draft test briefs | Current and prior equal asset periods are queried; insufficient exposure produces no fatigue claim |
| Budget pacing and alerts | Completed-day weekday comparisons, complete-month linear projection, local alert state and cooldown/recovery | Three prior matched weekdays; complete month data and explicit budget for pacing |
| Change history | Read-only account-level change events, without actor identifiers | Past 29 days; query failures and potential 10,000-row truncation explicitly shown |
| Revenue reconciliation | Differences between imported and source aggregate totals | Compatible period, currency and value basis; no direct AdMob or subscription-provider connector included |
| Cohorts and retention | D0/D7/D30 ROAS, supplied retention counts, sampled payback horizon | Attributed, deduplicated install cohorts and mature cumulative revenue |
| Forecasting | Median D7-to-D30 multiplier with chronological holdout MAE | Six mature daily cohorts; simple baseline, not a production-calibrated lifetime model |
| Conversion-delay estimates | Grouped historical revision multiplier and nowcast scenarios | Five independent observed/final pairs per metric and age; no probability intervals |
| Marginal budget planning | Greedy divisible-block allocation with fixed budget ceiling | Supplied diminishing marginal-response curves; linear within blocks; no promised uplift |
| Incrementality | Approximate independent-user two-arm experiment sizing | Baseline rate, MDE; alpha .05, power .8; no clustered-geo power model or experiment launch |
| Funnel diagnosis | Sequential unique-user transition and dropoff rates | Ordered, monotonic, consent-compatible aggregate funnel stages |
| Ad-load tradeoffs | Cohort exposure, retention and revenue per install | Descriptive only; experiments needed for causality |
| Cross-channel view | Separate normalized channel rows and ratios | Compatible data supplied externally; overlapping attributed revenue is not summed |
| Release monitoring | Release annotations and complete seven-day before/after spend windows | No automatic crash-provider integration or causal attribution |
| Recommendation outcomes | Append-only local plan/implementation/measurement notes | Explicit CLI action, separate from review decisions and campaign execution |
| Privacy | Aggregate schemas, ignored private files, local databases, no automatic outbound notification | User must authorize destinations before sharing a report |

## Run analytical examples offline

Install with the existing project instructions. Use a private application home. Run:

```bash
app-ads analyze --input examples/appads.analytics.demo.json --demo
app-ads analysis --demo
app-ads schema
```

The first command validates the full aggregate schema and saves analysis to the **separate demo database**. The dashboard shows saved imported analysis even without a campaign report. The checked-in schema documents every supported field; `app-ads schema` regenerates it from the runtime model. Unknown required values must be absent/null, never invented zeros. Installs require an explicit `install_action`. Field order in `funnels[].stages` defines the funnel sequence.

For real aggregate exports, normalize them to this schema, set `demo:false`, and use `app-ads analyze --input /private/path/input.json` without `--demo`. `start`, `end`, `fetched_at`, timezone, currency, attribution definition and value basis must describe the data. Do not mix currencies or overlapping revenue sources. Cohort revenues are cumulative, not daily increments. Daily observations must fall within the report period and be unique by campaign/date. Historical revision pairs are grouped by `metric_key` and age. Budget increments are pairs of additional spend and value for each next block, not cumulative totals.

## Configure multiple accounts

Copy `appads.profiles.example.json` to **private** `appads.profiles.local.json` in the dashboard home. Each profile maps a short label to a directory, resolved relative to that file (absolute paths also work). Each directory holds its own `appads.local.json`, `.env` and `data/` storage. Never commit those directories; put them outside the source checkout. Each profile must have a distinct customer ID and distinct home.

```bash
app-ads profiles --profiles /private/path/appads.profiles.local.json
app-ads sync-all --profiles /private/path/appads.profiles.local.json
app-ads monitor-all --profiles /private/path/appads.profiles.local.json
```

Credentials are loaded from each profile's `.env` without changing the process environment; existing environment values take precedence. One account's sync failure does not stop other accounts or delete its previous snapshot. Portfolio output keeps accounts and currencies separate. The dashboard's account selector only resolves configured profile names; it never accepts arbitrary home paths from HTTP requests.

## Review history and outcomes

```bash
app-ads history --limit 20
app-ads compare --report-id CURRENT_REPORT_ID --previous-id PREVIOUS_REPORT_ID
app-ads outcome --report-id REPORT_ID --position 0 --outcome-status planned --note "Verify purchase currency and value"
app-ads outcomes
```

A comparison between two refreshes of the same period is a snapshot revision, not performance growth. Different but overlapping rolling windows are also not independent performance periods. Missing campaign rows are not proof of deletion. Legacy snapshots without comparable measurement metadata cannot produce a trusted comparison. Outcome notes record a user's description of externally implemented changes; they never execute or verify a Google Ads mutation.

## Local monitoring and scheduling

`app-ads monitor` refreshes the current home and emits local tracking/spend alert events as JSON. `monitor-all` refreshes configured profiles and emits per-account tracking/spend alerts. Alert states include active and recovered, with a 24-hour default cooldown. Missing tracking sources retain existing alert state rather than generating a false recovery. No emails, webhooks or social messages are sent.

```bash
app-ads schedule-plan --profiles /private/path/appads.profiles.local.json
```

This returns a scheduler command as an argument array and **active:false**. It does not install a cron job or claim a hosted scheduler is running. Run the resulting command using an OS scheduler under the same user, with explicit timezone and non-overlapping executions. Complete a successful live sync first. Keep scheduling and any external notification destination separate from campaign mutation permissions.

## Live query boundaries

The default reporting period is now 30 days, excluding the configured lag. A detailed sync retains essential campaign and mapped-install reporting. Additional queries for country, conversion definitions/values, assets, budgets/targets, and changes are independent; failed optional queries have explicit unavailable coverage. The application retries selected transient read failures at most three times, buffering each complete stream so a retry cannot duplicate partial rows. It does not retry authentication failures or print provider exception dumps.

Official field/query references used for implementation:
- https://developers.google.com/google-ads/api/docs/app-campaigns/reporting
- https://developers.google.com/google-ads/api/fields/v26/user_location_view
- https://developers.google.com/google-ads/api/fields/v26/ad_group_ad_asset_view
- https://developers.google.com/google-ads/api/fields/v26/conversion_action
- https://developers.google.com/google-ads/api/docs/change-event

Optional SDK/field compatibility still needs a successful authorized live test. Native AdMob/subscription ingestion, automatic cohort attribution, calibrated long-horizon LTV, trained response curves, clustered geo experiments, external alert delivery, and automated campaign mutations are not implemented by this change. Their export-driven analytical prerequisites are covered above; do not label them connected or production-ready.
