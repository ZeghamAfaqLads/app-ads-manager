"""Read-only decision support over validated, aggregate data. No account mutations."""
from __future__ import annotations

from datetime import date, timedelta
from math import ceil
from statistics import median
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from .core import ratio


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Metric(Model):
    campaign_id: str
    spend: FiniteFloat = Field(ge=0)
    conversions: FiniteFloat | None = Field(default=None, ge=0)
    conversion_value: FiniteFloat | None = None
    installs: FiniteFloat | None = Field(default=None, ge=0)
    install_action: str | None = None
    impressions: int | None = Field(default=None, ge=0)
    clicks: int | None = Field(default=None, ge=0)

    @model_validator(mode='after')
    def install_mapping(self):
        if self.installs is not None and not self.install_action:
            raise ValueError('install_action is required for known installs')
        return self


class Country(Metric):
    country: str


class Channel(Metric):
    channel: str


class Daily(Metric):
    date: date
    complete: bool = True


class Conversion(Model):
    action_id: str
    campaign_id: str | None = None
    category: str
    source: str
    primary: bool
    count: FiniteFloat | None = Field(default=None, ge=0)
    value: FiniteFloat | None = None
    currency: str | None = None
    event_key: str | None = None
    window_days: int | None = Field(default=None, ge=0)


class Asset(Model):
    asset_id: str
    campaign_id: str
    type: str
    label: str | None = None
    policy: str | None = None
    prior_impressions: int = Field(default=0, ge=0)
    prior_clicks: int = Field(default=0, ge=0)
    current_impressions: int = Field(default=0, ge=0)
    current_clicks: int = Field(default=0, ge=0)
    comparable_periods: bool = False

    @model_validator(mode='after')
    def counts(self):
        if self.prior_clicks > self.prior_impressions or self.current_clicks > self.current_impressions:
            raise ValueError('Asset clicks cannot exceed impressions')
        return self


class Cohort(Model):
    cohort_id: str
    campaign_id: str
    installed: date
    age_days: int = Field(ge=0)
    installs: int = Field(gt=0)
    spend: FiniteFloat = Field(gt=0)
    revenue_d0: FiniteFloat | None = None
    revenue_d7: FiniteFloat | None = None
    revenue_d30: FiniteFloat | None = None
    retained_d7: int | None = Field(default=None, ge=0)
    retained_d30: int | None = Field(default=None, ge=0)
    ad_impressions_per_user: FiniteFloat | None = Field(default=None, ge=0)

    @model_validator(mode='after')
    def maturity(self):
        for day in (7, 30):
            if self.age_days < day and (getattr(self, f'revenue_d{day}') is not None or getattr(self, f'retained_d{day}') is not None):
                raise ValueError(f'D{day} observations require a mature cohort')
            retained = getattr(self, f'retained_d{day}')
            if retained is not None and retained > self.installs:
                raise ValueError('Retained users exceed installs')
        return self


class Funnel(Model):
    campaign_id: str
    stages: dict[str, int]
    sequential_unique_users: bool

    @model_validator(mode='after')
    def counts(self):
        values = list(self.stages.values())
        if any(x < 0 for x in values):
            raise ValueError('Funnel counts must be nonnegative')
        if self.sequential_unique_users and any(b > a for a, b in zip(values, values[1:])):
            raise ValueError('A sequential unique-user funnel cannot increase')
        return self


class Nowcast(Model):
    metric_key: str
    age_days: int = Field(ge=0)
    observed: FiniteFloat = Field(ge=0)


class Revision(Model):
    metric_key: str
    age_days: int = Field(ge=0)
    observed: FiniteFloat = Field(gt=0)
    final: FiniteFloat = Field(gt=0)
    cohort_date: date


class Curve(Model):
    campaign_id: str
    increments: list[tuple[FiniteFloat, FiniteFloat]]
    # Each pair is additional spend and additional value for that next spend block.
    evidence: Literal['experiment', 'observational_model']

    @model_validator(mode='after')
    def diminishing(self):
        if not self.increments or any(cost <= 0 or value < 0 for cost, value in self.increments):
            raise ValueError('Budget blocks require positive cost and nonnegative value')
        returns = [value / cost for cost, value in self.increments]
        if any(b > a for a, b in zip(returns, returns[1:])):
            raise ValueError('Budget blocks must have nonincreasing marginal returns')
        return self


class Reconciliation(Model):
    period: str
    source: str
    currency: str
    source_value: FiniteFloat
    imported_value: FiniteFloat
    same_basis: bool


class Experiment(Model):
    baseline_rate: FiniteFloat = Field(gt=0, lt=1)
    relative_mde: FiniteFloat = Field(gt=0)
    alpha: Literal[0.05] = 0.05
    power: Literal[0.8] = 0.8

    @model_validator(mode='after')
    def valid_rate(self):
        if self.baseline_rate * (1 + self.relative_mde) >= 1:
            raise ValueError('Expected treatment rate must be below one')
        return self


class Release(Model):
    date: date
    version: str
    note: str


class Bundle(Model):
    schema_version: Literal[1] = 1
    customer_id: str = Field(pattern=r'^\d{10}$')
    currency: str = Field(pattern=r'^[A-Z]{3}$')
    timezone: str
    start: date
    end: date
    fetched_at: str
    attribution_definition: str
    value_basis: str
    demo: bool = False
    countries: list[Country] = Field(default_factory=list)
    channels: list[Channel] = Field(default_factory=list)
    daily: list[Daily] = Field(default_factory=list)
    conversions: list[Conversion] = Field(default_factory=list)
    assets: list[Asset] = Field(default_factory=list)
    cohorts: list[Cohort] = Field(default_factory=list)
    funnels: list[Funnel] = Field(default_factory=list)
    revisions: list[Revision] = Field(default_factory=list)
    nowcasts: list[Nowcast] = Field(default_factory=list)
    curves: list[Curve] = Field(default_factory=list)
    reconciliations: list[Reconciliation] = Field(default_factory=list)
    releases: list[Release] = Field(default_factory=list)
    experiment: Experiment | None = None
    additional_budget: FiniteFloat | None = Field(default=None, gt=0)
    monthly_budget: FiniteFloat | None = Field(default=None, gt=0)
    # A budget applies to the complete month represented by daily observations.
    monthly_data_complete: bool = False
    anomaly_spend_multiplier: FiniteFloat = Field(default=2, gt=1)
    minimum_asset_impressions: int = Field(default=1000, gt=0)
    fatigue_ctr_ratio: FiniteFloat = Field(default=0.7, gt=0, lt=1)

    @model_validator(mode='after')
    def consistent(self):
        from zoneinfo import ZoneInfo
        from datetime import datetime
        ZoneInfo(self.timezone)
        stamp = datetime.fromisoformat(self.fetched_at)
        if stamp.tzinfo is None:
            raise ValueError('fetched_at must include a timezone')
        if self.start > self.end:
            raise ValueError('start must not exceed end')
        if any(not self.start <= r.date <= self.end for r in self.daily):
            raise ValueError('Daily rows must lie within the report period')
        for rows, fields in [(self.daily, ('campaign_id', 'date')), (self.countries, ('campaign_id', 'country')),
                             (self.assets, ('campaign_id', 'asset_id')), (self.cohorts, ('campaign_id', 'cohort_id')),
                             (self.cohorts, ('campaign_id', 'installed')), (self.revisions, ('metric_key', 'age_days', 'cohort_date'))]:
            keys = [tuple(getattr(row, key) for key in fields) for row in rows]
            if len(keys) != len(set(keys)):
                raise ValueError('Duplicate aggregate rows')
        return self


def section(rows=None, *, missing=None, note=None):
    return {'status': 'missing_data' if missing else 'available', 'rows': rows or [],
            'missing': missing, 'note': note}


def metrics(row):
    return dict(campaign_id=row.campaign_id, spend=row.spend, installs=row.installs,
                cpi=ratio(row.spend, row.installs), conversions=row.conversions,
                cpa=ratio(row.spend, row.conversions), conversion_value=row.conversion_value,
                roas=ratio(row.conversion_value, row.spend) if row.conversion_value is not None else None)


def compare(current, previous):
    keys = ('customer_id', 'currency', 'timezone', 'demo', 'attribution_definition', 'value_basis')
    mismatches = [key for key in keys if current.get(key) is None or current.get(key) != previous.get(key)]
    if mismatches:
        return section(missing='Comparable metadata required: ' + ', '.join(mismatches))
    start, end = date.fromisoformat(current['start']), date.fromisoformat(current['end'])
    pstart, pend = date.fromisoformat(previous['start']), date.fromisoformat(previous['end'])
    overlap = max(start, pstart) <= min(end, pend)
    equal = (end - start).days == (pend - pstart).days
    mode = 'snapshot_revision' if start == pstart and end == pend else 'overlapping_windows' if overlap else 'equal_periods' if equal else 'unequal_periods'
    old = {c['id']: c for c in previous['campaigns']}
    new = {c['id']: c for c in current['campaigns']}
    output = []
    for cid in sorted(old.keys() | new.keys()):
        before, after = old.get(cid), new.get(cid)
        row = {'campaign_id': cid, 'presence': 'continuing' if before and after else 'new' if after else 'absent_from_snapshot', 'changes': {}}
        if before and after:
            for key in ('spend', 'installs', 'conversions', 'conversion_value', 'cpi', 'cpa', 'roas'):
                a, b = before.get(key), after.get(key)
                row['changes'][key] = {'before': a, 'after': b, 'delta': b-a if a is not None and b is not None else None,
                    'relative_change': ratio(b-a, a) if a is not None and b is not None else None}
        output.append(row)
    result = section(output, note='Only equal, non-overlapping periods support period performance comparisons. Missing campaigns are not proof of removal.')
    result['comparison_type'] = mode
    result['trend_comparable'] = mode == 'equal_periods'
    return result


def tracking(rows):
    findings = []
    groups = {}
    for r in rows:
        if r.category.upper() in ('PURCHASE', 'SUBSCRIBE_PAID') and r.count and (r.value is None or r.value == 0):
            findings.append({'action_id': r.action_id, 'kind': 'purchase_value', 'evidence': {'count': r.count, 'value': r.value},
                'next_step': 'Verify event value, currency, actual transactions and imported value settings.', 'confidence': 'high'})
        if r.value and not r.currency:
            findings.append({'action_id': r.action_id, 'kind': 'missing_currency', 'confidence': 'high'})
        if r.primary and r.event_key:
            groups.setdefault((r.campaign_id, r.event_key), set()).add(r.action_id)
    for key, actions in groups.items():
        if len(actions) > 1:
            findings.append({'campaign_id': key[0], 'kind': 'possible_duplicate_goal', 'actions': sorted(actions),
                             'confidence': 'medium', 'next_step': 'Check whether these actions measure the same outcome.'})
    return section(findings) if rows else section(missing='Conversion action metadata and event values')


def cohorts(rows):
    output = []
    for r in rows:
        item = {'cohort_id': r.cohort_id, 'campaign_id': r.campaign_id, 'age_days': r.age_days, 'cpi': r.spend / r.installs}
        for age in (0, 7, 30):
            value = getattr(r, f'revenue_d{age}')
            item[f'roas_d{age}'] = ratio(value, r.spend) if value is not None else None
        for age in (7, 30):
            value = getattr(r, f'retained_d{age}')
            item[f'retention_d{age}'] = ratio(value, r.installs) if value is not None else None
        item['observed_payback_by_day'] = next((age for age in (0, 7, 30) if item[f'roas_d{age}'] is not None and item[f'roas_d{age}'] >= 1), None)
        output.append(item)
    return section(output, note='Payback is observed at sampled horizons; the exact breakeven day is unknown.') if rows else section(missing='Attributed install cohorts, cost and mature cumulative revenue')


def forecast(rows):
    output = []
    for campaign in sorted({r.campaign_id for r in rows}):
        samples = sorted((r for r in rows if r.campaign_id == campaign and r.revenue_d7 is not None and r.revenue_d7 > 0 and r.revenue_d30 is not None), key=lambda r:r.installed)
        if len(samples) < 6:
            output.append({'campaign_id': campaign, 'status': 'insufficient_data', 'required': 'At least six mature D7/D30 cohorts for chronological train/holdout evaluation'})
            continue
        training, holdout = samples[:-2], samples[-2:]
        multipliers = [r.revenue_d30 / r.revenue_d7 for r in training]
        factor = median(multipliers)
        errors = [abs(r.revenue_d7 * factor - r.revenue_d30) for r in holdout]
        output.append({'campaign_id': campaign, 'status': 'evaluated_baseline', 'model': 'median_D7_to_D30_multiplier',
                       'multiplier': factor, 'holdout_mae': sum(errors)/len(errors),
                       'training_cohorts': len(training), 'holdout_cohorts': len(holdout),
                       'historical_multiplier_range': [min(multipliers), max(multipliers)],
                       'predictions': [{'cohort_id': r.cohort_id, 'projected_revenue_d30': r.revenue_d7 * factor,
                                        'projected_roas_d30': r.revenue_d7 * factor/r.spend}
                                       for r in rows if r.campaign_id == campaign and 7 <= r.age_days < 30 and r.revenue_d7 is not None]})
    return section(output, note='Simple historical baseline, not a guaranteed LTV model. Historical range is not a confidence interval.') if rows else section(missing='Mature training and holdout cohorts')


def budget_plan(curves, available):
    if not curves or available is None:
        return section(missing='Additional budget and measured marginal spend/value blocks')
    remaining, positions, allocations = available, {c.campaign_id:0 for c in curves}, []
    if len(positions) != len(curves):
        raise ValueError('Each campaign must have one budget curve')
    while remaining > 0:
        choices = [(c, c.increments[positions[c.campaign_id]]) for c in curves if positions[c.campaign_id] < len(c.increments)]
        if not choices:
            break
        c, (cost, value) = max(choices, key=lambda x:x[1][1]/x[1][0])
        amount = min(cost, remaining)
        allocations.append({'campaign_id': c.campaign_id, 'additional_spend': amount, 'scenario_value': value * amount/cost,
                            'marginal_roas': value/cost, 'evidence': c.evidence})
        remaining -= amount
        positions[c.campaign_id] += 1
    return section(allocations, note=f'Scenario only; assumes divisible blocks and stable response curves. Unallocated budget: {remaining:.2f}. No campaign changes executed.')


def analyze(bundle: Bundle, *, today: date | None = None):
    import calendar
    from datetime import datetime
    from zoneinfo import ZoneInfo
    today = today or datetime.now(ZoneInfo(bundle.timezone)).date()
    out = {'schema_version': 1, 'customer_id': bundle.customer_id, 'currency': bundle.currency, 'timezone': bundle.timezone,
           'start': str(bundle.start), 'end': str(bundle.end), 'fetched_at': bundle.fetched_at, 'demo': bundle.demo,
           'google_ads_changed': False}
    out['tracking'] = tracking(bundle.conversions)
    out['cross_channel'] = section([{**metrics(r), 'channel':r.channel} for r in bundle.channels], note='Per-channel attributed values may overlap; no unique cross-channel revenue total is calculated.') if bundle.channels else section(missing='Compatible channel-level metrics and attribution definitions')
    out['countries'] = section([{**metrics(r), 'country':r.country} for r in sorted(bundle.countries, key=lambda x:x.spend, reverse=True)]) if bundle.countries else section(missing='Country-level campaign metrics')
    assets = []
    for r in bundle.assets:
        before, after = ratio(r.prior_clicks, r.prior_impressions), ratio(r.current_clicks, r.current_impressions)
        enough = min(r.prior_impressions, r.current_impressions) >= bundle.minimum_asset_impressions
        suspect = r.comparable_periods and enough and before is not None and before > 0 and after / before < bundle.fatigue_ctr_ratio
        assets.append({'asset_id':r.asset_id, 'campaign_id':r.campaign_id, 'type':r.type, 'policy':r.policy, 'label':r.label,
                       'prior_ctr':before, 'current_ctr':after, 'possible_fatigue':suspect,
                       'confidence':'medium' if suspect else 'insufficient_for_fatigue' if not (enough and r.comparable_periods) else 'descriptive'})
    out['creatives'] = section(assets, note='CTR decline is a fatigue signal, not proof; asset metrics overlap and are not additive.') if assets else section(missing='Asset delivery with comparable periods')
    out['cohorts'] = cohorts(bundle.cohorts)
    out['forecast'] = forecast(bundle.cohorts)
    out['budget_scenarios'] = budget_plan(bundle.curves, bundle.additional_budget)
    funnel_rows = []
    for f in bundle.funnels:
        stages = list(f.stages.items())
        funnel_rows.append({'campaign_id':f.campaign_id, 'sequential':f.sequential_unique_users,
                            'transitions':[{'from':a, 'to':b, 'rate':ratio(y,x) if f.sequential_unique_users else None,
                                            'dropoffs':x-y if f.sequential_unique_users else None}
                                           for (a,x),(b,y) in zip(stages,stages[1:])]})
    out['funnels'] = section(funnel_rows) if funnel_rows else section(missing='Sequential attributed unique-user funnel events')
    revisions = []
    for metric_key, age in sorted({(r.metric_key,r.age_days) for r in bundle.revisions}):
        samples = [r.final/r.observed for r in bundle.revisions if r.metric_key==metric_key and r.age_days==age]
        factor = median(samples) if len(samples)>=5 else None
        revisions.append({'metric_key':metric_key, 'age_days':age, 'sample_count':len(samples), 'multiplier':factor,
                          'historical_multiplier_range':[min(samples),max(samples)] if factor is not None else None,
                          'estimates':[{'observed':r.observed,'projected_final':r.observed*factor if factor is not None else None}
                                       for r in bundle.nowcasts if r.metric_key==metric_key and r.age_days==age]})
    out['conversion_delay'] = section(revisions, note='Historical median revision scenarios, grouped by metric and age. No observed totals are overwritten; ranges are not confidence intervals.') if revisions else section(missing='Historical observed/final revision pairs by metric and conversion age')
    recs = [{'source':r.source, 'period':r.period, 'currency':r.currency, 'difference':r.source_value-r.imported_value if r.same_basis and r.currency==bundle.currency else None,
             'status':'comparable' if r.same_basis and r.currency==bundle.currency else 'incomparable'} for r in bundle.reconciliations]
    out['reconciliation'] = section(recs) if recs else section(missing='Matched source and imported revenue, currency and value basis')
    days = {}
    for r in bundle.daily:
        if r.complete and r.date < today:
            days[r.date] = days.get(r.date,0) + r.spend
    anomalies = []
    for day, spend in sorted(days.items()):
        matches = [value for d,value in days.items() if d < day and d.weekday()==day.weekday()]
        if len(matches)>=3 and median(matches)>0 and spend > median(matches)*bundle.anomaly_spend_multiplier:
            anomalies.append({'date':str(day), 'kind':'spend_spike', 'spend':spend, 'matched_weekday_baseline':median(matches), 'threshold_multiplier':bundle.anomaly_spend_multiplier})
    out['anomalies'] = section(anomalies, note='Only completed days with three prior matched weekdays are evaluated; thresholds are configuration, not statistical significance.') if bundle.daily else section(missing='Complete daily history')
    month_days = {day:value for day,value in days.items() if (day.year,day.month)==(bundle.end.year,bundle.end.month)}
    through = min(bundle.end, today.fromordinal(today.toordinal()-1))
    contiguous = through.month == bundle.end.month and set(month_days)=={date(through.year,through.month,i) for i in range(1,through.day+1)}
    if bundle.monthly_budget and bundle.monthly_data_complete and month_days and contiguous:
        spend = sum(month_days.values())
        projected = spend/through.day*calendar.monthrange(through.year,through.month)[1]
        out['pacing'] = section([{'spend_to_date':spend, 'monthly_budget':bundle.monthly_budget, 'linear_projection':projected,
                                  'projected_budget_ratio':projected/bundle.monthly_budget}], note='Linear scenario, not a spending guarantee. Requires all campaigns and all elapsed days.')
    else:
        out['pacing'] = section(missing='Monthly budget and confirmed complete, contiguous month-to-date spend')
    releases = []
    for r in bundle.releases:
        before_dates = [r.date-timedelta(days=i) for i in range(1,8)]
        after_dates = [r.date+timedelta(days=i) for i in range(0,7)]
        enough = all(d in days for d in before_dates+after_dates)
        releases.append({**r.model_dump(mode='json'), 'prior_7_day_spend':sum(days[d] for d in before_dates) if enough else None,
                         'following_7_day_spend':sum(days[d] for d in after_dates) if enough else None,
                         'window_complete':enough})
    out['release_monitoring'] = section(releases, note='Seven completed days before/after release when available. Descriptive annotations; no causal effect or crash diagnosis is inferred.') if releases else section(missing='App release timeline and daily history')
    tradeoffs = [{'cohort_id':r.cohort_id, 'campaign_id':r.campaign_id, 'ad_impressions_per_user':r.ad_impressions_per_user,
                 'retention_d7':ratio(r.retained_d7,r.installs) if r.retained_d7 is not None else None, 'revenue_d7_per_install':ratio(r.revenue_d7,r.installs) if r.revenue_d7 is not None else None}
                for r in bundle.cohorts if r.ad_impressions_per_user is not None and r.age_days>=7]
    out['ad_load_tradeoffs'] = section(tradeoffs, note='Descriptive cohort observations; use a randomized test before claiming ad-load effects.') if tradeoffs else section(missing='Mature ad-exposure, retention and monetization cohorts')
    if bundle.experiment:
        p = bundle.experiment.baseline_rate
        delta = p*bundle.experiment.relative_mde
        n = ceil(2*(1.959964+0.841621)**2 * p*(1-p)/(delta*delta))
        out['incrementality_plan'] = section([{'approx_users_per_arm':n, 'alpha':.05, 'power':.8, 'baseline_rate':p, 'absolute_mde':delta}],
            note='Approximate two-arm independent-user binary-outcome test. Does not cover clustered geo experiments. Pre-register randomization, exclusions and contamination checks; no experiment launched.')
    else:
        out['incrementality_plan'] = section(missing='Baseline conversion rate and minimum detectable relative uplift')
    proposals = []
    for finding in out['tracking']['rows']:
        proposals.append({'action':'verify_measurement', 'customer_id':bundle.customer_id, 'evidence':finding,
            'execution_status':'proposal_only', 'verification':'Reconcile the event and imported values after the reporting delay.'})
    for asset in assets:
        if asset['possible_fatigue']:
            proposals.append({'action':'creative_test_brief', 'customer_id':bundle.customer_id, 'campaign_id':asset['campaign_id'],
                'asset_id':asset['asset_id'], 'evidence':asset, 'execution_status':'proposal_only',
                'brief':'Test a fresh opening that demonstrates the app feature. Keep format and audience comparable; define the outcome before launch.'})
    out['action_proposals'] = section(proposals, missing='Tracking or creative evidence for proposals' if not bundle.conversions and not bundle.assets else None, note='Reviewable suggestions only. No advertising, tracking or creative settings changed.')
    return out
