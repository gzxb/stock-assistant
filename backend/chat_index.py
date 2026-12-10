"""Versioned, transaction-maintained history indexes and bounded retrieval."""
import re


def grams(text):
    return list(dict.fromkeys(text.lower()[i:i+2] for i in range(min(len(text)-1,3999))
                            if re.fullmatch(r'[\w\u4e00-\u9fff]{2}',text.lower()[i:i+2])))


DDL="""
CREATE TABLE chat_message_lookup (
    message_id TEXT PRIMARY KEY NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
    session_id TEXT NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    sequence INTEGER NOT NULL,
    role TEXT NOT NULL
);
CREATE INDEX chat_lookup_sequence ON chat_message_lookup(session_id,sequence);
CREATE INDEX chat_lookup_role ON chat_message_lookup(session_id,role,sequence);
CREATE TABLE chat_search_terms (
    session_id TEXT NOT NULL,
    term TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    message_id TEXT NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
    PRIMARY KEY(session_id,term,sequence)
);
CREATE INDEX chat_search_message ON chat_search_terms(message_id);
CREATE TABLE chat_revisions (id TEXT PRIMARY KEY NOT NULL, revision INTEGER NOT NULL DEFAULT 0);
INSERT INTO chat_revisions VALUES ('',0);
CREATE TABLE chat_memory_targets (
    memory_id TEXT PRIMARY KEY NOT NULL REFERENCES chat_memories(id) ON DELETE CASCADE,
    security_key TEXT,
    topic TEXT NOT NULL DEFAULT ''
);
CREATE INDEX chat_memory_target ON chat_memory_targets(security_key,memory_id);
CREATE INDEX chat_task_pending ON chat_task_links(session_id,notified,created_at);
CREATE TRIGGER chat_index_message_insert AFTER INSERT ON chat_messages BEGIN
    INSERT INTO chat_message_lookup VALUES(new.id,new.session_id,new.rowid,new.role);
    INSERT OR IGNORE INTO chat_search_terms
        SELECT new.session_id,lower(substr(new.body,n,2)),new.rowid,new.id FROM
        (WITH RECURSIVE positions(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM positions WHERE n<min(length(new.body)-1,3999)) SELECT n FROM positions)
        WHERE new.role='user' AND length(substr(new.body,n,2))=2;
END;
CREATE TRIGGER chat_index_message_update AFTER UPDATE OF body,role ON chat_messages BEGIN
    UPDATE chat_message_lookup SET role=new.role WHERE message_id=new.id;
    DELETE FROM chat_search_terms WHERE message_id=new.id;
    INSERT OR IGNORE INTO chat_search_terms
        SELECT new.session_id,lower(substr(new.body,n,2)),new.rowid,new.id FROM
        (WITH RECURSIVE positions(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM positions WHERE n<min(length(new.body)-1,3999)) SELECT n FROM positions)
        WHERE new.role='user' AND length(substr(new.body,n,2))=2;
END;
"""
for table in ('chat_messages','chat_runs','chat_tool_calls','chat_confirmations','chat_task_links'):
    for event in ('INSERT','UPDATE','DELETE'):
        row='old' if event=='DELETE' else 'new'
        DDL+=f"CREATE TRIGGER revision_{table}_{event.lower()} AFTER {event} ON {table} BEGIN INSERT INTO chat_revisions VALUES ({row}.session_id,1) ON CONFLICT(id) DO UPDATE SET revision=revision+1; END;\n"
for table in ('chat_memories','chat_memory_targets','chat_sessions'):
    for event in ('INSERT','UPDATE','DELETE'):
        # One global scalar also invalidates cross-session shared-memory views.
        DDL+=f"CREATE TRIGGER revision_{table}_{event.lower()} AFTER {event} ON {table} BEGIN UPDATE chat_revisions SET revision=revision+1 WHERE id=''; END;\n"


def backfill(c):
    c.execute('INSERT INTO chat_message_lookup SELECT id,session_id,rowid,role FROM chat_messages')
    cursor=c.execute("SELECT id,session_id,rowid,body FROM chat_messages WHERE role='user'")
    for mid,sid,sequence,body in cursor:
        # Match the SQL trigger's character-pair index exactly, including punctuation.
        terms=set(body.lower()[i:i+2] for i in range(min(len(body)-1,3999)))
        c.executemany('INSERT INTO chat_search_terms VALUES (?,?,?,?)',[(sid,t,sequence,mid) for t in terms])


def discussions(c,sid,run):
    def rows(sql,args=()):
        cur=c.execute(sql,args);names=[d[0] for d in cur.description]
        return [dict(zip(names,r)) for r in cur.fetchall()]
    current=rows('SELECT m.*,l.sequence FROM chat_messages m JOIN chat_message_lookup l ON l.message_id=m.id WHERE m.id=? AND m.session_id=?',(run['user_message_id'],sid))[0]
    anchor=current['sequence'];boundary=anchor
    if run.get('parent_message_id'):
        parent=rows('SELECT sequence,role FROM chat_message_lookup WHERE message_id=? AND session_id=?',(run['parent_message_id'],sid))[0]
        boundary=parent['sequence']-(1 if parent['role']=='user' else 0)
    recent=rows('SELECT m.*,l.sequence FROM chat_message_lookup l JOIN chat_messages m ON m.id=l.message_id WHERE l.session_id=? AND l.sequence<=? ORDER BY l.sequence DESC LIMIT 8',(sid,boundary))
    recent.reverse()
    if boundary<anchor:recent=(recent+[current])[-8:]
    cutoff=min(recent[0]['sequence'] if recent else anchor,boundary+1)
    query=grams(current['body'])
    # Even very frequent terms return only their latest 24 postings. Candidate
    # count stays bounded independently of total conversation length.
    query=list(dict.fromkeys(query[:8]+query[-8:]))
    candidates={}
    for term in query:
        for mid,seq in c.execute('SELECT message_id,sequence FROM chat_search_terms WHERE session_id=? AND term=? AND sequence<? ORDER BY sequence DESC LIMIT 24',(sid,term,cutoff)):
            if mid not in candidates:candidates[mid]=[0,seq]
            candidates[mid][0]+=1
    ids=[mid for mid,score in sorted(candidates.items(),key=lambda p:p[1],reverse=True) if score[0]>=2][:4]
    retrieved=[]
    for mid in ids:
        retrieved+=rows("SELECT id,role,substr(body,1,600) AS body,status FROM chat_messages WHERE id=? AND session_id=? AND role='user'",(mid,sid))
    topics=rows("SELECT l.message_id,substr(m.body,1,100) AS topic FROM chat_message_lookup l JOIN chat_messages m ON m.id=l.message_id WHERE l.session_id=? AND l.role='user' AND l.sequence<? ORDER BY l.sequence DESC LIMIT 12",(sid,cutoff))
    return dict(messages=recent,retrieved=retrieved,topics=list(reversed(topics)),
                retrieval=dict(method='indexed_character_pairs',query_terms=len(query),candidate_limit=384,
                               candidates=len(candidates),note='按最多16个字符对检索，每项最多24个近期命中；无匹配不代表历史不存在。'))
