"""Sample total returns assuming reinvestment; never personal account returns."""
import math
import re
import statistics
from datetime import datetime
from research import TZ

def dividend_records(html,code):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(html,'html.parser')
    if not soup.title or f'({code})' not in soup.title.get_text():raise ValueError('分红基金身份不匹配')
    result={}
    for table in soup.select('table'):
        headers=[c.get_text(strip=True) for c in table.select('th')]
        if '除息日' not in headers or '每10份分红' not in headers:continue
        for row in table.select('tr'):
            cells=[c.get_text(strip=True) for c in row.select('td')]
            if len(cells)!=len(headers):continue
            day=cells[headers.index('除息日')]
            amount=re.fullmatch(r'每10份派现金([0-9]+(?:\.[0-9]+)?)元',cells[headers.index('每10份分红')])
            if not amount:continue
            datetime.strptime(day,'%Y-%m-%d')
            if day in result:raise ValueError('重复除息日')
            result[day]=float(amount.group(1))/10
    return result

def performance(entries,distributions=None):
    try:
        series=[];previous=None;previous_date=None;level=1.0;events=0
        for row in entries:
            date=datetime.fromtimestamp(int(row['x'])/1000,TZ).date()
            if date>datetime.now(TZ).date() or (previous_date and date<=previous_date):
                raise ValueError('净值日期重复、乱序或晚于今天')
            nav=float(row['y'])
            if not math.isfinite(nav) or nav<=0:raise ValueError('无效净值')
            action=str(row.get('unitMoney') or '').strip()
            match=re.fullmatch(r'每份派现金\s*([0-9]+(?:\.[0-9]+)?)\s*元',action)
            dividend=float(match.group(1)) if match else 0
            if action and not match:
                if action=='分红：每10份派现金元' and date.isoformat() in (distributions or {}):
                    dividend=distributions[date.isoformat()]
                else:raise ValueError('存在未识别分红或拆分事件，停止计算复权收益')
            if previous is not None:
                level*=(nav+dividend)/previous
                if not math.isfinite(level):raise ValueError('收益序列异常')
                if dividend:events+=1
            series.append(dict(date=date.isoformat(),value=level))
            previous=nav;previous_date=date
        if len(series)<2:raise ValueError('净值样本不足')
        values=[r['value'] for r in series]
        returns=[b/a-1 for a,b in zip(values,values[1:])]
        peak=values[0];drawdown=0
        for v in values:peak=max(peak,v);drawdown=min(drawdown,v/peak-1)
        fields={'样本起点':series[0]['date'],'样本终点':series[-1]['date'],'净值样本数':len(series),
            '样本含分红再投资收益率（%）':round((values[-1]/values[0]-1)*100,2),
            '样本最大回撤（%）':round(drawdown*100,2),
            '年化波动率（%，至少60个间隔）':round(statistics.stdev(returns)*math.sqrt(252)*100,2) if len(returns)>=60 else None,
            '样本分红事件数':events}
        for n in (20,60,120,250):
            fields[f'{n}个净值间隔收益率（%）']=round((values[-1]/values[-n-1]-1)*100,2) if len(values)>n else None
        return dict(status='available',source='公开单位净值及每份现金分红计算',end_date=series[-1]['date'],fields=fields,return_series=series,
            supplementary_dividends=distributions or {},
            notes='最多751个净值点；假设现金分红于除息日按当日净值再投资，依赖供应商事件完整性；不是个人实际收益或官方复权序列。未识别拆分/分红停止计算。波动率以252个观察间隔年化，缺失日期不补值，QDII假期及净值平滑会影响比较。')
    except (ValueError,KeyError,TypeError,OverflowError) as exc:
        return dict(status='unavailable',reason=str(exc),return_series=[])

def comparisons(assets):
    funds=[a for a in assets if a.get('research',{}).get('fund_performance',{}).get('status')=='available']
    items=[]
    for i,a in enumerate(funds):
        for b in funds[i+1:]:
            left={r['date']:r['value'] for r in a['research']['fund_performance']['return_series']}
            right={r['date']:r['value'] for r in b['research']['fund_performance']['return_series']}
            dates=sorted(left.keys()&right.keys())[-251:]
            x=[left[t]/left[s]-1 for s,t in zip(dates,dates[1:])]
            y=[right[t]/right[s]-1 for s,t in zip(dates,dates[1:])]
            corr=None
            if len(x)>=60:
                mx=statistics.mean(x);my=statistics.mean(y)
                denom=math.sqrt(sum((v-mx)**2 for v in x)*sum((v-my)**2 for v in y))
                if denom>0:corr=round(max(-1,min(1,sum((u-mx)*(v-my) for u,v in zip(x,y))/denom)),4)
            items.append(dict(title=f"{a['name']} / {b['name']}",
                left={k:a.get(k) for k in ('market','kind','code','name')},right={k:b.get(k) for k in ('market','kind','code','name')},date=dates[-1] if dates else None,
                values={'共同起点':dates[0] if dates else None,'共同终点':dates[-1] if dates else None,
                        '共同日期间隔数':len(x),'收益相关系数':corr},
                text='至少60个共同日期间隔；零波动不计算。同日期跨市场收益并非同步，相关性仅为历史线索，不保证对冲；缺失样本不当作零。'))
    return dict(status='available' if items else 'unavailable',reason=None if items else '可比较基金不足两只',
        excluded=[dict(code=a['code'],name=a['name'],reason=a.get('research',{}).get('fund_performance',{}).get('reason','缺少可用收益序列')) for a in assets if a.get('kind') in ('fund','etf') and a not in funds],
        source='已保存基金收益样本计算',items=items,notes='基金按市场、类型和代码匹配；缺少有效收益的基金单独列入excluded，不参与比较，不能据其缺席推断名称代码错配。基金两两比较，最多最近250个共同日期间隔；不是组合回测，不代表未来分散效果。')
