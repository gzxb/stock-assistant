"""Persistent bounded research cache and auditable daily analysis memory."""
import asyncio
import copy
import json
from decimal import Decimal,InvalidOperation
from datetime import datetime
from analysis_pipeline import stable

class ResearchCache:
    def __init__(self,db,clock):
        self.db=db;self.clock=clock;self.locks={};self.entries=None;self.generation=0
    def reset(self):
        self.generation+=1;self.entries=None
    def flush(self):
        if self.entries is not None:
            with self.db() as c:c.executemany('INSERT OR REPLACE INTO settings VALUES (?,?)',[(key,json.dumps(value,ensure_ascii=False)) for key,value in self.entries.items()])
    async def get(self,name,code,market,loader):
        key='research-cache:'+':'.join((name,market,code))
        async with self.locks.setdefault(key,asyncio.Lock()):
            now=self.clock()
            if self.entries is None:
                with self.db() as c:self.entries={key:json.loads(body) for key,body in c.execute("SELECT id,body FROM settings WHERE id LIKE 'research-cache:%'")}
            # News and market changes are checked frequently; slow disclosures remain bounded.
            ttl=120 if name in ('capital_flow','industry_capital_flow','news','announcements','official_announcements','announcement_texts','announcement_pdfs','market_breadth','limit_up','limit_down','fund_rules') else 300 if name in ('valuation','benchmark','daily_history','industry_history') else 1800
            if key in self.entries:
                cached=self.entries[key];age=(now-datetime.fromisoformat(cached['at'])).total_seconds()
                if 0<=age<(ttl if cached['data'].get('status')=='available' else 60):
                    return dict(copy.deepcopy(cached['data']),cache_hit=True)
            generation=self.generation
            data=await loader()
            if generation!=self.generation:raise ValueError('恢复期间研究缓存已失效，请重新获取资料')
            if name in ('fund_profile','fund_rules'):
                good_key=key+':last-good'
                if data.get('status')=='available' and not data.get('stale'):
                    self.entries[good_key]=dict(at=now.isoformat(),data=copy.deepcopy(data))
                elif data.get('status')!='available':
                    good=self.entries.get(good_key)
                    if good and 0<=(now-datetime.fromisoformat(good['at'])).total_seconds()<86400:
                        data=dict(copy.deepcopy(good['data']),stale=True,cache_hit=True,
                            refresh_error=data.get('reason','刷新失败'),refresh_attempted_at=now.isoformat(),
                            requires_current_confirmation=True)
            self.entries[key]=dict(at=now.isoformat(),data=data)
            return copy.deepcopy(data)

def identity(asset):return '|'.join(str(asset.get(k,'')) for k in ('market','kind','code'))

def attach_memory(db,evidence,record_id,config,calendar=None):
    today=evidence['captured_at'][:10]
    # A dated source bar, not weekday arithmetic, determines the historical boundary.
    dates=[b['date'] for a in evidence['assets'] for b in a.get('daily_history',{}).get('bars',[]) if b['date']<today]
    dates.extend(b['date'] for data in evidence.get('benchmarks',{}).values() for b in data.get('bars',[]) if b['date']<today)
    boundary=max(dates) if dates else None
    if calendar is not None:
        boundary=calendar.previous(datetime.fromisoformat(evidence['captured_at']).date())
        evidence['trading_calendar']=calendar.status(datetime.fromisoformat(evidence['captured_at']))
    with db() as c:
        rows=c.execute("SELECT id,input_json,result,purpose,model,base_url FROM analyses WHERE id<>? AND status='completed' AND input_json IS NOT NULL ORDER BY requested_at DESC LIMIT 100",(record_id,)).fetchall()
        previous=[]
        for rid,raw,result,purpose,model,url in rows:
            data=json.loads(raw)
            if data.get('account_changed'):continue
            previous.append((rid,data,result,purpose,model,url))
        key='daily-basis:'+today
        row=c.execute('SELECT body FROM settings WHERE id=?',(key,)).fetchone()
        basis=json.loads(row[0]) if row else None
        if basis is None or (boundary and basis.get('date')!=boundary):
            recap=next((r for r in previous if r[3]=='recap' and r[1].get('analysis_pipeline',{}).get('status')!='partial' and boundary and r[1].get('captured_at','')[:10]==boundary),None)
            basis=dict(date=boundary,created_at=evidence['captured_at'],kind='previous_recap' if recap else 'historical_facts',
                record_id=recap[0] if recap else None,report=recap[2][:10000] if recap else None,
                note='历史结论仅供比较，以最新事实为准。' if recap else '缺少对应交易日复盘；仅建立历史日线基础，不含今日行情、当前持仓或事后披露资料，不伪造昨日建议。',
                assets=[dict(key=identity(a),historical_closes=[dict(date=b['date'],close=b['close']) for b in a.get('daily_history',{}).get('bars',[]) if b['date']<today][-20:]) for a in evidence['assets']])
            c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(key,json.dumps(basis,ensure_ascii=False)))
        known={a['key'] for a in basis.get('assets',[])}
        for asset in evidence['assets']:
            if identity(asset) not in known:
                basis.setdefault('assets',[]).append(dict(key=identity(asset),historical_closes=[dict(date=b['date'],close=b['close']) for b in asset.get('daily_history',{}).get('bars',[]) if b['date']<today][-20:]))
        c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(key,json.dumps(basis,ensure_ascii=False)))
    evidence['daily_basis']=basis
    evidence['analysis_memory']=dict(mode='full',reason='当天首次分析、研究资料或持仓变化，或已到完整复核时间',basis_date=basis['date'],basis_kind=basis['kind'])
    # Resolve each security independently across single, portfolio and recap records.
    # Only original full stages seed reuse; copied stages never renew their lifetime.
    matched={};seen=set()
    def facts(a):
        result={k:a.get(k) for k in ('quantity','total_cost','holding_strategy','fund_allocation','daily_history')}
        result['research']={k:v for k,v in a.get('research',{}).items() if k not in ('valuation','valuation_history','industry_history')}
        return result
    def macro(e):return {k:v for k,v in e.get('market_context',{}).items() if k not in ('market_breadth','limit_up','limit_down','fund_comparisons')}
    targets={identity(a):a for a in evidence['assets']}
    for rid,data,result,purpose,model,url in previous:
        if model!=config.get('model') or url!=config.get('base_url'):continue
        if data.get('analysis_memory',{}).get('mode')=='quick':continue
        old={identity(a):a for a in data.get('assets',[])}
        for stage in data.get('analysis_pipeline',{}).get('stages',[]):
            if not stage.get('asset') or stage.get('reused') or stage.get('research_reused'):continue
            key=identity(stage['asset'])
            if key not in targets or key in seen:continue
            seen.add(key)
            if not stage.get('assessment') or stage.get('status')!='completed' or stage.get('assessment_error'):continue
            if data.get('captured_at','')[:10]!=today or key not in old:continue
            age=(datetime.fromisoformat(evidence['captured_at'])-datetime.fromisoformat(data['captured_at'])).total_seconds()
            if not 0<=age<=7200:continue
            asset=targets[key];prior=old[key]
            if stable(facts(asset))!=stable(facts(prior)) or stable(macro(evidence))!=stable(macro(data)):continue
            try:
                quote=asset.get('quote') or {};old_quote=prior.get('quote') or {}
                price=Decimal(str(quote.get('price',quote.get('unit_nav'))))
                base=Decimal(str(old_quote.get('price',old_quote.get('unit_nav'))))
                if not price.is_finite() or not base.is_finite() or base<=0 or abs(price/base-1)>=Decimal('.03'):continue
            except (InvalidOperation,TypeError):continue
            matched[key]=dict(key=key,asset=stage['asset'],assessment=stage['assessment'],
                result=stage.get('result',''),actual_model=stage.get('actual_model',model),
                record_id=rid,stage_id=stage.get('id'),purpose=purpose,
                captured_at=data['captured_at'],finished_at=stage.get('finished_at'))
    memory=evidence['analysis_memory']
    memory.update(assessments=list(matched.values()),reuse_count=len(matched),refresh_count=len(targets)-len(matched))
    if matched:
        memory.update(mode='quick' if len(matched)==len(targets) else 'incremental',
            reason='引用各标的最新有效完整研究；仅重新研究发生变化或缺少有效档案的标的，再按最新行情汇总',
            full_analysis_at=min(item['captured_at'] for item in matched.values()))
    # Historical basis is shared by date but projected to the current selection.
    evidence['daily_basis']=copy.deepcopy(basis)
    evidence['daily_basis']['assets']=[a for a in basis.get('assets',[]) if a['key'] in targets]
    if len(targets)==1:
        evidence['daily_basis']['report']=None
        evidence['daily_basis']['note']+=' 单标的不传入整组合复盘正文。'
