from talaria.providers.base import ToolSpec
import csv,json,re,sqlite3
from datetime import datetime,timezone
from pathlib import Path
DB=(Path('.').resolve()/'workspace'/'research.sqlite3').resolve()
UNKNOWN={'не указано','нет данных','не найдено','unknown','n/a','na','-','—',''}
def ts():return datetime.now(timezone.utc).isoformat(timespec='seconds')
def safe(s):return re.sub(r'[^A-Za-z0-9А-Яа-я._-]+','_',str(s).strip())[:100] or 'report'
def conn():
 DB.parent.mkdir(parents=True,exist_ok=True);c=sqlite3.connect(str(DB),timeout=20);c.row_factory=sqlite3.Row;c.execute('PRAGMA foreign_keys=ON');return c
def sess(c,k):return c.execute('SELECT * FROM sessions WHERE session_key=?',(k,)).fetchone()
def is_known(v):return str(v or '').strip().lower() not in UNKNOWN
def prog(c,sid):
 s=c.execute('SELECT * FROM sessions WHERE id=?',(sid,)).fetchone();req=json.loads(s['criteria_json'] or '[]');rows=[];total=filled=conf=0
 for ca in c.execute('SELECT * FROM candidates WHERE session_id=? ORDER BY id',(sid,)).fetchall():
  values={}
  for x in c.execute('SELECT attribute,value FROM observations WHERE candidate_id=? ORDER BY id',(ca['id'],)).fetchall():
   if is_known(x['value']):values.setdefault(x['attribute'],[]).append(x['value'])
  got=set(values);done=len(got&set(req));total+=len(req);filled+=done;cf=c.execute("SELECT COUNT(*) n FROM conflicts WHERE candidate_id=? AND status='open'",(ca['id'],)).fetchone()['n'];conf+=cf
  rows.append({'candidate':ca['name'],'status':ca['status'],'completion':round(done/len(req),3) if req else 1,'missing':[x for x in req if x not in got],'open_conflicts':cf,'unknown_observations':c.execute("SELECT COUNT(*) n FROM observations WHERE candidate_id=? AND lower(trim(value)) IN ('не указано','нет данных','не найдено','unknown','n/a','na','-','—','')",(ca['id'],)).fetchone()['n']})
 pct=round(filled/total,3) if total else 0
 return {'overall_completion':pct,'open_conflicts':conf,'candidates':rows,'decision_allowed':pct>=.8 and conf==0 and all(x['status'] in ('confirmed','done') and not x['missing'] for x in rows)}
def nxt(c,sid):
 s=sess(c.execute('SELECT * FROM sessions WHERE id=?',(sid,)).connection if False else c,'') if False else c.execute('SELECT * FROM sessions WHERE id=?',(sid,)).fetchone();req=json.loads(s['criteria_json'] or '[]');h={'price':'marketplace/seller','availability':'current seller','url':'product card','warranty':'manufacturer/dealer','kit':'seller card/manual','battery':'manufacturer/manual/PDF','splice_time':'manufacturer/manual/PDF','alignment':'manufacturer/manual/PDF'}
 for ca in c.execute('SELECT * FROM candidates WHERE session_id=? ORDER BY id',(sid,)).fetchall():
  if ca['status'] in ('dropped','blocked'):continue
  got={x['attribute'] for x in c.execute('SELECT attribute,value FROM observations WHERE candidate_id=?',(ca['id'],)).fetchall() if is_known(x['value'])}
  for a in req:
   if a not in got:return {'candidate':ca['name'],'attribute':a,'source_hint':h.get(a,'manufacturer/dealer'),'instruction':f'Find {a} for {ca["name"]}; do not guess missing data.'}
 return {'instruction':'No factual gaps remain; review conflicts and create decision.'}
def research_workbench(action,session_key,goal='',criteria='',candidates_text='',candidate='',attribute='',value='',unit='',currency='',conditions='',confidence='medium',source_url='',source_type='',evidence_ref='',note='',error_type='',error_message='',claim_text='',support_ids='',counterarguments='',score=0.0,rationale='',conflict_description='',conflict_id=0,resolution='',output_name=''):
 valid={'start','next','record','fail','status','conflict','resolve','claim','decision','gate','report'}
 if action not in valid:return 'ERROR: invalid action'
 c=conn();t=ts()
 try:
  with c:
   s=sess(c,session_key)
   if action=='start':
    if s:return json.dumps({'session_key':session_key,'status':'exists'},ensure_ascii=False)
    req=[x.strip() for x in re.split(r'[;|\n]+',criteria) if x.strip()];c.execute('INSERT INTO sessions(session_key,goal,criteria_json,status,created_at,updated_at) VALUES(?,?,?,?,?,?)',(session_key,goal,json.dumps(req,ensure_ascii=False),'active',t,t));s=sess(c,session_key)
    for n in [x.strip() for x in re.split(r'[;|\n]+',candidates_text) if x.strip()]:c.execute('INSERT INTO candidates(session_id,name,status) VALUES(?,?,?)',(s['id'],n,'new'))
    return json.dumps({'session_key':session_key,'status':'active','criteria':req},ensure_ascii=False,indent=2)
   if not s:return 'ERROR: session does not exist; use start first.'
   sid=s['id']
   if action=='next':return json.dumps({'next_step':nxt(c,sid),'progress':prog(c,sid)},ensure_ascii=False,indent=2)
   if action=='record':
    ca=c.execute('SELECT * FROM candidates WHERE session_id=? AND name=?',(sid,candidate)).fetchone()
    if not ca or not attribute or not value:return 'ERROR: candidate, attribute and value are required.'
    src=None
    if source_url:
     c.execute('INSERT INTO sources(url,source_type,first_seen,last_seen) VALUES(?,?,?,?) ON CONFLICT(url) DO UPDATE SET source_type=excluded.source_type,last_seen=excluded.last_seen',(source_url,source_type,t,t));src=c.execute('SELECT id FROM sources WHERE url=?',(source_url,)).fetchone()['id']
    c.execute('INSERT INTO observations(session_id,candidate_id,attribute,value,unit,currency,conditions,confidence,source_id,evidence_ref,observed_at,note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(sid,ca['id'],attribute,value,unit,currency,conditions,confidence,src,evidence_ref,t,note))
    req=json.loads(s['criteria_json'] or '[]');got={x['attribute'] for x in c.execute('SELECT attribute,value FROM observations WHERE candidate_id=?',(ca['id'],)).fetchall() if is_known(x['value'])};c.execute('UPDATE candidates SET status=? WHERE id=?',('confirmed' if set(req)<=got else 'partial',ca['id']))
   elif action=='fail':
    ca=c.execute('SELECT id FROM candidates WHERE session_id=? AND name=?',(sid,candidate)).fetchone()
    if not ca:return 'ERROR: unknown candidate.'
    c.execute('INSERT INTO conflicts(session_id,candidate_id,attribute,description,status,created_at) VALUES(?,?,?,?,?,?)',(sid,ca['id'],attribute or 'access',json.dumps({'type':error_type,'message':error_message,'url':source_url},ensure_ascii=False),'open',t))
   elif action=='conflict':
    ca=c.execute('SELECT id FROM candidates WHERE session_id=? AND name=?',(sid,candidate)).fetchone() if candidate else None;cur=c.execute('INSERT INTO conflicts(session_id,candidate_id,attribute,description,created_at) VALUES(?,?,?,?,?)',(sid,ca['id'] if ca else None,attribute,conflict_description,t));return json.dumps({'conflict_id':cur.lastrowid,'status':'open'},ensure_ascii=False)
   elif action=='resolve':c.execute('UPDATE conflicts SET status="resolved",resolution=? WHERE id=? AND session_id=?',(resolution,conflict_id,sid))
   elif action=='claim':c.execute('INSERT INTO claims(session_id,text,confidence,status,support_json,counterarguments,created_at) VALUES(?,?,?,?,?,?,?)',(sid,claim_text,confidence,'provisional',json.dumps([int(x) for x in support_ids.split(',') if x.strip().isdigit()]),counterarguments,t))
   elif action=='decision':
    ca=c.execute('SELECT id FROM candidates WHERE session_id=? AND name=?',(sid,candidate)).fetchone() if candidate else None;c.execute('INSERT INTO decisions(session_id,candidate_id,score,rationale,status,created_at) VALUES(?,?,?,?,?,?)',(sid,ca['id'] if ca else None,score,rationale,'provisional',t))
   elif action=='gate':
    p=prog(c,sid);p['reason']='passed' if p['decision_allowed'] else 'blocked: unknown values do not count as filled; unresolved conflicts or incomplete candidates remain';return json.dumps(p,ensure_ascii=False,indent=2)
   elif action=='status':return json.dumps({'session':dict(s),'progress':prog(c,sid),'next_step':nxt(c,sid)},ensure_ascii=False,indent=2)
   elif action=='report':
    folder=(Path('.').resolve()/'workspace'/'reports').resolve();folder.mkdir(parents=True,exist_ok=True);out=(folder/(safe(output_name or session_key+'_report')+'.csv')).resolve();out.relative_to(folder);rows=[dict(x) for x in c.execute('SELECT o.*,ca.name candidate,so.url source_url,so.source_type FROM observations o JOIN candidates ca ON ca.id=o.candidate_id LEFT JOIN sources so ON so.id=o.source_id WHERE o.session_id=? ORDER BY o.id',(sid,)).fetchall()];keys=sorted({k for r in rows for k in r}) or ['candidate','attribute','value']
    with out.open('w',newline='',encoding='utf-8-sig') as f:w=csv.DictWriter(f,fieldnames=keys,extrasaction='ignore');w.writeheader();w.writerows(rows)
    return json.dumps({'report':str(out),'rows':len(rows),'progress':prog(c,sid)},ensure_ascii=False,indent=2)
   c.execute('UPDATE sessions SET updated_at=? WHERE id=?',(t,sid));return json.dumps({'status':'ok','progress':prog(c,sid),'next_step':nxt(c,sid)},ensure_ascii=False,indent=2)
 finally:c.close()
TOOLS=[ToolSpec(name='research_workbench',description='Unified iterative research workbench over SQLite with strict gates: unknown values never count as completed facts.',input_schema={'type':'object','properties':{'action':{'type':'string','enum':['start','next','record','fail','status','conflict','resolve','claim','decision','gate','report']},'session_key':{'type':'string'},'goal':{'type':'string'},'criteria':{'type':'string'},'candidates_text':{'type':'string'},'candidate':{'type':'string'},'attribute':{'type':'string'},'value':{'type':'string'},'unit':{'type':'string'},'currency':{'type':'string'},'conditions':{'type':'string'},'confidence':{'type':'string'},'source_url':{'type':'string'},'source_type':{'type':'string'},'evidence_ref':{'type':'string'},'note':{'type':'string'},'error_type':{'type':'string'},'error_message':{'type':'string'},'claim_text':{'type':'string'},'support_ids':{'type':'string'},'counterarguments':{'type':'string'},'score':{'type':'number'},'rationale':{'type':'string'},'conflict_description':{'type':'string'},'conflict_id':{'type':'integer'},'resolution':{'type':'string'},'output_name':{'type':'string'}},'required':['action','session_key']},handler=research_workbench)]
