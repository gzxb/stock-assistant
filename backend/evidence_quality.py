"""Deterministic source coverage; freshness is separate from availability."""
from datetime import datetime
from research import TZ

def quality(name,data,as_of=None):
    as_of=as_of or datetime.now(TZ)
    result=dict(status=data.get('status','unavailable'),retrieved_at=data.get('retrieved_at'),
                cache_hit=data.get('cache_hit',False),reason=data.get('reason'),issues=[])
    if result['status']!='available':return result
    dates=[data.get(k) for k in ('source_time','source_time_max','end_date','report_date') if data.get(k)]
    if not dates:
        dates=[r.get('date') for r in data.get('items',[]) if r.get('date')]
    if not dates:
        dates=[r.get('report_date') for r in data.get('reports',[]) if r.get('report_date')]
    result['latest_published_date']=max((r.get('published_date') for r in data.get('reports',[]) if r.get('published_date')),default=None)
    result['latest_source_date']=max(dates) if dates else None
    if not dates:result['issues'].append('来源未提供明确数据日期')
    if data.get('stale'):result['issues'].append('本次刷新失败，使用最近成功资料；当前费率和申赎状态需重新核对')
    if name in ('capital_flow','industry_capital_flow','market_breadth','valuation','peer_valuation','benchmark','industry_history') and dates:
        parsed=datetime.fromisoformat(max(dates)).date()
        if (as_of.date()-parsed).days>4:result['issues'].append('行情日期距采集超过4天，需核对交易日及来源更新')
    if name=='peer_valuation' and any(row.get('median') is None for row in data.get('metrics',{}).values()):
        result['issues'].append('部分估值指标的正值同行不足5只，未计算中位数')
    if name in ('capital_flow','industry_capital_flow'):
        if data.get('missing_main_days'):result['issues'].append('部分日期主力净额缺失，相应窗口不能计算合计')
        if any(w.get('status')!='available' for w in data.get('windows',{}).values()):result['issues'].append('部分资金流窗口样本或关键字段不足')
        if (data.get('current_session') or {}).get('session_state')=='provisional':result['issues'].append('当日资金流为未完成交易日累计值')
    if 'items' in data:
        result['item_count']=len(data['items'])
        if not data['items']:result['issues'].append('查询范围内未返回记录，不代表没有相关事项')
        failed=sum(i.get('status')=='unavailable' or i.get('text_status')=='unavailable' for i in data['items'])
        if failed:result['issues'].append(f'{failed}条子项提取失败')
    if 'reports' in data:
        result['report_count']=len(data['reports'])
        missing=sum(v is None for r in data['reports'] for v in r.get('values',{}).values())
        result['missing_fields']=missing
        if missing:result['issues'].append(f'{missing}个报告字段为空，不能当作零')
    if name=='fund_lookthrough' and data.get('incomplete_edges'):result['issues'].append('部分穿透关系未采集')
    if name=='announcement_pdfs':
        incomplete=sum(i.get('status')!='available' or not i.get('text_complete') for i in data.get('items',[]))
        if incomplete:result['issues'].append(f'{incomplete}份公告未完整提取文本')
    result['field_quality']='needs_review' if result['issues'] else 'validated'
    return result

def coverage(assets,benchmarks,context):
    return ([dict(code=a['code'],dataset=name,**quality(name,data)) for a in assets for name,data in a.get('research',{}).items()]
        +[dict(code=key,dataset='benchmark',**quality('benchmark',data)) for key,data in benchmarks.items()]
        +[dict(code='市场环境',dataset=name,**quality(name,data)) for name,data in context.items()])
