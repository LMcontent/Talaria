"""Workspace controls for Talaria's single-user web app."""
import hashlib
import json
import mimetypes
import os
import queue
import re
import secrets
import shutil
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path

from flask import abort, jsonify, request, send_file
from talaria import chats, notes
from talaria.memory import save_history
from talaria.tools import cron
from talaria.tools.confirmation import web_prompt, disabled_tools
from talaria.tools.state_lock import STATE_LOCK
from talaria.tools.workspace import resolve_path, WorkspaceError

ALLOWED = {'.txt','.md','.csv','.pdf','.docx','.xlsx','.json','.png','.jpg','.jpeg','.webp','.gif'}
INLINE = {'.pdf','.png','.jpg','.jpeg','.webp','.gif'}
LIMIT = 20 * 1024 * 1024


def files(root):
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith('.') and d not in ('chats','learning','state','.sandbox')
                   and not (Path(base)/d).is_symlink() and not getattr(Path(base)/d,'is_junction',lambda:False)()]
        for name in names:
            p = Path(base)/name
            if name.startswith('.') or p.suffix.lower() not in ALLOWED or p.is_symlink():
                continue
            try:
                if not p.resolve().is_relative_to(root) or not p.is_file():
                    continue
                st = p.stat()
                yield dict(path=p.relative_to(root).as_posix(), size=st.st_size, changed=st.st_mtime)
            except OSError:
                continue


class Studio:
    def __init__(self, app, cfg, state, agent, switch, lock, models, usage, reset_agents):
        self.cfg = cfg
        self.pending = {}
        self.gate = threading.Lock()
        root = Path(cfg.workspace_dir).resolve()
        prefs = root / '.studio.json'
        self.connections = {}
        self.originals = dict(models)
        self.original_urls = {k:getattr(cfg,k+'_base_url','') for k in ('unsloth','openai_compat')}
        self.original_keys = {k:getattr(cfg,k+'_api_key',None) for k in ('unsloth','openai_compat','claude')}
        self.disabled = set()
        self.versions = {}
        sources = {}
        for tool in agent.tools:
            import inspect
            signature = json.dumps([tool.description,tool.input_schema],sort_keys=True).encode()
            try:
                source = inspect.getsourcefile(tool.handler)
                if source and Path(source).is_file():
                    if source not in sources:
                        sources[source] = hashlib.sha256(Path(source).read_bytes()).digest()
                    signature += sources[source]
            except (OSError,TypeError):
                pass
            self.versions[tool.name] = hashlib.sha256(signature).hexdigest()[:8]
        options = {'max_turns':(1,100), 'max_history_turns':(1,500), 'unsloth_tool_limit':(0,200),
                   'unsloth_context_tokens':(0,2000000), 'unsloth_timeout_seconds':(5,3600),
                   'recall_tool_errors':None, 'experience_log':None}

        def apply(values):
            for field, bounds in options.items():
                value = values.get(field)
                if bounds is None and type(value) is bool or bounds and type(value) in (int,float) and bounds[0] <= value <= bounds[1]:
                    setattr(cfg, field, float(value) if field.endswith('seconds') else int(value) if bounds else value)
            for key in ('claude','openai_compat','unsloth'):
                name = values.get(key+'_model')
                if key in models and isinstance(name,str) and 0 < len(name.strip()) <= 512:
                    models[key] = name.strip()
                    setattr(cfg,key+'_model',name.strip())
            self.disabled = set(values.get('disabled',[])).intersection(self.versions)
            reset_agents()

        def settings():
            return dict({k:getattr(cfg,k) for k in options}, disabled=sorted(self.disabled),
                        **{k+'_model':v for k,v in models.items() if k not in self.connections})

        if prefs.exists():
            try:
                apply(json.loads(prefs.read_text(encoding='utf8')))
            except (ValueError,TypeError,AttributeError):
                print('Invalid web settings; using defaults')

        @app.before_request
        def check_origin():
            if request.method == 'POST':
                origin = request.headers.get('Origin')
                if (origin and origin != request.host_url.rstrip('/')) or request.headers.get('Sec-Fetch-Site') == 'cross-site':
                    abort(403)

        @app.get('/api/studio')
        def overview():
            disk = shutil.disk_usage(root)
            return jsonify(settings=settings(), versions=self.versions, models=models, default=cfg.provider,
                           free=disk.free, total=disk.total, chats=len(chats.list_chats(cfg.workspace_dir)),
                           usage=usage.as_dict(), jobs=cron.load_jobs(cfg.workspace_dir),
                           endpoints={k:getattr(cfg,k+'_base_url','').split('?')[0].split('@')[-1] for k in ('unsloth','openai_compat')},
                           temporary=list(self.connections))

        @app.post('/api/connection')
        def connect():
            from urllib.parse import urlsplit
            body=request.get_json()
            key=body.get('provider')
            if key not in ('claude','openai_compat','unsloth'):
                abort(400)
            if state['cancel_event'] or not lock.acquire(False):
                abort(409)
            try:
                if body.get('reset') is True:
                    if key in self.originals:
                        models[key]=self.originals[key]
                        setattr(cfg,key+'_model',models[key])
                    else:
                        models.pop(key,None)
                    if key in self.original_urls:
                        setattr(cfg,key+'_base_url',self.original_urls[key])
                    setattr(cfg,key+'_api_key',self.original_keys[key])
                    self.connections.pop(key,None)
                else:
                    token=body.get('key')
                    model=body.get('model')
                    if not isinstance(token,str) or not token.strip() or not isinstance(model,str) or not model.strip():
                        return jsonify(error='Введите новый ключ и модель'),400
                    if key!='claude':
                        url=str(body.get('url','')).strip().rstrip('/')
                        parts=urlsplit(url)
                        if (parts.scheme not in ('https','http') or not parts.hostname or parts.username is not None or parts.query or parts.fragment):
                            return jsonify(error='Проверьте адрес API'),400
                        setattr(cfg,key+'_base_url',url)
                    if key not in self.connections and key in models:
                        self.originals[key]=models[key]
                    setattr(cfg,key+'_api_key',token.strip())
                    setattr(cfg,key+'_model',model.strip())
                    models[key]=model.strip()
                    self.connections[key]=True
                reset_agents()
                return jsonify(ok=True)
            finally:
                lock.release()

        @app.post('/api/studio/settings')
        def change():
            body = request.get_json()
            if not isinstance(body,dict) or set(body)-set(settings())-{k+'_model' for k in self.connections}:
                abort(400)
            if 'disabled' in body and (not isinstance(body['disabled'],list) or not all(isinstance(n,str) and n in self.versions for n in body['disabled'])):
                abort(400)
            for k,v in body.items():
                if k in options:
                    bounds = options[k]
                    if bounds is None and type(v) is not bool or bounds and (type(v) is not int or not bounds[0] <= v <= bounds[1]):
                        return jsonify(error='Проверьте параметр '+k),400
                elif k.endswith('_model') and (not isinstance(v,str) or not 0 < len(v.strip()) <= 512):
                    abort(400)
            if state['cancel_event'] or not lock.acquire(False):
                abort(409)
            try:
                values = {**settings(), **body}
                tmp = root / ('.studio-'+secrets.token_hex(10))
                with tmp.open('x',encoding='utf8') as out:
                    persistent = {k:v for k,v in values.items() if k not in {p+'_model' for p in self.connections}}
                    for name in self.connections:
                        if name in self.originals:
                            persistent[name+'_model']=self.originals[name]
                    json.dump(persistent,out)
                tmp.replace(prefs)
                apply(values)
                return jsonify(settings())
            finally:
                lock.release()

        @app.get('/api/files')
        def listing():
            return jsonify(files=sorted(files(root),key=lambda x:-x['changed'])[:500])

        @app.get('/api/files/open')
        def open_file():
            name = request.args.get('path','')
            if not any(r['path']==name for r in files(root)):
                abort(404)
            try:
                p = Path(resolve_path(str(root),name))
            except WorkspaceError:
                abort(403)
            inline = p.suffix.lower() in INLINE and 'download' not in request.args
            res = send_file(p,as_attachment=not inline, mimetype=mimetypes.guess_type(p.name)[0] if inline else 'application/octet-stream')
            res.headers['X-Content-Type-Options']='nosniff'
            res.headers['Content-Security-Policy']="default-src 'none'; frame-ancestors 'self'"
            return res

        @app.post('/api/files')
        def upload():
            if request.headers.get('X-Talaria') != 'studio':
                abort(403)
            if not request.content_length or request.content_length > LIMIT+65536:
                abort(413)
            f=request.files.get('file')
            if not f or not f.filename:
                abort(400)
            original=Path(f.filename)
            ext=original.suffix.lower()
            if ext not in ALLOWED:
                return jsonify(error='Этот формат не поддерживается'),400
            stem=re.sub(r'[^\w-]+','_',original.stem)[:80]
            name=f'uploads/{stem}_{secrets.token_hex(5)}{ext}'
            try:
                path=Path(resolve_path(str(root),name))
            except WorkspaceError:
                abort(403)
            path.parent.mkdir(parents=True,exist_ok=True)
            data=f.stream.read(LIMIT+1)
            if len(data)>LIMIT:
                abort(413)
            with path.open('xb') as out:
                out.write(data)
            return jsonify(path=name)

        @app.route('/api/knowledge',methods=['GET','POST'])
        def knowledge():
            with STATE_LOCK:
                rows = notes.load_notes(cfg.notes_file)
                if request.method=='POST':
                    data=request.get_json()
                    i=data.get('index')
                    text=str(data.get('text','')).strip()
                    if i is not None:
                        if type(i) is not int or not 0 <= i < len(rows) or rows[i] != data.get('previous'):
                            abort(409)
                        if data.get('delete') is True:
                            rows.pop(i)
                        elif 0<len(text)<=4000:
                            rows[i]['text']=text
                        else:
                            abort(400)
                    elif 0<len(text)<=4000:
                        from datetime import datetime,timezone
                        rows.append(dict(text=text,created_at=datetime.now(timezone.utc).isoformat()))
                    else:
                        abort(400)
                    notes.save_notes(cfg.notes_file,rows)
                return jsonify(notes=rows)

        @app.post('/api/branch')
        def branch():
            data=request.get_json()
            if state['cancel_event'] or not lock.acquire(False):
                abort(409)
            try:
                history=state['history']
                n=data.get('turn')
                starts=[i for i,m in enumerate(history) if m['role']=='user']
                if type(n) is not int or not 0<=n<len(starts) or state['chat_id']!=data.get('chat'):
                    abort(409)
                start=starts[n]
                text=history[start]['content']
                if text!=data.get('text'):
                    abort(409)
                end=start if data.get('edit') else (starts[n+1] if n+1<len(starts) else len(history))
                new=chats.create_chat(cfg.workspace_dir,title='Ветка · '+text[:45],role=state['role'])
                save_history(chats.history_path(cfg.workspace_dir,new['id']),history[:end])
                switch(new['id'])
                return jsonify(id=new['id'])
            finally:
                lock.release()

        @app.post('/api/automation')
        def automation():
            data=request.get_json()
            action=data.get('action')
            jid=data.get('id')
            if action=='remove':
                result=cron.cron_remove(cfg.workspace_dir,jid)
            elif action=='toggle':
                result=cron.cron_toggle(cfg.workspace_dir,jid,data.get('enabled') is True)
            elif action in ('add','edit'):
                expr=str(data.get('schedule','')).strip()
                prompt=str(data.get('prompt','')).strip()
                name=str(data.get('name','')).strip()
                if not prompt or len(prompt)>5000 or cron.validate_cron_expression(expr):
                    return jsonify(error='Проверьте расписание и текст задачи'),400
                if action=='add':
                    result=cron.cron_add(cfg.workspace_dir,expr,prompt,name)
                else:
                    with STATE_LOCK:
                        jobs=cron.load_jobs(cfg.workspace_dir)
                        job=next((j for j in jobs if j['id']==jid),None)
                        if not job:
                            abort(404)
                        job.update(name=name,schedule=expr,prompt=prompt)
                        cron.save_jobs(cfg.workspace_dir,jobs)
                        result='Updated'
            else:
                abort(400)
            return jsonify(result=result),400 if result.startswith('Error:') else 200

        @app.route('/api/research',methods=['GET','POST'])
        def research():
            from talaria.research_db import db
            with closing(db(root)) as conn, conn:
                if request.method=='POST':
                    data=request.get_json()
                    goal=str(data.get('goal','')).strip()
                    criteria=[c.strip() for c in str(data.get('criteria','')).split(';') if c.strip()]
                    items=list(dict.fromkeys(c.strip() for c in str(data.get('items','')).split(';') if c.strip()))
                    if not goal or not criteria or not items or len(items)>100:
                        abort(400)
                    cur=conn.execute("INSERT INTO sessions(session_key,goal,criteria_json,created_at,updated_at) VALUES(?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)",('studio_'+secrets.token_hex(5),goal,json.dumps(criteria)))
                    conn.executemany('INSERT INTO candidates(session_id,name) VALUES(?,?)',[(cur.lastrowid,item) for item in items])
                sessions=[]
                for s in conn.execute('SELECT * FROM sessions ORDER BY id DESC LIMIT 100'):
                    items=[dict(r) for r in conn.execute('SELECT name,status FROM candidates WHERE session_id=?',(s['id'],))]
                    facts=[dict(r) for r in conn.execute('SELECT c.name,o.attribute,o.value,o.unit,u.url FROM observations o JOIN candidates c ON c.id=o.candidate_id LEFT JOIN sources u ON o.source_id=u.id WHERE o.session_id=? ORDER BY o.id DESC LIMIT 100',(s['id'],))]
                    sessions.append(dict(key=s['session_key'],goal=s['goal'],criteria=json.loads(s['criteria_json']),items=items,facts=facts))
                return jsonify(sessions=sessions)

        @app.get('/api/dataset/<name>')
        def download_dataset(name):
            if name not in ('approved-sft.jsonl','approved-dpo.jsonl','reviewed.jsonl','pairs.jsonl'):
                abort(404)
            path=root/'learning'/name
            if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root):
                abort(404)
            return send_file(path,as_attachment=True)

        @app.post('/api/dataset')
        def training_pair():
            data=request.get_json()
            row={k:str(data.get(k,'')).strip() for k in ('prompt','chosen','rejected')}
            if not all(0<len(x)<=12000 for x in row.values()) or row['chosen']==row['rejected']:
                abort(400)
            path=root/'learning'/'pairs.jsonl'
            if not path.resolve().is_relative_to(root) or path.is_symlink():
                abort(403)
            with STATE_LOCK:
                path.parent.mkdir(exist_ok=True)
                with path.open('a',encoding='utf8') as stream:
                    stream.write(json.dumps(row,ensure_ascii=False)+'\n')
            return jsonify(ok=True)

        @app.post('/api/decision')
        def decision():
            data=request.get_json()
            with self.gate:
                pending=self.pending.pop(str(data.get('id')),None)
            if not pending:
                abort(409)
            pending.put(str(data.get('answer','n')))
            return jsonify(ok=True)

    @contextmanager
    def interactive(self, events, cancel, browser):
        def confirm(kind,detail,prompt,risky):
            token=secrets.token_urlsafe(24)
            answer=queue.Queue()
            with self.gate:
                self.pending[token]=answer
            try:
                events.put(('approval',dict(id=token,kind=kind,detail=detail,prompt=prompt,risky=risky)))
                deadline=time.monotonic()+120
                while not cancel.is_set() and time.monotonic()<deadline:
                    try:
                        value=answer.get(timeout=.2)
                        return 'n' if cancel.is_set() else value
                    except queue.Empty:
                        pass
                return 'n'
            finally:
                with self.gate:
                    self.pending.pop(token,None)
        a=web_prompt.set(confirm if browser else None)
        b=disabled_tools.set(frozenset(self.disabled))
        try:
            yield
        finally:
            disabled_tools.reset(b)
            web_prompt.reset(a)
