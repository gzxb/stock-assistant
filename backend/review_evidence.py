"""Small, dated facts for comparing research snapshots without a model call."""
from urllib.parse import urlsplit

from decision_framework import known_date, number, usable, financial_reports
from investment import digest, key, money
from research_sources import announcement_risk_keywords

FINANCIAL_FIELDS = {
    '归母净利润元': '归母净利润（累计，元）',
    '经营现金流元': '经营现金流（累计，元）',
    '营业收入元': '营业收入（累计，元）',
}
FUND_FIELDS = {'stock_weight_pct': '股票占净比（%）', 'bond_weight_pct': '债券占净比（%）'}


def source_url(url):
    if not isinstance(url, str):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password:
            return url
    except ValueError:
        pass
    return None


def report_values(report, fields):
    values = {}
    for field, label in fields.items():
        value = number(report.get('values', report).get(field))
        if value is not None:
            values[label] = format(value.normalize(), 'f')
    return values


def report_facts(source, reports, fields, today, *, financial=False):
    if not usable(source):
        return None
    candidates=financial_reports(source,today) if financial else [r for r in reports if known_date(r.get('report_date'),today)]
    eligible = {r['report_date']: r for r in sorted(candidates,key=lambda r:r.get('published_date') or '')}
    if not eligible:
        return None
    period = max(eligible)
    latest = eligible[period]
    values = report_values(latest, fields)
    if not values:
        return None
    facts = dict(period=period, published=latest.get('published_date'), values=values, url=source_url(source.get('url')))
    if financial:
        # Cumulative statements use the prior year's closing date for the same period.
        prior_period = f'{int(period[:4]) - 1:04d}{period[4:]}'
        prior_values = report_values(eligible.get(prior_period, {}), fields)
        facts['same_period'] = dict(period=prior_period, values=prior_values) if prior_values else None
    return facts


def from_assets(assets, captured_at):
    today = (captured_at or '')[:10]
    result = {}
    for asset in assets:
        research = asset.get('research') or {}
        finance = research.get('financial_trends') or {}
        allocation = research.get('fund_allocation') or {}
        official = research.get('official_announcements') or {}
        facts = {}
        financial = report_facts(finance, finance.get('reports') or [], FINANCIAL_FIELDS, today, financial=True)
        funds = report_facts(allocation, [allocation.get('latest') or {}], FUND_FIELDS, today)
        if financial:
            facts['financial'] = financial
        if funds:
            facts['allocation'] = funds
        if usable(official):
            facts['announcements'] = [
                dict(id=item['article_id'], title=item['title'], date=item['date'], url=source_url(item.get('url')))
                for item in (official.get('items') or [])[:20]
                if item.get('article_id') and item.get('title') and known_date(item.get('date'), today)
            ]
        if facts:
            result[key(asset)] = facts
    return result


def financial_change(old, new):
    if new['period'] == old['period']:
        values = [dict(label=metric, **({'before': old['values'][metric]} if metric in old['values'] else {}), after=value)
                  for metric, value in new['values'].items()
                  if metric not in old['values'] or number(old['values'][metric]) != number(value)]
        if not values:
            return None
        return dict(label='同一报告期财报数值更新', comparison='same_period_update', before_date=old['period'], values=values)

    same_period = new.get('same_period') or {}
    prior_values = same_period.get('values', {})
    values = []
    for metric, value in new['values'].items():
        row = dict(label=metric, after=value)
        prior = number(prior_values.get(metric))
        if prior is not None:
            row['before'] = prior_values[metric]
            if prior > 0:
                row['yoy_pct'] = money((number(value) / prior - 1) * 100)
        values.append(row)
    return dict(label='新报告期财报', comparison='year_over_year', before_date=same_period.get('period'), values=values)


def compare(previous, current, previous_at):
    changes = []
    for field in ('financial', 'allocation'):
        old, new = previous.get(field), current.get(field)
        if not new or (old and new['period'] < old['period']):
            continue
        if not old:
            details = dict(label='财务资料已补齐' if field == 'financial' else '基金配置资料已补齐',
                           comparison='first_available', before_date=None,
                           values=[dict(label=metric, after=value) for metric, value in new['values'].items()])
        elif field == 'financial':
            details = financial_change(old, new)
        else:
            values = [dict(label=metric, **({'before': old['values'][metric]} if metric in old['values'] else {}), after=value)
                      for metric, value in new['values'].items() if metric not in old['values']
                      or new['period'] != old['period'] or old['values'][metric] != value]
            details = dict(label='基金配置披露', before_date=old['period'], values=values) if values or new['period'] > old['period'] else None
        if details:
            changes.append(dict(kind=field, date=new['period'], published=new.get('published'), url=new.get('url'),
                                fingerprint=digest([field, new['period'], new['values']]), **details))
    if 'announcements' in current:
        seen = {item['id'] for item in previous.get('announcements', [])}
        additions = [item for item in current['announcements'] if item['id'] not in seen
                     and item['date'] >= (previous_at or '')[:10]]
        announcements = [dict(kind='announcement', label=item['title'], date=item['date'], url=item['url'],
                              fingerprint=digest(['announcement', item['id']]),
                              risk_keywords=announcement_risk_keywords(item['title'])) for item in additions]
        changes.extend(sorted(announcements, key=lambda item: bool(item['risk_keywords']), reverse=True))
    return changes
