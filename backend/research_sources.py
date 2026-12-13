"""Bounded public-source research adapters; never execute remote scripts."""
import copy
import json
import re
import time
from html import unescape
from decimal import Decimal, InvalidOperation
from datetime import datetime
from functools import lru_cache
from statistics import median
from threading import Lock
import httpx
from concurrent.futures import Future
from research import TZ, summarize

_cache={}
_lock=Lock()
_inflight={}
_failures={}

def now():return datetime.now(TZ).isoformat()

def announcement_risk_keywords(title):
    return [word for word in ('退市','风险警示','立案','处罚','诉讼','担保','减持','亏损') if word in title]

def request(url,params=None):
    response=httpx.get(url,params=params,timeout=12,follow_redirects=True,
        headers={'User-Agent':'Mozilla/5.0','Referer':'https://fundf10.eastmoney.com/'})
    response.raise_for_status()
    return response

def fund_page(path,requester=None):
    """Alternate entry on the SAME provider; redirects may reach the same host."""
    attempts=[]
    for base in ('https://fundf10.eastmoney.com/','https://fund.eastmoney.com/f10/'):
        try:
            response=(requester or request)(base+path)
            return response.text,dict(url=str(response.url),entry_url=base+path,source_attempts=attempts,
                fallback_used=bool(attempts))
        except (httpx.HTTPError,ValueError):attempts.append(base+path)
    raise ValueError('基金页面主入口及备用入口均不可用')

def checked_code(code):
    if not re.fullmatch(r'\d{6}',code):raise ValueError('代码无效')

def numeric(value):
    if value in (None,'','--','---','-'):return None
    try:
        result=Decimal(str(value))
        return str(result) if result.is_finite() else None
    except InvalidOperation:return None

def clean(value):return re.sub(r'\s+',' ',unescape(re.sub('<[^>]*>',' ',value))).strip()

def _collect_once(name,code,market=''):
    checked_code(code)
    if name not in LOADERS:
        from recommended_sources import LOADERS as extra_loaders
        LOADERS.update(extra_loaders)
        from capital_flows import LOADERS as flow_loaders
        LOADERS.update(flow_loaders)
    key=(name,code,market)
    ttl=120 if name in ('capital_flow','industry_capital_flow','market_breadth','limit_up','limit_down','fund_rules','news','announcements','official_announcements','announcement_texts','announcement_pdfs') else (300 if name in ('valuation','benchmark') else 1800)
    with _lock:
        cached=_cache.get(key)
        if cached and time.monotonic()-cached[0]<ttl:
            return dict(copy.deepcopy(cached[1]),cache_hit=True)
        failure=_failures.get(key)
        if name in ('fund_profile','fund_rules','capital_flow','industry_capital_flow') and failure and time.monotonic()-failure[0]<60:
            return copy.deepcopy(failure[1])
    try:
        data=LOADERS[name](code,market)
        result=dict(status='available',retrieved_at=now(),cache_hit=False,**data)
        with _lock:
            if len(_cache)>=256:_cache.pop(next(iter(_cache)))
            _cache[key]=(time.monotonic(),copy.deepcopy(result))
            _failures.pop(key,None)
        return result
    except Exception as exc:
        if isinstance(exc,httpx.TimeoutException):reason='请求超时'
        elif isinstance(exc,httpx.HTTPStatusError):reason='HTTP '+str(exc.response.status_code)
        elif isinstance(exc,httpx.RequestError):reason='连接失败'
        else:reason='数据结构或字段校验失败'
        result=dict(status='unavailable',reason=reason,retrieved_at=now(),cache_hit=False)
        if name in ('fund_profile','fund_rules','capital_flow','industry_capital_flow'):
            if name in ('fund_profile','fund_rules') and cached and time.monotonic()-cached[0]<86400:
                result=dict(copy.deepcopy(cached[1]),cache_hit=True,stale=True,
                    refresh_error=reason,refresh_attempted_at=now(),requires_current_confirmation=True)
            with _lock:
                if len(_failures)>=256:_failures.pop(next(iter(_failures)))
                _failures[key]=(time.monotonic(),copy.deepcopy(result))
        return result

def collect(name,code,market=''):
    checked_code(code)
    key=(name,code,market)
    with _lock:
        future=_inflight.get(key)
        owner=future is None
        if owner:
            future=Future();_inflight[key]=future
    if not owner:return copy.deepcopy(future.result())
    try:
        result=_collect_once(name,code,market)
        future.set_result(result)
        return copy.deepcopy(result)
    except BaseException as exc:
        future.set_exception(exc)
        raise
    finally:
        with _lock:_inflight.pop(key,None)

def announcements(code,market):
    url='https://np-anotice-stock.eastmoney.com/api/security/ann'
    payload=request(url,{'sr':-1,'page_size':20,'page_index':1,'ann_type':'A','stock_list':code}).json()
    rows=payload['data']['list']
    items=[]
    for row in rows:
        if not any(c.get('stock_code')==code for c in row.get('codes',[])):continue
        article=row['art_code']
        if not re.fullmatch(r'AN\d+',article):continue
        title=str(row['title'])[:300]
        items.append(dict(title=title,date=row['notice_date'][:10],article_id=article,
            url=f'https://data.eastmoney.com/notices/detail/{code}/{article}.html',
            risk_keywords=announcement_risk_keywords(title)))
    return dict(source='东方财富公告索引',url=url,items=items,
        scope='最近20条索引，不是完整公告库；仅取得标题，风险关键词是检索线索，尚未阅读公告正文。')

def select_stock_documents(items):
    """Balance recent events, financial explanations and risk notices in five slots."""
    groups = [items[:1],
              [i for i in items if re.search('季度报告|年度报告|半年度报告|业绩预告|业绩快报',i.get('title',''))],
              [i for i in items if re.search('经营|业绩说明|投资者关系|调研|减值|审计',i.get('title',''))],
              [i for i in items if i.get('risk_keywords')],items]
    selected = []
    # Give each category a slot before filling remaining capacity by recency.
    for group in groups[:-1]:
        candidate = next((item for item in group if item not in selected),None)
        if candidate is not None:selected.append(candidate)
    for item in items:
        if item not in selected:selected.append(item)
        if len(selected)>=5:break
    return selected[:5]


def announcement_texts(code,market):
    index=collect('announcements',code,market)
    if index['status']!='available':raise ValueError('公告索引不可用')
    items=index['items']
    selected=select_stock_documents(items)
    results=[]
    for item in selected:
        entry=dict(item)
        try:
            data=request('https://np-cnotice-stock.eastmoney.com/api/content/ann',
                dict(art_code=item['article_id'],page_index=1,client_source='web')).json()['data']
            if data.get('art_code')!=item['article_id']:raise ValueError('公告标识不匹配')
            content=data.get('notice_content')
            if not isinstance(content,str) or not content.strip():raise ValueError('公告正文为空')
            content=content.replace('\\n','\n').strip()
            entry.update(status='available',text=content[:24000],original_characters=len(content),
                         truncated=len(content)>24000,scope='供应商第一页文本提取，未与PDF逐页校对，不能保证全文完整')
            attachment=data.get('attach_url_web') or data.get('attach_url')
            if isinstance(attachment,str) and attachment.startswith('https://pdf.dfcfw.com/'):
                entry['attachment_url']=attachment
        except Exception:
            entry.update(status='unavailable',reason='正文暂不可用，保留索引链接')
        results.append(entry)
    if results and not any(i['status']=='available' for i in results):raise ValueError('选取公告正文均不可用')
    return dict(source='东方财富公告正文提取',url=f'https://data.eastmoney.com/notices/stock/{code}.html',
        items=results,selection='兼顾最新事件、定期报告、经营审计说明和风险公告，最多5条；仅覆盖当前索引内选取资料。',
        notes='保存供应商返回文本片段，受分页和长度上限限制；未执行PDF全文核验，禁止把未取得部分推断为不存在。')

VALUATION_API='https://datacenter-web.eastmoney.com/api/data/v1/get'
VALUATION_FIELDS=(('pe_ttm','PE_TTM'),('pb','PB_MRQ'))


def valuation_history(code,market):
    payload=request(VALUATION_API,
        dict(reportName='RPT_VALUEANALYSIS_DET',columns='ALL',filter=f'(SECURITY_CODE="{code}")',
             pageSize=250,pageNumber=1,sortColumns='TRADE_DATE',sortTypes=-1)).json()
    rows=payload['result']['data']
    if not rows:raise ValueError('估值历史为空')
    observations=[];dates=set()
    for row in rows:
        if row.get('SECURITY_CODE')!=code:raise ValueError('估值证券不匹配')
        day=row['TRADE_DATE'][:10]
        parsed=datetime.strptime(day,'%Y-%m-%d').date()
        if day in dates or parsed>datetime.now(TZ).date():raise ValueError('估值日期无效')
        dates.add(day)
        observations.append(dict(date=day,pe_ttm=numeric(row.get('PE_TTM')),pb=numeric(row.get('PB_MRQ'))))
    observations.sort(key=lambda r:r['date'])
    percentiles={}
    for field,_ in VALUATION_FIELDS:
        valid=[Decimal(r[field]) for r in observations if r[field] is not None and Decimal(r[field])>0]
        current=observations[-1][field]
        percentile=None
        if current is not None and Decimal(current)>0 and len(valid)>=20:
            percentile=str((Decimal(sum(v<=Decimal(current) for v in valid))*100/len(valid)).quantize(Decimal('.01')))
        percentiles[field]=dict(current=current,positive_samples=len(valid),percentile_pct=percentile)
    return dict(source='东方财富历史估值',url=f'https://data.eastmoney.com/gzfx/detail/{code}.html',
        start_date=observations[0]['date'],end_date=observations[-1]['date'],sample_count=len(observations),
        industry=rows[0].get('BOARD_NAME'),percentiles=percentiles,observations=observations,
        source_industry_code=rows[0].get('ORIG_BOARD_CODE'),
        notes='最近最多250个交易日样本；分位为正有效样本中小于等于当前值的比例，非上市以来分位。负PE/PB不计算分位，少于20个有效样本不计算；供应商可能调整历史口径。')


@lru_cache(maxsize=64)
def valuation_cohort(board, industry, session, cache_window):
    """Fetch a complete vendor industry snapshot, shared by stocks on the same date."""
    params=dict(reportName='RPT_VALUEANALYSIS_DET',
                columns='SECURITY_CODE,TRADE_DATE,ORIG_BOARD_CODE,BOARD_NAME,PE_TTM,PB_MRQ',
                filter=f"""(ORIG_BOARD_CODE="{board}")(TRADE_DATE='{session}')""",
                pageSize=100,sortColumns='SECURITY_CODE',sortTypes=1)

    def fetch(page):
        result=request(VALUATION_API,{**params,'pageNumber':page}).json().get('result')
        if not isinstance(result,dict) or not isinstance(result.get('data'),list):
            raise ValueError('行业估值数据未返回')
        return result

    first=fetch(1)
    count=first.get('count')
    if type(count) is not int or not 1<=count<=800:
        raise ValueError('行业样本规模未通过校验')
    rows=first['data'][:]
    for page in range(2,(count+99)//100+1):
        part=fetch(page)
        if part.get('count')!=count:
            raise ValueError('行业样本规模在采集期间变化')
        rows.extend(part['data'])
    observed={}
    for row in rows:
        code=row.get('SECURITY_CODE')
        if (not isinstance(code,str) or not re.fullmatch(r'\d{6}',code) or code in observed or
            str(row.get('TRADE_DATE',''))[:10]!=session or str(row.get('ORIG_BOARD_CODE'))!=board or
            row.get('BOARD_NAME')!=industry):
            raise ValueError('行业样本存在重复，或日期及分类不一致')
        observed[code]={field:numeric(row.get(column)) for field,column in VALUATION_FIELDS}
    if len(observed)!=count:
        raise ValueError('行业估值分页不完整')
    return observed


def peer_valuation(code,market):
    own=collect('valuation_history',code,market)
    board=str(own.get('source_industry_code') or '')
    industry=own.get('industry')
    session=own.get('end_date','')
    if (market not in ('SH','SZ') or own.get('status')!='available' or own.get('stale') or
        not re.fullmatch(r'\d{3,4}',board) or not industry or
        not re.fullmatch(r'\d{4}-\d{2}-\d{2}',session)):
        raise ValueError('个股同日行业归属未确认')
    rows=valuation_cohort(board,industry,session,int(time.monotonic())//1800)
    if code not in rows:
        raise ValueError('行业样本未找到该证券')
    metrics={}
    for field,_ in VALUATION_FIELDS:
        current=rows[code][field]
        peers=[Decimal(row[field]) for identity,row in rows.items()
               if identity!=code and row[field] is not None and Decimal(row[field])>0]
        comparable=len(peers)>=5
        peer_median=median(peers) if comparable else None
        relative=(Decimal(current)/peer_median-1)*100 if comparable and current is not None and Decimal(current)>0 else None
        metrics[field]=dict(current=current,median=str(peer_median) if comparable else None,
                            premium_pct=str(relative.quantize(Decimal('.01'))) if relative is not None else None,
                            samples=len(peers))
    return dict(source='东方财富同日行业估值',url=f'https://quote.eastmoney.com/bk/90.BK{board.zfill(4)}.html',
                industry=industry,end_date=session,peer_count=len(rows)-1,metrics=metrics,
                notes='按供应商同日行业分类比较，剔除本股；PE为TTM，PB为最近报告期。每项至少5只正值同行才计算中位数；个股倍数为非正值时不计算溢折价。行业估值差异可能反映盈利、成长或风险差异。')

FINANCIALS={
 'income':('RPT_DMSK_FN_INCOME',{'TOTAL_OPERATE_INCOME':'营业总收入','PARENT_NETPROFIT':'归母净利润','OPERATE_PROFIT':'营业利润'}),
 'balance':('RPT_DMSK_FN_BALANCE',{'TOTAL_ASSETS':'总资产','TOTAL_LIABILITIES':'总负债','TOTAL_EQUITY':'股东权益','DEBT_ASSET_RATIO':'资产负债率百分比'}),
 'cashflow':('RPT_DMSK_FN_CASHFLOW',{'NETCASH_OPERATE':'经营活动现金流净额','NETCASH_INVEST':'投资活动现金流净额','NETCASH_FINANCE':'筹资活动现金流净额'})}

def financial(code,market,kind):
    report,fields=FINANCIALS[kind]
    url='https://datacenter-web.eastmoney.com/api/data/v1/get'
    payload=request(url,dict(reportName=report,columns='ALL',filter=f'(SECURITY_CODE="{code}")',pageSize=8,sortColumns='REPORT_DATE',sortTypes=-1)).json()
    rows=payload['result']['data']
    items=[]
    for row in rows:
        if row['SECURITY_CODE']!=code:raise ValueError('财务证券不匹配')
        items.append(dict(report_date=row['REPORT_DATE'][:10],published_date=row.get('NOTICE_DATE','')[:10],
            industry=row.get('INDUSTRY_NAME'),values={label:numeric(row.get(field)) for field,label in fields.items()}))
    if not items:raise ValueError('没有财务数据')
    return dict(source='东方财富财务数据',url=f'https://data.eastmoney.com/bbsj/{code}.html',reports=items,
        units='金额为人民币元，百分比字段单独标明；利润与现金流为年初至报告期累计，非单季度，不能将连续累计报告相加。金融行业口径可能不同。')

def valuation(code,market):
    if market not in ('SH','SZ'):raise ValueError('不支持市场')
    symbol=market.lower()+code
    url='https://qt.gtimg.cn/q='+symbol
    text=request(url).content.decode('gbk')
    match=re.search(r'v_'+symbol+r'="([^"\r\n]*)"',text)
    fields=match.group(1).split('~') if match else []
    if len(fields)<=46 or fields[2]!=code:raise ValueError('估值代码不匹配')
    stamp=datetime.strptime(fields[30],'%Y%m%d%H%M%S').replace(tzinfo=TZ).isoformat()
    return dict(source='腾讯行情',url=url,source_time=stamp,
        pe_ttm=numeric(fields[39]),pb=numeric(fields[46]),total_market_cap_100m_cny=numeric(fields[45]),
        circulating_market_cap_100m_cny=numeric(fields[44]),turnover_pct=numeric(fields[38]),
        notes='市值单位亿元；市盈率和市净率为供应商口径。负值或缺失不应解读为低估；未取得历史估值分位。')

BENCHMARKS={
    ('000001','SH'):('上证综指','sh000001'),
    ('399001','SZ'):('深证成指','sz399001'),
    ('000300','SH'):('沪深300','sh000300'),
    ('000905','SH'):('中证500','sh000905'),
    ('000852','SH'):('中证1000','sh000852'),
    ('399006','SZ'):('创业板指','sz399006'),
    ('000688','SH'):('科创50','sh000688'),
}

def benchmark(code,market):
    identity=(code,market)
    if identity not in BENCHMARKS:raise ValueError('未配置该基准')
    name,symbol=BENCHMARKS[identity]
    url='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'
    # This endpoint requires the final adjustment argument even for price indices;
    # indices are read from `day`, never from stock-style adjusted bars.
    payload=request(url,{'param':symbol+',day,,,140,qfq'}).json()
    data=payload.get('data',{}).get(symbol,{})
    rows=data.get('day')
    if not rows:raise ValueError('指数历史行情为空')
    return dict(source='腾讯指数行情',url=url,name=name,code=code,market=market,
                adjustment='价格指数（非全收益）',**summarize(rows))

def fund_profile(code,market):
    text,page_meta=fund_page(f'jbgk_{code}.html')
    fields={}
    wanted={'基金全称','基金简称','基金代码','基金类型','基金管理人','基金托管人','基金经理人','净资产规模','管理费率','托管费率','销售服务费率','最高申购费率','最高赎回费率','业绩比较基准','跟踪标的'}
    for table in re.findall(r'<table\b.*?</table>',text,re.S|re.I):
        # Some source cells omit </td>; stop at the next cell or row boundary.
        cells=re.findall(r'<(?:th|td)\b[^>]*>(.*?)(?=</?(?:th|td|tr)\b)',table,re.S|re.I)
        for i in range(len(cells)-1):
            label=clean(cells[i])
            if label in wanted:fields[label]=clean(cells[i+1])[:1000]
    if code not in fields.get('基金代码','') or not fields.get('基金类型'):raise ValueError('基金资料不匹配')
    for label in ('投资目标','投资范围'):
        match=re.search('>'+label+r'</label>.*?</h4>.*?<p>(.*?)</p>',text,re.S)
        if match:fields[label]=clean(match.group(1))[:2500]
    return dict(source='天天基金资料页',**page_meta,fields=fields,
        notes='类型与投资范围为资料页信息，不代表当前实际资产比例；费率是页面公布口径，不是个人渠道成交费率，赎回费仍需持有期与具体渠道确认。')

def fund_holdings(code,market):
    url='https://fundmobapi.eastmoney.com/FundMNewApi/FundMNInverstPosition'
    params=dict(FCODE=code,deviceid='local-stock-assistant',plat='Android',product='EFund',version='6.3.8')
    payload=request(url,params).json()
    if not payload.get('Success'):
        # A failed response can be cached upstream; retry once with a cache buster.
        payload=request(url,dict(params,_=str(int(time.time())))).json()
    if not payload.get('Success'):raise ValueError('持仓请求失败')
    period=str(payload.get('Expansion',''))[:10]
    if datetime.strptime(period,'%Y-%m-%d').date()>datetime.now(TZ).date():raise ValueError('持仓报告期晚于今天')
    data=payload['Datas'];items=[]
    for row in data.get('fundStocks',[]):
        weight=numeric(row.get('JZBL'))
        if weight is None or not 0<=Decimal(weight)<=100:raise ValueError('披露比例无效')
        items.append(dict(code=row.get('GPDM'),name=row.get('GPJC'),market={'1':'SH','0':'SZ','116':'HK'}.get(str(row.get('NEWTEXCH')),'OTHER'),
                          weight_pct=weight,industry=row.get('INDEXNAME')))
    coverage=sum((Decimal(x['weight_pct']) for x in items),Decimal(0))
    if coverage>101:raise ValueError('披露比例异常')
    funds=[];seen=set()
    for row in data.get('fundfofs',[]):
        target=str(row.get('TZJJDM') or '')
        checked_code(target)
        if target==code or target in seen:raise ValueError('基金持仓循环或重复')
        seen.add(target)
        weight=numeric(row.get('ZJZBL'))
        if weight is None or not 0<=Decimal(weight)<=100:raise ValueError('基金持仓比例无效')
        funds.append(dict(code=target,name=str(row.get('TZJJMC') or ''),weight_pct=weight))
    fund_coverage=sum((Decimal(x['weight_pct']) for x in funds),Decimal(0))
    if fund_coverage>101:raise ValueError('基金持仓合计异常')
    return dict(source='天天基金披露持仓',url=f'https://fundf10.eastmoney.com/ccmx_{code}.html',report_date=period,
        stocks=items,disclosed_stock_weight_pct=str(coverage),linked_etf=data.get('ETFCODE'),linked_etf_name=data.get('ETFSHORTNAME'),
        disclosed_funds=funds,disclosed_fund_weight_pct=str(fund_coverage),
        disclosed_bonds=[dict(code=r.get('ZQDM'),name=r.get('ZQMC'),weight_pct=numeric(r.get('ZJZBL'))) for r in data.get('fundboods',[])],
        notes='仅为供应商披露的股票、债券及基金重仓部分，有报告期滞后；空列表不证明没有该类资产。基金持仓占比为母基金净资产口径，未在此执行穿透，不将间接资产再次计入总资产。')

def fof_holdings(code,market):
    parent=collect('fund_holdings',code,market)
    if parent['status']!='available':raise ValueError('母基金持仓不可用')
    funds=parent.get('disclosed_funds',[])
    selected=sorted(funds,key=lambda r:Decimal(r['weight_pct']),reverse=True)[:5]
    children=[]
    for row in selected:
        if row['code']==code:raise ValueError('循环基金持仓')
        child=collect('fund_holdings',row['code'],'OTC')
        children.append(dict(code=row['code'],name=row['name'],parent_weight_pct=row['weight_pct'],
            status=child['status'],reason=child.get('reason'),report_date=child.get('report_date'),
            retrieved_at=child.get('retrieved_at'),url=child.get('url'),
            stocks=child.get('stocks',[]),disclosed_bonds=child.get('disclosed_bonds',[]),
            nested_funds_disclosed=len(child.get('disclosed_funds',[])),linked_etf=child.get('linked_etf')))
    return dict(source='天天基金FOF一层披露持仓',url=parent['url'],report_date=parent['report_date'],
        applicable=bool(funds),disclosed_funds=funds,disclosed_fund_weight_pct=parent.get('disclosed_fund_weight_pct'),
        selected_count=len(selected),available_count=sum(c['status']=='available' for c in children),children=children,
        notes='展示母基金披露的基金重仓，仅进一步采集其中占比最高的前5只子基金，不递归。子基金失败独立标记，母子报告期可能不同；子基金股票权重不是母基金股票权重，不计算合成权重或个人间接金额。未披露、未采集及空列表均不表示没有敞口；非完整FOF多层穿透。')

def fund_lookthrough(code,market):
    """Bounded disclosure graph. Edges retain local weights, never implied exposure."""
    root=collect('fund_holdings',code,market)
    if root['status']!='available':raise ValueError('母基金持仓不可用')
    max_depth,max_nodes,max_children=3,12,10
    deadline=time.monotonic()+30
    nodes={code:root};edges=[];queue=[(code,[code],0)]
    expanded=set()
    def creates_cycle(parent,child):
        pending=[child];seen=set()
        while pending:
            current=pending.pop()
            if current==parent:return True
            if current in seen:continue
            seen.add(current)
            pending.extend(e['code'] for e in edges if e['parent_code']==current and e['status']=='available')
        return False
    while queue:
        parent,path,depth=queue.pop(0)
        if parent in expanded:continue
        expanded.add(parent)
        data=nodes[parent]
        if data['status']!='available':continue
        funds=sorted(data.get('disclosed_funds',[]),key=lambda r:Decimal(r['weight_pct']),reverse=True)
        candidates=[dict(r,relation='disclosed_fund') for r in funds]
        target=data.get('linked_etf')
        if target:
            checked_code(target)
            if not any(r['code']==target for r in candidates):
                candidates.insert(0,dict(code=target,name=data.get('linked_etf_name'),weight_pct=None,relation='linked_etf'))
        for i,row in enumerate(candidates):
            child=row['code'];checked_code(child)
            edge=dict(parent_code=parent,code=child,name=row.get('name'),relation=row['relation'],
                      parent_report_date=data.get('report_date'),parent_weight_pct=row['weight_pct'],depth=depth+1)
            reason=None
            if child in path or creates_cycle(parent,child):reason='cycle'
            elif depth>=max_depth:reason='depth_limit'
            elif i>=max_children:reason='branch_limit'
            elif child not in nodes and len(nodes)>=max_nodes:reason='node_limit'
            elif child not in nodes and time.monotonic()>=deadline:reason='time_limit'
            if reason:
                edge.update(status='not_collected',reason=reason)
            else:
                if child not in nodes:nodes[child]=collect('fund_holdings',child,'OTC')
                result=nodes[child]
                edge.update(status=result['status'],reason=result.get('reason'),child_report_date=result.get('report_date'))
                if result['status']=='available':queue.append((child,path+[child],depth+1))
            edges.append(edge)
    # A cross-branch cycle can reuse a node without recursively expanding it.
    return dict(source='天天基金披露持仓多层关系',url=root['url'],report_date=root['report_date'],root_code=code,
        nodes=[dict(code=c,**{k:v for k,v in data.items() if k in ('status','reason','report_date','retrieved_at','url','stocks','disclosed_bonds','disclosed_funds','linked_etf')}) for c,data in nodes.items()],
        edges=edges,limits=dict(max_depth=max_depth,max_nodes=max_nodes,max_children=max_children,request_budget_seconds=30),
        available_nodes=sum(n['status']=='available' for n in nodes.values()),
        incomplete_edges=sum(e['status']!='available' for e in edges),complete_portfolio=False,
        notes='最多穿透3层、12只基金（含母基金），每层节点最多10个子基金；30秒后不再启动新节点请求，单次请求仍受自身超时限制。只基于已披露重仓；无后续边不代表完整资产或没有间接持仓。节点复用避免重复请求，循环与限额停止保留原因。边上比例只属于该层母基金，缺失保持未知；母子报告期可能不同，不连乘为当前敞口，不合计为个人资产。')

def linked_holdings(code,market):
    parent=collect('fund_holdings',code,market)
    if parent['status']!='available':raise ValueError('母基金持仓不可用')
    target=parent.get('linked_etf')
    if not target:
        return dict(source='天天基金披露持仓',url=parent['url'],applicable=False,
                    notes='该次披露接口未标记目标ETF，未执行联接穿透；不等于已证明不存在间接持仓。')
    checked_code(target)
    if target==code:raise ValueError('循环联接')
    underlying=collect('fund_holdings',target,'OTC')
    if underlying['status']!='available':raise ValueError('目标ETF持仓不可用')
    return dict(source='天天基金目标ETF披露持仓',url=underlying['url'],applicable=True,
        parent_report_date=parent['report_date'],target_etf=target,target_name=parent.get('linked_etf_name'),
        target_report_date=underlying['report_date'],target_stocks=underlying['stocks'],
        parent_target_weight_pct=None,
        notes='仅一层目标ETF股票重仓展示。未取得母基金持有目标ETF的实际比例，不能直接将目标权重当成母基金权重，也不能计算个人间接金额；报告期可能不同。')

def industry_history(code,market):
    info=collect('valuation_history',code,market)
    if info['status']!='available':raise ValueError('行业资料不可用')
    industry=info.get('industry'); raw=str(info.get('source_industry_code') or '')
    if not re.fullmatch(r'\d{3,4}',raw):raise ValueError('行业代码不可映射')
    board='BK'+raw.zfill(4)
    url='https://push2his.eastmoney.com/api/qt/stock/kline/get'
    data=request(url,dict(secid='90.'+board,klt=101,fqt=0,lmt=140,end='20500101',
         fields1='f1,f2,f3,f4,f5,f6',fields2='f51,f52,f53,f54,f55,f56,f57')).json()['data']
    if not data or data.get('code')!=board or data.get('name')!=industry:
        raise ValueError('行业指数名称或代码不匹配')
    rows=[row.split(',')[:6] for row in data['klines']]
    return dict(source='东方财富行业板块指数',url=f'https://quote.eastmoney.com/bk/90.{board}.html',
                name=industry,code=board,adjustment='供应商行业板块价格指数',**summarize(rows),
                notes='按供应商行业代码映射并核对名称；板块分类可能变化，不代表个股唯一业务暴露。')

def fund_history(code,market):
    url=f'https://fund.eastmoney.com/pingzhongdata/{code}.js'
    text=request(url).text
    match=re.search(r'\bData_netWorthTrend\s*=\s*(\[.*?\])\s*;',text,re.S)
    if not match:raise ValueError('缺少净值序列')
    all_entries=json.loads(match.group(1))[-751:]
    entries=all_entries[-121:]
    if not entries:raise ValueError('净值序列为空')
    rows=[]
    distributions=[]
    seen_dates=set()
    for row in entries:
        day=datetime.fromtimestamp(int(row['x'])/1000,TZ).strftime('%Y-%m-%d')
        if day in seen_dates:raise ValueError('净值日期重复')
        seen_dates.add(day)
        nav=numeric(row.get('y'))
        if nav is None or Decimal(nav)<=0:raise ValueError('单位净值无效')
        rows.append([day,nav,nav,nav,nav,'0'])
        unit_money=str(row.get('unitMoney') or '').strip()
        match_dividend=re.search(r'现金\s*([0-9]+(?:\.[0-9]+)?)\s*元?',unit_money)
        amount=numeric(match_dividend.group(1)) if match_dividend else None
        if amount is not None and Decimal(amount)>0:
            distributions.append(dict(date=day,cash_per_unit=amount,source_text=unit_money))
    result=summarize(rows)
    result.pop('latest_volume_vs_previous_20',None)
    from fund_risk import performance
    risk=performance(all_entries)
    if risk['status']=='unavailable' and any(r.get('unitMoney')=='分红：每10份派现金元' for r in all_entries):
        try:
            from fund_risk import dividend_records
            html,meta=fund_page(f'fhsp_{code}.html')
            risk=performance(all_entries,dividend_records(html,code))
            risk['distribution_source']=dict(source='天天基金分红送配详情（同供应商）',**meta)
        except (ValueError,httpx.HTTPError):
            risk['distribution_lookup_error']='公开分红表补充失败，未推算金额'
    return dict(source='东方财富基金净值',url=url,adjustment='单位净值（未进行分红再投资复权）',
        performance=risk,
        cash_distributions=distributions,
        distribution_scope=dict(sample_start=result['start_date'],sample_end=result['end_date'],
            event_count=len(distributions),notes='仅列出本次净值历史样本内供应商明确提供的每份现金分红；不代表完整分红历史或你的实际到账金额。'),
        notes='净值变化未进行分红再投资复权；样本内现金分红单独列出，不能直接把净值下降归因于投资亏损，也不能将样本分红当作总收益。',**result)

def fund_allocation(code,market):
    url=f'https://fund.eastmoney.com/pingzhongdata/{code}.js'
    text=request(url).text
    identity=re.search(r'\bvar\s+fS_code\s*=\s*[\"\x27](\d{6})[\"\x27]\s*;',text)
    if not identity or identity.group(1)!=code:raise ValueError('基金资料代码不匹配')
    assignment=re.search(r'\bvar\s+Data_assetAllocation\s*=\s*',text)
    if not assignment:raise ValueError('缺少资产配置')
    # Decode JSON data only; do not evaluate the provider's JavaScript.
    data,end=json.JSONDecoder().raw_decode(text[assignment.end():])
    if not text[assignment.end()+end:].lstrip().startswith(';'):
        raise ValueError('资产配置不是独立JSON赋值')
    dates=data['categories']
    if not dates or len(dates)>40 or len(set(dates))!=len(dates):raise ValueError('配置报告期无效')
    for day in dates:
        if datetime.strptime(day,'%Y-%m-%d').date()>datetime.now(TZ).date():raise ValueError('配置报告期晚于今天')
    fields={'股票占净比':'stock_weight_pct','债券占净比':'bond_weight_pct',
            '现金占净比':'cash_weight_pct','净资产':'net_assets_100m_cny'}
    reports={day:dict(report_date=day) for day in dates}
    seen=set()
    for series in data['series']:
        label=series.get('name')
        if label not in fields:continue
        if label in seen or len(series['data'])!=len(dates):raise ValueError('资产配置字段重复或长度不匹配')
        seen.add(label)
        for day,value in zip(dates,series['data']):
            number=numeric(value)
            if value not in (None,'','--','---','-') and number is None:raise ValueError('资产配置数值无效')
            if label=='净资产' and number is not None and Decimal(number)<0:raise ValueError('净资产无效')
            reports[day][fields[label]]=number
    if not any(r.get(fields[label]) is not None for r in reports.values() for label in fields if label!='净资产'):
        raise ValueError('没有有效的资产配置比例')
    items=sorted(reports.values(),key=lambda r:r['report_date'])
    return dict(source='天天基金披露资产配置',url=url,report_date=items[-1]['report_date'],reports=items,
        latest=items[-1],units='比例为占基金净资产百分比；净资产单位亿元。',
        notes='按披露报告期列出股票、债券和现金占净比，不是实时仓位。各比例不保证合计100%，不归一化或反推其他资产；未列出项目视为未知。联接基金持有的ETF及FOF持有的基金不等同于直接股票，此数据不能替代全资产穿透，也不能证明对冲效果。')

LOADERS={'announcements':announcements,'valuation':valuation,'benchmark':benchmark,
         'announcement_texts':announcement_texts,'valuation_history':valuation_history,'peer_valuation':peer_valuation,
         'industry_history':industry_history,'linked_holdings':linked_holdings,'fof_holdings':fof_holdings,'fund_lookthrough':fund_lookthrough,
         'fund_profile':fund_profile,'fund_holdings':fund_holdings,'fund_history':fund_history,'fund_allocation':fund_allocation,
         **{kind:(lambda code,market,kind=kind:financial(code,market,kind)) for kind in FINANCIALS}}

def relative_performance(history,index):
    if history.get('status')!='available' or index.get('status')!='available':return None
    own={b['date']:Decimal(b['close']) for b in history['bars']}
    base={b['date']:Decimal(b['close']) for b in index['bars']}
    dates=sorted(set(own)&set(base))
    if len(dates)<2:return None
    results={}
    for n in (5,20,60):
        if len(dates)>n:
            first,last=dates[-n-1],dates[-1]
            results[str(n)]=dict(start=first,end=last,excess_pct_points=str(((own[last]/own[first]-base[last]/base[first])*100).quantize(Decimal('.01'))))
    return dict(benchmark=index.get('name','沪深300价格指数'),periods=results,notes='使用双方共有日期；超额为区间涨跌百分点差，非风险调整收益，不适合作为所有资产的业绩基准。')

def overlaps(assets):
    direct={(a['market'],a['code']) for a in assets if a['kind']=='stock'}
    direct_funds={a['code'] for a in assets if a['kind'] in ('fund','etf')}
    holdings={};matches=[];linked_matches=[];fof_matches=[];fund_matches=[]
    for a in assets:
        research=a.get('research',{})
        data=research.get('fund_holdings',{})
        if data.get('status')=='available':
            for row in data.get('disclosed_funds',[]):
                if row['code'] in direct_funds:
                    fund_matches.append(dict(fund_code=a['code'],code=row['code'],name=row['name'],
                        report_date=data['report_date'],parent_weight_pct=row['weight_pct']))
            for row in data.get('stocks',[]):
                key=(row['market'],row['code'])
                item=dict(fund_code=a['code'],report_date=data['report_date'],weight_pct=row['weight_pct'])
                holdings.setdefault(key,[]).append(item)
                if key in direct:matches.append(dict(market=key[0],code=key[1],name=row['name'],**item))
        linked=research.get('linked_holdings',{})
        if linked.get('status')=='available' and linked.get('applicable'):
            for row in linked.get('target_stocks',[]):
                key=(row['market'],row['code'])
                if key in direct:
                    linked_matches.append(dict(market=key[0],code=key[1],name=row['name'],
                        fund_code=a['code'],target_etf=linked.get('target_etf'),
                        target_report_date=linked.get('target_report_date'),target_weight_pct=row['weight_pct'],
                        parent_target_weight_pct=linked.get('parent_target_weight_pct')))
        fof=research.get('fof_holdings',{})
        if fof.get('status')=='available':
            for child in fof.get('children',[]):
                if child.get('status')!='available':continue
                for row in child.get('stocks',[]):
                    if (row['market'],row['code']) in direct:
                        fof_matches.append(dict(fund_code=a['code'],child_fund_code=child['code'],
                            parent_report_date=fof.get('report_date'),child_report_date=child.get('report_date'),
                            parent_weight_pct=child['parent_weight_pct'],child_stock_weight_pct=row['weight_pct'],
                            market=row['market'],code=row['code'],name=row['name']))
    return dict(direct_stock_matches=matches,linked_etf_stock_matches=linked_matches,
        fof_stock_matches=fof_matches,direct_fund_matches=fund_matches,
        fund_shared_stocks=[dict(market=k[0],code=k[1],funds=v) for k,v in holdings.items() if len(v)>1],
        notes='仅比较已披露部分，报告日期可能不同。FOF仅查看前五大子基金的一层重仓，匹配只表示历史披露重叠，不计算合成权重或个人间接金额；联接ETF未取得母基金实际持有比例。未命中不代表没有重叠，也不代表当前实际暴露或对冲效果。')

def model_evidence(evidence):
    """Keep complete evidence locally; bound prose sent to the selected model."""
    def project(value,text_limit=6000,budget=None):
        if budget is None:budget=[36000]
        if isinstance(value,list):
            if value and any(isinstance(v,dict) and 'pages' in v for v in value):
                share=budget[0]//len(value);result=[]
                for v in value:
                    local=[share];result.append(project(v,text_limit,local));budget[0]-=share-local[0]
                return result
            return [project(v,text_limit,budget) for v in value]
        if not isinstance(value,dict):return value
        result={}
        # PDF evidence takes precedence over duplicate summaries and opinions.
        for k in sorted(value,key=lambda k:0 if k=='announcement_pdfs' else 1):
            v=value[k]
            if k in ('bars','observations','return_series'):continue
            if k=='pages' and isinstance(v,list):
                share=min(1500,budget[0]//max(1,len(v)))
                result[k]=[project(p,share,budget) for p in v]
                result['model_pdf_scope']='各已提取页按额度保留摘录，单页最多1500字；非完整正文，完整提取文本留在本机。'
            elif k=='text' and isinstance(v,str):
                take=min(len(v),text_limit,budget[0])
                # Keep introduction and a keyword-centred excerpt, not just page prefixes.
                prefix=min(120,take//3)
                match=re.search('无法表示意见|终止上市|重大风险|减值|担保|经营活动|营业收入|净利润',v[prefix:]) if take>=100 else None
                start=prefix+match.start() if match else 0
                result[k]=(v[:prefix]+v[max(prefix,start-30):max(prefix,start-30)+take-prefix]) if start and len(v)>take else v[:take]
                budget[0]-=len(result[k])
                if start and len(v)>take:result['model_excerpt_selection']='页首及风险/财务关键词附近的非连续摘录'
                if take<len(v):result['model_excerpt_truncated']=True
            else:result[k]=project(v,text_limit,budget)
        return result
    if isinstance(evidence,dict) and evidence.get('assets'):
        def has_text(v):
            if isinstance(v,list):return any(has_text(x) for x in v)
            if isinstance(v,dict):return any(bool(x) if k=='text' else has_text(x) for k,x in v.items())
            return False
        count=sum(has_text(a) for a in evidence['assets']);share=30000//max(1,count)
        result=project({k:v for k,v in evidence.items() if k!='assets'},budget=[6000])
        result['assets']=[project(a,budget=[share if has_text(a) else 0]) for a in evidence['assets']]
    else:result=project(evidence)
    if isinstance(result,dict):
        result['model_text_scope']='所有正文摘录最多36000字：有正文的标的均分30000字，公共资料6000字；标的内部优先PDF、各文件及页面均分额度。摘录不是全文，未传入内容不能当作已阅读。'
    return result
