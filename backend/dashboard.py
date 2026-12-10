"""Read-only dashboard valuation; daily trading cash flows are not investment gains."""
import asyncio,json
from business_state import cash_state, quote_valid, result_status
from decimal import Decimal,ROUND_HALF_UP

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

def install(app,db,assets,stock_quote,fund_quote,clock,calendar):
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
 @app.get('/api/dashboard')
 async def dashboard(force:bool=False):
  state,current=assets();day=clock().date().isoformat()
  with db() as c:
   trades=[json.loads(r[0]) for r in c.execute('SELECT body FROM transactions') if json.loads(r[0]).get('date')==day]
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
  return dict(at=clock().isoformat(),rows=rows,stock_day_pnl=total(stocks,'day_pnl'),market_value=total(held,'market_value'),holding_pnl=total(held,'pnl'),cash=cash_state(db),valid_valuation=sum(r.get('quote_usable') is True for r in held),stale=sum(r.get('market_value') is not None and r.get('quote_usable') is not True for r in held),latest=latest,missing=sum(r.get('market_value') is None for r in held))
 return quote
