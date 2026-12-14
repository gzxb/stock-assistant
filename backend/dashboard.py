"""Read-only dashboard valuation; daily trading cash flows are not investment gains."""
import asyncio,json,re
from business_state import read_cash, quote_price, quote_valid, result_status
from decimal import Decimal,ROUND_HALF_UP
from fastapi import HTTPException
from pydantic import BaseModel
from portfolio_review import build as portfolio_review,read_preferences,saved_risk_facts
from thesis_tracking import read_tracks,recent_sources,review_queue,research_changes,change_event_ids,direction_changes
from investment import digest, key as security_key

SEEN_PREFIX = 'dashboard-review-seen:'


class SeenReview(BaseModel):
 tokens: list[str]

def quote_period(now,kind,calendar):
 if kind=='fund':return 'fund:'+str(int(now.timestamp())//1800)
 day=now.date().isoformat()
 if calendar.market_open(now) or (calendar.is_trading_day(now.date()) is True and (now.hour,now.minute)>=(15,0) and (now.hour,now.minute)<(15,5)):
  return day+':live:'+str(int(now.timestamp())//30)
 phase='closed' if (now.hour,now.minute)>=(15,5) else 'lunch' if (now.hour,now.minute)>=(11,30) else 'before-open'
 return day+':'+phase

def money(v):return str(v.quantize(Decimal('.01'),rounding=ROUND_HALF_UP))
def daily_pnl(quantity,price,previous,trades):
 q=Decimal(quantity);flow=Decimal(0)
 for t in trades:
  n=Decimal(t.get('quantity','0'));amount=Decimal(t.get('amount','0'));fees=Decimal(t.get('fee','0'))+Decimal(t.get('tax','0'))
  if t['action']=='buy':q-=n;flow-=amount+fees
  elif t['action']=='sell':q+=n;flow+=amount-fees
  elif t['action']=='dividend':flow+=amount-fees
  elif t['action']=='dividend_tax':flow-=fees
 if q<0:raise ValueError('无法还原昨收持仓')
 return Decimal(quantity)*Decimal(price)-q*Decimal(previous)+flow


def judgment_items(queue, seen):
 def item(kind, identity, name, next_step, change, review=None):
  tokens, reasons, priorities = [], [], []

  def unseen(trigger):
   token = digest([kind, identity, trigger])
   if token in seen:
    return False
   tokens.append(token)
   return True

  def reason(text, priority):
   reasons.append(text)
   priorities.append(priority)

  if change:
   available = [fact for fact in change['facts'] if digest([kind, identity, ['disclosure', fact['fingerprint']]]) not in seen]
   facts = available[:4]
   for fact in facts:
    unseen(['disclosure', fact['fingerprint']])
   disclosures = [fact for fact in facts if fact.get('comparison') != 'first_available']
   if any(fact['kind']=='financial' or fact.get('risk_keywords') or
          (fact['kind']=='allocation' and any(row.get('before')!=row['after'] for row in fact['values'])) for fact in disclosures):
    reason('有新披露证据', 1)
   elif disclosures:
    reason('有一般披露更新', 3)
   if len(disclosures)<len(facts):
    reason('有资料补齐', 1)
   model_changes = direction_changes(change)
   model_changes = [row for row in model_changes if unseen(['model-v2', row['event']])]
   model_changed = bool(model_changes)
   if model_changed and not facts:
    reason('研究建议重新评估', 3)
   change = {**change, 'facts':facts, 'direction_changed':model_changed,
             'direction_changes':model_changes,
             'remaining_facts':len(available)-len(facts)} if facts or model_changed else None
   if change:
    change['review_events'] = change_event_ids(change)

  if review:
   due = review['due'] and unseen(['due', review['revision'], review['review_on']])
   holding_changed = review['holding_changed'] and unseen(['holding', review['revision'], review['current_quantity']])
   if due:
    reason('已到复查日期', 2)
   if holding_changed:
    reason('持仓数量已变化', 3)
   details = dict(review={**review, 'due':due, 'holding_changed':holding_changed, 'changed':change,
                          'review_events':change_event_ids(change)})
  else:
   details = dict(change=change)
  if priorities:
   return dict(priority=min(priorities),kind=kind,id=identity,title=name,reason=' · '.join(reasons),
               next_step=next_step,seen_tokens=tokens,**details)

 items = [item('thesis', row['id'], row['name'], row['next_step'], row['changed'], row) for row in queue['theses']]
 items += [item('research', row['current']['key'], row['name'], '比较原判断与本次研究，再决定是否继续观察。', row)
           for row in queue['changed']]
 return [row for row in items if row is not None]


def review_items(queue, portfolio, seen, *, live):
 items=[]
 def add(priority, kind, identity, title, reason, next_step, **details):
  items.append(dict(priority=priority,kind=kind,id=identity,title=title,reason=reason,next_step=next_step,**details))
 for issue in portfolio['issues']:
  code=issue['code']
  if code=='valuation_incomplete' and not live:continue
  limits=('stock_over_limit','industry_over_limit')
  titles=dict(cash_below_reserve='可用资金低于储备',cash_unconfirmed='可用资金待确认',
              settings_unconfirmed='组合设置待确认',stock_over_limit='股票仓位超过上限',
              industry_over_limit='行业集中度超过上限',industry_incomplete='行业归类待补齐',
              valuation_incomplete='部分持仓缺少有效行情')
  next_step='打开持仓与资金，核对可用余额。' if code.startswith('cash_') else (
   '查看组合约束和涉及的持仓。' if code in limits else '先补齐资料，再判断仓位。'
   if code!='settings_unconfirmed' else '确认资金储备与仓位上限。')
  add(0 if code=='cash_below_reserve' or code in limits else 4,'constraint',code+str(len(items)),
      titles.get(code,'组合约束待核对'),issue['text'],next_step,code=code)
 for row in portfolio['priorities']:
  if row['single_over_limit']:
   add(0,'constraint',row['key'],row['name']+'的仓位超过单只上限',row['reasons'][0],
       '查看仓位依据，再决定是否调整。',code='single_over_limit')
 for row in queue['alerts']:
  verb='达到' if row['direction']=='above' else '跌至'
  add(2,'alert',row['id'],row['name']+' · 价格提醒',f"报价 {row['price']} 元，{verb}所设阈值 {row['threshold']} 元。",
      '核对行情时间和原先设置的价格条件。',alert=row)
 if queue['watches']:
  add(5,'watch','watch','观察待办',f"{queue['watches']} 项有待人工核对。",'查看原观察条件。')
 if queue['pending']:
  add(6,'pending','pending','已登记的待记账事项',f"{queue['pending']} 项手动标记为已下单。",'打开原方案核对已登记的事项。')
 items.extend(judgment_items(queue, seen))
 return sorted(items,key=lambda item:item['priority'])


def install(app,db,read_assets,stock_quote,fund_quote,clock,calendar):
 locks={}
 async def quote(a,force):
  identity='dashboard-quote:'+':'.join((a['market'],a['kind'],a['code']))
  async with locks.setdefault(identity,asyncio.Lock()):
   period=quote_period(clock(),a['kind'],calendar)
   with db() as c:row=c.execute('SELECT body FROM settings WHERE id=?',(identity,)).fetchone()
   cached=json.loads(row[0]) if row else None
   if cached and cached['period']==period and not force:return cached['quote']
   q=await asyncio.to_thread(fund_quote,a['code']) if a['kind']=='fund' else await asyncio.to_thread(stock_quote,a['code'],a['market'])
   if q.get('code')!=a['code']:raise ValueError('代码不匹配')
   with db() as c:c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(identity,json.dumps(dict(period=period,quote=q))))
   return q
 def review_context(c,current,captured_at):
   day=captured_at.date().isoformat()
   cash=read_cash(c)
   settings=read_preferences(c)
   disclosures,industries=saved_risk_facts(c) if any(asset['kind']!='stock' for asset in current) or settings.get('industry_limit') is not None else ([],{})
   tracks=read_tracks(c,active_only=True)
   tracked_keys={track['origin']['key'] for track in tracks}
   held_by_key={security_key(asset):asset for asset in current}
   held_keys=set(held_by_key)
   sources=recent_sources(c,tracked_keys|held_keys)
   queue=review_queue(tracks,sources,current,day)
   changed=research_changes(sources,held_keys-tracked_keys,calendar.previous(captured_at.date()) or day)
   for change in changed:
    change['name']=held_by_key[change['current']['key']].get('name') or change['name']
   alerts=[dict(id=r[0],name=r[1],code=r[2],at=r[3],price=r[4],direction=r[5],threshold=r[6],source_time=r[7]) for r in c.execute(
    'SELECT id,name,code,triggered_at,price,direction,threshold,source_time FROM alert_events WHERE acknowledged_at IS NULL ORDER BY triggered_at DESC LIMIT 5')]
   watches=c.execute("SELECT COUNT(*) FROM settings WHERE id LIKE 'watch:%' AND json_extract(body,'$.done')=0").fetchone()[0]
   active=c.execute("SELECT json_extract(body,'$.id') FROM settings WHERE id='selected-action-plan'").fetchone()
   pending=c.execute("SELECT COUNT(*) FROM settings,json_each(settings.body) AS feedback WHERE settings.id=? AND json_extract(feedback.value,'$.state')='submitted'",
                     ('action-feedback:'+active[0],)).fetchone()[0] if active and active[0] else 0
   seen={r[0][len(SEEN_PREFIX):] for r in c.execute("SELECT id FROM settings WHERE id LIKE 'dashboard-review-seen:%'")}
   return cash,settings,disclosures,industries,dict(theses=queue,tracked=len(tracks),
    changed=changed,alerts=alerts,watches=watches,pending=pending,plan_id=active[0] if active else None),seen

 def overview(rows, context, captured_at, *, live):
  cash,settings,disclosures,industries,queue,seen=context
  portfolio=portfolio_review([{**row,'industry':industries.get(security_key(row))} for row in rows],
                            cash,settings,disclosures,captured_at.isoformat())
  items=review_items(queue,portfolio,seen,live=live)
  theses=[item['review'] for item in items if item['kind']=='thesis']
  changes=[item['change'] for item in items if item['kind']=='research']
  return dict(cash=cash,account_captured_at=captured_at.isoformat(),portfolio_review=portfolio,
              review_queue={**queue,'today':captured_at.date().isoformat(),'theses':theses[:8],
                            'thesis_count':len(theses),'changed':changes[:5],
                            'items':[item for item in items if item['priority']<3],
                            'other_items':[item for item in items if item['priority']>=3]})

 @app.get('/api/dashboard/reviews')
 def local_reviews():
  with db() as c:
   if not c.in_transaction:c.execute('BEGIN IMMEDIATE')
   captured_at=clock()
   _, current=read_assets(c)
   context=review_context(c,current,captured_at)
   cached=[]
   for asset in current:
    identity='dashboard-quote:'+':'.join((asset['market'],asset['kind'],asset['code']))
    row=c.execute('SELECT body FROM settings WHERE id=?',(identity,)).fetchone()
    q=json.loads(row[0]).get('quote',{}) if row else {}
    valid=q.get('code')==asset['code'] and quote_valid(asset,q,captured_at,calendar)[0]
    cached.append({**asset,'quote_usable':valid,'market_value':money(quote_price(asset,q)*Decimal(asset['quantity'])) if valid else None})
  return overview(cached,context,captured_at,live=False)

 @app.post('/api/dashboard/reviews/seen')
 def mark_review_seen(body:SeenReview):
  if not body.tokens or len(body.tokens)>16 or any(not re.fullmatch('[0-9a-f]{64}', token) for token in body.tokens):
   raise ValueError('待复查事项标识无效')
  with db() as c:
   c.execute('BEGIN IMMEDIATE')
   captured_at=clock()
   _, current=read_assets(c)
   _,_,_,_,queue,seen=review_context(c,current,captured_at)
   requested=set(body.tokens)-seen
   if requested:
    if not any(requested.issubset(item['seen_tokens']) for item in judgment_items(queue,seen)):
     raise HTTPException(status_code=409, detail='待办已变化，已重新读取当前事项。')
    c.executemany('INSERT INTO settings VALUES (?,?)',
                  [(SEEN_PREFIX+token,json.dumps({'at':captured_at.isoformat()})) for token in requested])
  return {'ok':True}

 @app.get('/api/dashboard')
 async def dashboard(force:bool=False):
  with db() as c:
   if not c.in_transaction:c.execute('BEGIN IMMEDIATE')
   captured_at=clock()
   day=captured_at.date().isoformat()
   state,current=read_assets(c)
   context=review_context(c,current,captured_at)
   records=(json.loads(r[0]) for r in c.execute('SELECT body FROM transactions'))
   trades=[record for record in records if record.get('date')==day]
   latest=[dict(id=r[0],purpose=r[1],status=r[2],time=r[3],result_status=result_status(json.loads(r[4] or '{}')) if r[2]=='completed' else r[2]) for r in c.execute('SELECT id,purpose,status,requested_at,input_json FROM analyses ORDER BY requested_at DESC LIMIT 3')]
  def key(a):return (a['market'],a['kind'],a['code'])
  positions={key(a):dict(a) for a in current}
  for a in (state or {}).get('positions',[]):
   if key(a) in positions and a.get('net_investment') is not None:positions[key(a)]['total_cost']=a['net_investment']
  for t in trades:
   if t.get('kind') in ('stock','etf') and key(t) not in positions:positions[key(t)]={**t,'quantity':'0','total_cost':'0'}
  sem=asyncio.Semaphore(4)
  async def one(a):
   row={**a,'quote_usable':False,'market_value':None,'pnl':None,'day_pnl':None,'reason':None}
   async with sem:
    try:
     q=await quote(a,force)
     if q.get('code')!=a['code']:raise ValueError('代码不匹配')
     price=Decimal(str(q.get('unit_nav') if a['kind']=='fund' else q['price']));qty=Decimal(a['quantity'])
     if not price.is_finite() or price<=0:raise ValueError('价格无效')
     usable,issue,_=quote_valid(a,q,clock(),calendar)
     row.update(quote_usable=usable,quote_issue=issue)
     value=price*qty;row.update(name=q.get('name') or a['name'],quote=q,market_value=money(value))
     if a.get('total_cost') is not None:row['pnl']=money(value-Decimal(a['total_cost']))
     if not usable:row['reason']=issue
     elif a['kind']=='fund':
      if q.get('previous_nav') and not q.get('nav_event'):row['nav_change_value']=money(qty*(price-Decimal(q['previous_nav'])))
      else:row['nav_change_value']=None
     elif calendar.is_trading_day(clock().date()) is not True:row['reason']='非交易日，不计算今日盈亏'
     elif not q.get('source_time') or q['source_time'][:10]!=day:row['reason']='尚无今日行情'
     elif (state or {}).get('opening_date',(state or {}).get('date',''))>=day and not trades:row['reason']='今日建立持仓，缺少昨收持仓依据'
     else:
      row['day_pnl']=money(daily_pnl(a['quantity'],str(price),str(q['previous_close']),[t for t in trades if key(t)==key(a)]))
    except Exception:row['reason']='行情或计算依据暂不可用'
   return row
  rows=await asyncio.gather(*(one(a) for a in positions.values()))
  stocks=[r for r in rows if r['kind']!='fund'];held=[r for r in rows if Decimal(r['quantity'])>0]
  def total(items,field):return money(sum((Decimal(r[field]) for r in items),Decimal(0))) if items and all(r.get(field) is not None for r in items) else None
  return dict(at=clock().isoformat(),rows=rows,stock_day_pnl=total(stocks,'day_pnl'),market_value=total(held,'market_value'),holding_pnl=total(held,'pnl'),valid_valuation=sum(r.get('quote_usable') is True for r in held),stale=sum(r.get('market_value') is not None and r.get('quote_usable') is not True for r in held),latest=latest,missing=sum(r.get('market_value') is None for r in held),
              **overview(held,context,captured_at,live=True))
 return quote
