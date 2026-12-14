"""Local assessment, watch-list and model profile endpoints."""
import json
import secrets
from datetime import datetime,timedelta
from fastapi import Request
from research_sources import now
from assessments import parse
from business_state import result_status

def install(app,db,assets,read_model):
    heartbeat={'at':None}
    def notifications_enabled():
        with db() as c:row=c.execute("SELECT body FROM settings WHERE id='desktop-notifications'").fetchone()
        return json.loads(row[0])['enabled'] if row else True
    @app.post('/api/desktop/notifications')
    async def desktop_notifications(request:Request):
        body=await request.json()
        if type(body.get('enabled')) is not bool:raise ValueError('通知开关无效')
        with db() as c:c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('desktop-notifications',json.dumps(dict(enabled=body['enabled']))))
        return dict(notifications_enabled=body['enabled'])
    @app.get('/api/health')
    def health():return dict(application='stock-assistant',status='ok',time=now())
    @app.post('/api/desktop/heartbeat')
    def desktop_heartbeat():heartbeat['at']=now();return dict(ok=True)
    @app.get('/api/desktop/status')
    def desktop_status():
        return dict(connected=bool(heartbeat['at'] and (datetime.fromisoformat(now())-datetime.fromisoformat(heartbeat['at'])).total_seconds()<90),last_seen=heartbeat['at'],notifications_enabled=notifications_enabled())
    @app.get('/api/desktop/recaps')
    def desktop_recaps():
        cutoff=(datetime.fromisoformat(now())-timedelta(days=1)).isoformat()
        with db() as c:rows=c.execute("SELECT id,status,finished_at,input_json FROM analyses WHERE purpose='recap' AND status IN ('completed','failed','interrupted') AND finished_at>=? ORDER BY requested_at DESC LIMIT 10",(cutoff,)).fetchall()
        return [dict(id=r[0],status=r[1],finished_at=r[2],result_status=result_status(json.loads(r[3] or '{}')) if r[1]=='completed' else r[1]) for r in rows]
    def recent():
        with db() as c:rows=c.execute("""
            WITH matched AS (
                SELECT analyses.id,requested_at,json_extract(input_json,'$.captured_at') AS captured_at,stage.value,
                    json_extract(stage.value,'$.asset.market')||'|'||json_extract(stage.value,'$.asset.kind')||'|'||
                    json_extract(stage.value,'$.asset.code') AS asset_key
                FROM analyses,json_each(input_json,'$.analysis_pipeline.stages') AS stage
                WHERE analyses.status='completed' AND COALESCE(json_extract(input_json,'$.account_changed'),0)=0
                    AND json_extract(stage.value,'$.status')='completed'
                    AND json_type(stage.value,'$.asset')='object' AND json_type(stage.value,'$.assessment')='object'
                    AND COALESCE(json_extract(stage.value,'$.research_reused'),0)=0
            ), ranked AS (
                SELECT *,row_number() OVER (PARTITION BY asset_key ORDER BY requested_at DESC,id DESC) AS position FROM matched
            ) SELECT id,json_object('captured_at',captured_at,'analysis_pipeline',
                json_object('stages',json_array(json(value)))) FROM ranked WHERE position=1
        """).fetchall()
        found={}
        for record_id,body in rows:
            data=json.loads(body)
            if data.get('account_changed'):continue
            for stage in data.get('analysis_pipeline',{}).get('stages',[]):
                asset=stage.get('asset');a=stage.get('assessment')
                if not asset or not a or stage.get('research_reused'):continue
                key='|'.join(str(asset[k]) for k in ('market','kind','code'))
                if key not in found:
                    found[key]=dict(key=key,record_id=record_id,stage_id=stage['id'],asset=asset,assessment=a,
                        assessed_at=stage.get('finished_at'),captured_at=data.get('captured_at'),reused=stage.get('reused',False))
        return list(found.values())
    def selected(body):
        item=next((a for a in recent() if a['key']==body.get('key') and a['record_id']==body.get('record_id')),None)
        if not item:raise ValueError('评估已更新，请刷新后操作')
        current=next((a for a in assets() if '|'.join(str(a[k]) for k in ('market','kind','code'))==item['key']),None)
        if not current or current['quantity']!=item['asset']['quantity'] or ('total_cost' in item['asset'] and current.get('total_cost')!=item['asset'].get('total_cost')):raise ValueError('持仓或成本已变化，请重新分析')
        if datetime.fromisoformat(now())-datetime.fromisoformat(item['captured_at'])>timedelta(days=7):raise ValueError('评估超过7天，请重新分析')
        parse(json.dumps(item['assessment']),current)
        return item
    @app.get('/api/assessments')
    def assessments():return recent()
    @app.post('/api/assessments/adopt')
    async def adopt(request:Request):
        item=selected(await request.json());a=item['assessment'];asset=item['asset']
        if a['strategy']=='pending':raise ValueError('证据不足不能采纳，请先处理缺项')
        with db() as c:
            c.execute('INSERT OR REPLACE INTO holding_strategies VALUES (?,?,?,?,?,?)',
                (asset['market'],asset['kind'],asset['code'],a['strategy'],a['adjustment'],a['reason'][:1000]))
            c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('adopted:'+item['key'],json.dumps(dict(record_id=item['record_id'],at=now()))))
        return dict(ok=True)
    @app.get('/api/watch-items')
    def watches():
        with db() as c:return [json.loads(r[0]) for r in c.execute("SELECT body FROM settings WHERE id LIKE 'watch:%' ORDER BY id")]
    @app.post('/api/assessments/watch')
    async def add_watch(request:Request):
        item=selected(await request.json());a=item['assessment']
        with db() as c:
            for category in ('watch','invalidations','missing'):
                for i,text in enumerate(a[category]):
                    identity='watch:'+item['record_id']+':'+item['key']+':'+category+':'+str(i)
                    data=dict(id=identity,code=item['asset']['code'],name=item['asset']['name'],text=text,category=category,
                        record_id=item['record_id'],created_at=now(),done=False)
                    c.execute('INSERT OR IGNORE INTO settings VALUES (?,?)',(identity,json.dumps(data,ensure_ascii=False)))
        return watches()
    @app.post('/api/watch-items/update')
    async def update_watch(request:Request):
        body=await request.json()
        if type(body.get('done')) is not bool:raise ValueError('待办状态无效')
        with db() as c:
            row=c.execute("SELECT body FROM settings WHERE id=? AND id LIKE 'watch:%'",(body.get('id'),)).fetchone()
            if not row:raise ValueError('待办不存在')
            data=json.loads(row[0]);data.update(done=body['done'],updated_at=now())
            c.execute('UPDATE settings SET body=? WHERE id=?',(json.dumps(data,ensure_ascii=False),body['id']))
        return watches()
    @app.post('/api/assessments/alert')
    async def adopt_alert(request:Request):
        item=selected(await request.json());p=item['assessment'].get('price_alert');asset=item['asset']
        if not p:raise ValueError('没有有效价格提醒草案')
        with db() as c:
            exists=c.execute('SELECT 1 FROM alert_rules WHERE market=? AND kind=? AND code=? AND direction=? AND threshold=?',
                (asset['market'],asset['kind'],asset['code'],p['direction'],p['threshold'])).fetchone()
            if not exists:c.execute('INSERT INTO alert_rules VALUES (?,?,?,?,?,?,?,?,?)',
                (secrets.token_urlsafe(18),asset['market'],asset['kind'],asset['code'],asset['name'],p['direction'],p['threshold'],1,0))
        return dict(ok=True)
    @app.get('/api/model-profiles')
    def profiles():
        with db() as c:rows=c.execute("SELECT id,body FROM settings WHERE id LIKE 'profile:%'").fetchall()
        from chat_protocol import settings as protocol_settings
        return [dict(id=i,label=(d:=json.loads(b))['label'],base_url=d['base_url'],model=d['model'],has_key=bool(d.get('secret')),**protocol_settings(d)) for i,b in rows]
    @app.post('/api/model-profiles/save')
    async def save_profile(request:Request):
        b=await request.json();label=b.get('label');m=read_model()
        if not m:raise ValueError('先保存当前模型配置')
        if not isinstance(label,str) or not 1<=len(label.strip())<=60:raise ValueError('配置名称须为1至60字')
        with db() as c:
            c.execute('INSERT INTO settings VALUES (?,?)',('profile:'+secrets.token_urlsafe(12),json.dumps(dict(m,label=label.strip()))))
        return profiles()
    @app.post('/api/model-profiles/activate')
    async def activate(request:Request):
        b=await request.json()
        with db() as c:
            row=c.execute("SELECT body FROM settings WHERE id=? AND id LIKE 'profile:%'",(b.get('id'),)).fetchone()
            if not row:raise ValueError('模型配置不存在')
            m=json.loads(row[0]);m.pop('label',None)
            c.execute("INSERT OR REPLACE INTO settings VALUES ('model',?)",(json.dumps(m),))
        return dict(ok=True)
    @app.post('/api/model-profiles/delete')
    async def delete(request:Request):
        b=await request.json()
        with db() as c:c.execute("DELETE FROM settings WHERE id=? AND id LIKE 'profile:%'",(b.get('id'),))
        return profiles()
    return dict(assessments=recent)
