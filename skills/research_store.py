from talaria.providers.base import ToolSpec
import json, re, sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = (Path('.').resolve() / 'workspace' / 'research.sqlite3').resolve()

def now(): return datetime.now(timezone.utc).isoformat(timespec='seconds')
def db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c=sqlite3.connect(str(DB_PATH), timeout=20); c.row_factory=sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL'); c.execute('PRAGMA foreign_keys=ON')
    c.executescript('''
    CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, session_key TEXT UNIQUE NOT NULL, goal TEXT NOT NULL, criteria_json TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS candidates(id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, name TEXT NOT NULL, manufacturer TEXT DEFAULT '', model TEXT DEFAULT '', variant TEXT DEFAULT '', part_number TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'new', UNIQUE(session_id,name));
    CREATE TABLE IF NOT EXISTS sources(id INTEGER PRIMARY KEY, url TEXT UNIQUE NOT NULL, source_type TEXT DEFAULT '', quality REAL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS observations(id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE, attribute TEXT NOT NULL, value TEXT NOT NULL, unit TEXT DEFAULT '', currency TEXT DEFAULT '', conditions TEXT DEFAULT '', confidence TEXT NOT NULL DEFAULT 'medium', source_id INTEGER REFERENCES sources(id), evidence_ref TEXT DEFAULT '', observed_at TEXT NOT NULL, note TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS conflicts(id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, candidate_id INTEGER REFERENCES candidates(id) ON DELETE SET NULL, attribute TEXT NOT NULL, description TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', resolution TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS claims(id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, text TEXT NOT NULL, confidence TEXT NOT NULL DEFAULT 'medium', status TEXT NOT NULL DEFAULT 'provisional', support_json TEXT NOT NULL DEFAULT '[]', counterarguments TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, candidate_id INTEGER REFERENCES candidates(id) ON DELETE SET NULL, score REAL, rationale TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'provisional', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_obs_ca ON observations(candidate_id,attribute);
    CREATE INDEX IF NOT EXISTS idx_conflict_status ON conflicts(session_id,status);
    '''); return c

def research_store(action:str, session_key:str, goal:str='', criteria:str='', candidate:str='', manufacturer:str='', model:str='', variant:str='', part_number:str='', status:str='', attribute:str='', value:str='', unit:str='', currency:str='', conditions:str='', confidence:str='medium', source_url:str='', source_type:str='', evidence_ref:str='', note:str='', description:str='', resolution:str='', claim_text:str='', support_ids:str='', counterarguments:str='', score:float=0.0, rationale:str='') -> str:
    valid={'create_session','add_candidate','add_observation','add_conflict','resolve_conflict','add_claim','add_decision','get','stats'}
    if action not in valid: return 'ERROR: action must be one of: '+', '.join(sorted(valid))
    if not session_key.strip(): return 'ERROR: session_key is required.'
    c=db(); t=now()
    try:
        with c:
            s=c.execute('SELECT * FROM sessions WHERE session_key=?',(session_key,)).fetchone()
            if action=='create_session':
                if s: return json.dumps(dict(s),ensure_ascii=False,indent=2)
                crit=[x.strip() for x in re.split(r'[;|\\n]+',criteria or '') if x.strip()]
                cur=c.execute('INSERT INTO sessions(session_key,goal,criteria_json,created_at,updated_at) VALUES(?,?,?,?,?)',(session_key,goal,json.dumps(crit,ensure_ascii=False),t,t))
                return json.dumps({'id':cur.lastrowid,'session_key':session_key,'status':'active'},ensure_ascii=False,indent=2)
            if not s: return 'ERROR: session does not exist; use create_session first.'
            sid=s['id']
            if action=='add_candidate':
                c.execute('INSERT INTO candidates(session_id,name,manufacturer,model,variant,part_number,status) VALUES(?,?,?,?,?,?,?) ON CONFLICT(session_id,name) DO UPDATE SET manufacturer=excluded.manufacturer,model=excluded.model,variant=excluded.variant,part_number=excluded.part_number',(sid,candidate,manufacturer,model,variant,part_number,status or 'new'))
                return json.dumps(dict(c.execute('SELECT * FROM candidates WHERE session_id=? AND name=?',(sid,candidate)).fetchone()),ensure_ascii=False,indent=2)
            if action=='add_observation':
                if not candidate or not attribute or not value: return 'ERROR: candidate, attribute and value are required.'
                ca=c.execute('SELECT id FROM candidates WHERE session_id=? AND name=?',(sid,candidate)).fetchone()
                if not ca: return 'ERROR: candidate not found; add_candidate first.'
                source_id=None
                if source_url:
                    c.execute('INSERT INTO sources(url,source_type,first_seen,last_seen) VALUES(?,?,?,?) ON CONFLICT(url) DO UPDATE SET source_type=excluded.source_type,last_seen=excluded.last_seen',(source_url,source_type,t,t))
                    source_id=c.execute('SELECT id FROM sources WHERE url=?',(source_url,)).fetchone()['id']
                cur=c.execute('INSERT INTO observations(session_id,candidate_id,attribute,value,unit,currency,conditions,confidence,source_id,evidence_ref,observed_at,note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(sid,ca['id'],attribute,value,unit,currency,conditions,confidence,source_id,evidence_ref,t,note))
                return json.dumps({'observation_id':cur.lastrowid,'candidate':candidate,'attribute':attribute,'value':value},ensure_ascii=False,indent=2)
            if action=='add_conflict':
                ca=c.execute('SELECT id FROM candidates WHERE session_id=? AND name=?',(sid,candidate)).fetchone() if candidate else None
                cur=c.execute('INSERT INTO conflicts(session_id,candidate_id,attribute,description,created_at) VALUES(?,?,?,?,?)',(sid,ca['id'] if ca else None,attribute,description,t))
                return json.dumps({'conflict_id':cur.lastrowid,'status':'open'},ensure_ascii=False,indent=2)
            if action=='resolve_conflict':
                try: cid=int(description)
                except ValueError: return 'ERROR: description must be a numeric conflict id.'
                c.execute('UPDATE conflicts SET status=?,resolution=? WHERE id=? AND session_id=?',(status or 'resolved',resolution,cid,sid))
                return json.dumps({'conflict_id':cid,'status':status or 'resolved','resolution':resolution},ensure_ascii=False,indent=2)
            if action=='add_claim':
                ids=[int(x.strip()) for x in support_ids.split(',') if x.strip().isdigit()]
                cur=c.execute('INSERT INTO claims(session_id,text,confidence,status,support_json,counterarguments,created_at) VALUES(?,?,?,?,?,?,?)',(sid,claim_text,confidence,status or 'provisional',json.dumps(ids),counterarguments,t))
                return json.dumps({'claim_id':cur.lastrowid,'status':status or 'provisional'},ensure_ascii=False,indent=2)
            if action=='add_decision':
                ca=c.execute('SELECT id FROM candidates WHERE session_id=? AND name=?',(sid,candidate)).fetchone() if candidate else None
                cur=c.execute('INSERT INTO decisions(session_id,candidate_id,score,rationale,status,created_at) VALUES(?,?,?,?,?,?)',(sid,ca['id'] if ca else None,score,rationale,status or 'provisional',t))
                return json.dumps({'decision_id':cur.lastrowid,'status':status or 'provisional'},ensure_ascii=False,indent=2)
            if action=='get':
                out={'session':dict(s),'candidates':[dict(x) for x in c.execute('SELECT * FROM candidates WHERE session_id=?',(sid,))],'observations':[dict(x) for x in c.execute('SELECT o.*,ca.name candidate,so.url source_url,so.source_type FROM observations o JOIN candidates ca ON ca.id=o.candidate_id LEFT JOIN sources so ON so.id=o.source_id WHERE o.session_id=? ORDER BY o.id',(sid,))],'conflicts':[dict(x) for x in c.execute('SELECT * FROM conflicts WHERE session_id=?',(sid,))],'claims':[dict(x) for x in c.execute('SELECT * FROM claims WHERE session_id=?',(sid,))],'decisions':[dict(x) for x in c.execute('SELECT * FROM decisions WHERE session_id=?',(sid,))]}
                return json.dumps(out,ensure_ascii=False,indent=2)
            if action=='stats':
                q=lambda sql:c.execute(sql,(sid,)).fetchone()['n']
                return json.dumps({'session_key':session_key,'candidates':q('SELECT COUNT(*) n FROM candidates WHERE session_id=?'),'observations':q('SELECT COUNT(*) n FROM observations WHERE session_id=?'),'open_conflicts':q("SELECT COUNT(*) n FROM conflicts WHERE session_id=? AND status='open'"),'claims':q('SELECT COUNT(*) n FROM claims WHERE session_id=?'),'decisions':q('SELECT COUNT(*) n FROM decisions WHERE session_id=?')},ensure_ascii=False,indent=2)
    finally: c.close()

TOOLS=[ToolSpec(name='research_store',description='Unified SQLite research store for sessions, candidates, observations, sources, evidence references, conflicts, claims and decisions.',input_schema={'type':'object','properties':{'action':{'type':'string','enum':['create_session','add_candidate','add_observation','add_conflict','resolve_conflict','add_claim','add_decision','get','stats']},'session_key':{'type':'string'},'goal':{'type':'string'},'criteria':{'type':'string'},'candidate':{'type':'string'},'manufacturer':{'type':'string'},'model':{'type':'string'},'variant':{'type':'string'},'part_number':{'type':'string'},'status':{'type':'string'},'attribute':{'type':'string'},'value':{'type':'string'},'unit':{'type':'string'},'currency':{'type':'string'},'conditions':{'type':'string'},'confidence':{'type':'string'},'source_url':{'type':'string'},'source_type':{'type':'string'},'evidence_ref':{'type':'string'},'note':{'type':'string'},'description':{'type':'string'},'resolution':{'type':'string'},'claim_text':{'type':'string'},'support_ids':{'type':'string'},'counterarguments':{'type':'string'},'score':{'type':'number'},'rationale':{'type':'string'}},'required':['action','session_key']},handler=research_store)]
