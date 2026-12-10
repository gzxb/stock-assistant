"""Scoped, confirmed memory storage and explicit migration from version 1202."""
import json
import re
from investment import digest

FIELDS=('id','session_id','scope','source_session_id','source_message_id','kind','body',
        'status','created_at','expires_at','invalidation_reason')


def save(connection,value):
    data={k:value.get(k) for k in FIELDS}
    if data['scope']=='global':data['session_id']=None
    source=connection.execute('SELECT session_id FROM chat_messages WHERE id=?',(data['source_message_id'],)).fetchone()
    if source:data['source_session_id']=source[0]
    else:data['source_message_id']=None;data['source_session_id']=None
    placeholders=','.join('?' for _ in FIELDS)
    connection.execute('INSERT INTO chat_memories('+','.join(FIELDS)+') VALUES ('+placeholders+') ON CONFLICT(id) DO UPDATE SET '+','.join(k+'=excluded.'+k for k in FIELDS if k!='id'),tuple(data[k] for k in FIELDS))
    if connection.execute("SELECT 1 FROM sqlite_master WHERE name='chat_memory_targets'").fetchone():
        connection.execute('INSERT INTO chat_memory_targets VALUES (?,?,?) ON CONFLICT(memory_id) DO UPDATE SET security_key=excluded.security_key,topic=excluded.topic',
                           (data['id'],value.get('security_key'),value.get('topic') or ''))


def applicable(value,session):
    target=value.get('security_key')
    return not target or session['kind']=='portfolio' or (session['kind']=='security' and target==session['security_key'])


def conflict_check(c,value,visible,choices,now):
    """Conservative candidates, never an assertion of semantic contradiction."""
    candidates=[]
    pairs=(('长期','短期'),('保留','清仓'),('减少','频繁'),('追加','不追加'),('买入','卖出'))
    for old in visible:
        if old['id']==value['id'] or old['status']!='confirmed' or old.get('expires_at') and old['expires_at']<=now:continue
        if old.get('security_key')!=value.get('security_key') or old['kind']!=value['kind']:continue
        if old['scope']=='session' and value['scope']=='session' and old['session_id']!=value['session_id']:continue
        same_topic=bool(value.get('topic') and value['topic']==old.get('topic'))
        opposite=any((a in old['body'] and b in value['body']) or (b in old['body'] and a in value['body']) for a,b in pairs)
        duplicate=old['body'].strip()==value['body'].strip()
        if same_topic or opposite or duplicate:
            candidates.append({**old,'conflict_reason':'同一主题，请核对是否替换' if same_topic else '内容重复' if duplicate else '发现相反或相近偏好词，请自行核对'})
    if not candidates:return None
    signature=digest([{k:value.get(k) for k in ('body','scope','session_id','security_key','topic','kind')},
                      [{k:v.get(k) for k in ('id','body','scope','session_id','security_key','topic','status')} for v in candidates]])
    if choices.get('conflict_signature')!=signature or choices.get('conflict_action') not in ('keep_both','replace'):
        return dict(ok=False,requires_conflict_choice=True,conflicts=candidates,conflict_signature=signature,
                    message='存在可能冲突或重复的记忆；尚未保存，也没有停用旧项。请选择同时保留、替换列出的旧项或取消。')
    if choices['conflict_action']=='replace':
        for old in candidates:
            c.execute("UPDATE chat_memories SET status='invalidated',invalidation_reason=? WHERE id=?",('用户确认由新记忆替换：'+value['id'],old['id']))
    return None


def target(value):
    if value is not None and (not isinstance(value,str) or not re.fullmatch(r'(SH|SZ|BJ|OTC)\|(stock|etf|fund)\|\d{6}',value)):
        raise ValueError('记忆适用证券身份无效')
    return value


def topic(value):
    if not isinstance(value,str) or len(value.strip())>60:raise ValueError('记忆主题最多60字')
    return value.strip()


def migrate_settings(connection):
    entries=connection.execute("SELECT id,body FROM settings WHERE id LIKE 'chat-memory:%'").fetchall()
    for identity,body in entries:
        value=json.loads(body)
        if identity!='chat-memory:'+value['id'] or value.get('scope') not in ('global','session'):
            raise ValueError('记忆记录格式无效，未替换原库')
        if connection.execute('SELECT 1 FROM chat_memories WHERE id=?',(value['id'],)).fetchone():
            raise ValueError('记忆标识冲突，未替换原库')
        save(connection,value)
        connection.execute('DELETE FROM settings WHERE id=?',(identity,))
