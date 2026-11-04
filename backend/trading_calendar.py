"""Mainland exchange holiday calendar; unknown years never imply open markets."""
import json,re
from datetime import date,datetime,timedelta,timezone,time
from pathlib import Path
from html import unescape
import httpx

SOURCE='https://www.sse.com.cn/disclosure/dealinstruc/closed/'
TZ=timezone(timedelta(hours=8))

def parse_schedule(html):
    heading=re.search(r'(\d{4})年休市安排',html)
    if not heading:raise ValueError('未找到年度休市安排')
    year=int(heading[1]);holidays=set();names=set()
    for row in re.findall(r'<tr\b[^>]*>(.*?)</tr>',html,re.S|re.I):
        cells=re.findall(r'<td\b[^>]*>(.*?)</td>',row,re.S|re.I)
        if len(cells)!=2:continue
        name=re.sub('<[^>]+>','',cells[0]).strip().rstrip('：:')
        if name not in ('元旦','春节','清明节','劳动节','端午节','中秋节','国庆节'):continue
        text=unescape(re.sub('<[^>]+>','',cells[1])).strip()
        m=re.match(r'(\d+)月(\d+)日[^至，。]*至(?:(\d+)月)?(\d+)日[^，。]*休市',text)
        if m:
            start=date(year,int(m[1]),int(m[2]));end=date(year,int(m[3] or m[1]),int(m[4]))
        else:
            m=re.match(r'(\d+)月(\d+)日[^，。]*休市',text)
            if not m:raise ValueError('无法核实休市日期')
            start=end=date(year,int(m[1]),int(m[2]))
        if not 0<=(end-start).days<=15:raise ValueError('休市区间无效')
        holidays.update((start+timedelta(days=i)).isoformat() for i in range((end-start).days+1));names.add(name)
    if len(names)!=7 or not 15<=len(holidays)<=45:raise ValueError('年度休市安排不完整，保留原日历')
    return dict(year=year,holidays=sorted(holidays),source=SOURCE,checked_at=datetime.now(TZ).isoformat())

class TradingCalendar:
    def __init__(self,db=None):
        self.db=db;self.error=None
        seed=json.loads(Path(__file__).with_name('trading_calendar_seed.json').read_text(encoding='utf-8'))
        self.years={seed['year']:seed}
        if db:
            with db() as c:rows=c.execute("SELECT body FROM settings WHERE id LIKE 'trading-calendar:%'").fetchall()
            for row in rows:
                try:
                    data=json.loads(row[0]);year=int(data['year'])
                    if data['source']!=SOURCE or not 15<=len(data['holidays'])<=45:continue
                    if any(date.fromisoformat(d).year!=year for d in data['holidays']):continue
                    self.years[year]=data
                except (ValueError,KeyError,TypeError):continue
    def is_trading_day(self,day):
        if day.year not in self.years:return None
        return day.weekday()<5 and day.isoformat() not in self.years[day.year]['holidays']
    def previous(self,day):
        for offset in range(1,370):
            candidate=day-timedelta(days=offset);state=self.is_trading_day(candidate)
            if state is None:return None
            if state:return candidate.isoformat()
        return None
    def status(self,now):
        day=now.astimezone(TZ).date();state=self.is_trading_day(day);data=self.years.get(day.year,{})
        return dict(date=day.isoformat(),known=state is not None,trading_day=state,
            reason='交易日历尚未覆盖当前年份，自动监控与复盘暂停' if state is None else '交易日' if state else '周末休市' if day.weekday()>=5 else '节假日休市',
            source=SOURCE,checked_at=data.get('checked_at'),refresh_error=self.error,previous_trading_day=self.previous(day))
    def market_open(self,now):
        local=now.astimezone(TZ);clock=local.time()
        return self.is_trading_day(local.date()) is True and (time(9,30)<=clock<=time(11,30) or time(13)<=clock<=time(15))
    def refresh(self):
        try:
            response=httpx.get(SOURCE,timeout=12,follow_redirects=True);response.raise_for_status()
            data=parse_schedule(response.content.decode('utf-8'));year=data['year']
            if self.db:
                with self.db() as c:c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('trading-calendar:'+str(year),json.dumps(data,ensure_ascii=False)))
            self.years[year]=data;self.error=None
        except Exception:self.error='官网日历更新失败，继续使用已核实年度；未覆盖年份保持暂停'
