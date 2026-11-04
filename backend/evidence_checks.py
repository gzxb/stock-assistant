"""Deterministic checks before any investment report is requested."""
from decimal import Decimal

def check(evidence):
    assets=evidence.get('assets',[])
    keys=[tuple(a.get(k) for k in ('market','kind','code')) for a in assets]
    if len(keys)!=len(set(keys)):raise ValueError('持仓证据存在重复证券，请刷新持仓后重试')
    summary=evidence.get('valuation_summary') or {}
    if 'asset_count' in summary and summary['asset_count']!=len(assets):raise ValueError('持仓数量与汇总不一致，请重新采集')
    priced=[a for a in assets if a.get('market_value') is not None]
    if 'priced_count' in summary and summary['priced_count']!=len(priced):raise ValueError('有报价持仓数量与汇总不一致')
    if 'known_market_value' in summary:
        actual=sum((Decimal(a['market_value']) for a in priced),Decimal(0))
        if actual!=Decimal(summary['known_market_value']):raise ValueError('持仓市值与汇总不一致，请重新采集')
    for a in assets:
        quote=a.get('quote') or {}
        if quote.get('code') and quote['code']!=a['code']:raise ValueError('行情与持仓证券代码不一致')
    return dict(status='passed',asset_count=len(assets),priced_count=len(priced),
        note='程序已核对证券唯一性、行情代码及已提供的汇总数量和市值。模型不应凭表格行数重新推断持仓数量；这不等于投资结论已验证。')
