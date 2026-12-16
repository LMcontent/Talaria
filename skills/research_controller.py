from talaria.providers.base import ToolSpec

import json
import re
from datetime import datetime, timezone
from pathlib import Path


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _safe(s):
    return re.sub(r'[^A-Za-z0-9А-Яа-я._-]+', '_', str(s).strip())[:100] or 'controller'


def _root():
    p = (Path('.').resolve() / 'workspace' / 'research_controllers').resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _path(sid):
    p = (_root() / (_safe(sid) + '.json')).resolve()
    p.relative_to(_root().resolve())
    return p


def _load(sid):
    p = _path(sid)
    if not p.exists(): return None, p
    return json.loads(p.read_text(encoding='utf-8')), p


def _save(data, p):
    data['updated_at_utc'] = _now()
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def _next(data):
    candidates = data['candidates']
    for name, item in candidates.items():
        if item['status'] in ('confirmed', 'done', 'dropped', 'blocked'): continue
        if item['attempts'] >= data['limits']['max_attempts_per_candidate']:
            item['status'] = 'blocked'; item.setdefault('notes', []).append('Attempt budget exhausted.'); continue
        missing = item.get('missing', [])
        if missing:
            attr = missing[0]
            hints = {
                'price': 'marketplace or seller page', 'url': 'marketplace/product page',
                'availability': 'current seller page', 'warranty': 'manufacturer or official dealer',
                'kit': 'specific seller product card or manual', 'battery': 'manufacturer/manual/PDF',
                'splice_time': 'manufacturer/manual/PDF', 'alignment': 'manufacturer/manual/PDF'
            }
            tried = item.get('tried_sources', [])
            return {'candidate': name, 'attribute': attr, 'source_hint': hints.get(attr, 'manufacturer/dealer'), 'avoid_urls': tried, 'instruction': f'Find {attr} for {name}; use {hints.get(attr, "manufacturer/dealer")}; do not guess.'}
    return None


def _progress(data):
    rows=[]; total=confirmed=conflicts=0
    for name,item in data['candidates'].items():
        required=len(data['criteria']); missing=len(item.get('missing', [])); filled=max(0, required-missing)
        obs=item.get('observations', [])
        c=sum(1 for x in obs if str(x.get('confidence','')).lower() in ('high','confirmed'))
        cf=sum(1 for x in item.get('conflicts', []))
        total+=required; confirmed+=c; conflicts+=cf
        rows.append({'candidate':name,'status':item['status'],'completion':round(filled/required,2) if required else 1.0,'missing':item.get('missing',[]),'observations':len(obs),'high_confidence':c,'conflicts':cf})
    completion=sum(x['completion'] for x in rows)/len(rows) if rows else 0
    gate=(completion >= data['limits']['min_completion'] and conflicts == 0 and all(x['status'] not in ('blocked','partial','new','researching') for x in rows))
    return {'overall_completion':round(completion,3),'high_confidence_observations':confirmed,'conflicts':conflicts,'decision_allowed':gate,'candidates':rows}


def research_controller(action: str, session_id: str, goal: str = '', candidates: str = '', criteria: str = '', candidate: str = '', attribute: str = '', value: str = '', source_url: str = '', source_type: str = '', confidence: str = 'medium', note: str = '', error_type: str = '', error_message: str = '', max_iterations: int = 50, max_attempts_per_candidate: int = 3, min_completion: float = 0.8) -> str:
    """Checkpointed research controller: plans, records, recovers and gates final decisions."""
    valid={'start','step','record','fail','status','gate','finish'}
    if action not in valid: return 'ERROR: action must be one of: '+', '.join(sorted(valid))
    if not session_id.strip(): return 'ERROR: session_id is required.'
    data,p=_load(session_id)
    if action=='start':
        if data is not None:return 'ERROR: controller already exists; use status or step.'
        def split(s):return [x.strip() for x in re.split(r'[\n;|]',s or '') if x.strip()]
        attrs=split(criteria)
        data={'session_id':session_id,'goal':goal.strip(),'criteria':attrs,'created_at_utc':_now(),'updated_at_utc':_now(),'status':'active','iteration':0,'limits':{'max_iterations':max(1,min(int(max_iterations),500)),'max_attempts_per_candidate':max(1,min(int(max_attempts_per_candidate),10)),'min_completion':max(0.1,min(float(min_completion),1.0))},'candidates':{},'history':[],'next_step':None}
        for c in split(candidates):data['candidates'][c]={'status':'new','attempts':0,'missing':list(attrs),'observations':[],'tried_sources':[],'conflicts':[],'notes':[]}
        _save(data,p)
    else:
        if data is None:return 'ERROR: controller does not exist; use start first.'
    if action=='step':
        if data['status']!='active':return json.dumps({'status':data['status'],'next_step':data.get('next_step')},ensure_ascii=False,indent=2)
        if data['iteration']>=data['limits']['max_iterations']:
            data['status']='paused_budget';data['next_step']='Increase budget or review partial results.'
        else:
            data['iteration']+=1; data['next_step']=_next(data)
            data['history'].append({'iteration':data['iteration'],'action':'plan','at_utc':_now(),'next_step':data['next_step']})
        _save(data,p)
        return json.dumps({'iteration':data['iteration'],'progress':_progress(data),'next_step':data['next_step']},ensure_ascii=False,indent=2)
    if action=='record':
        if candidate not in data['candidates'] or not attribute or not value:return 'ERROR: candidate, attribute and value are required.'
        item=data['candidates'][candidate]; obs={'attribute':attribute,'value':value[:20000],'source_url':source_url,'source_type':source_type,'confidence':confidence,'note':note[:2000],'observed_at_utc':_now()}; item['observations'].append(obs); item['attempts']+=1; item['missing']=[x for x in item['missing'] if x.lower()!=attribute.lower()]
        if source_url and source_url not in item['tried_sources']:item['tried_sources'].append(source_url)
        if item['missing']:item['status']='partial'
        else:item['status']='confirmed'
        data['history'].append({'iteration':data['iteration'],'action':'record','candidate':candidate,'attribute':attribute,'at_utc':_now()})
    elif action=='fail':
        if candidate not in data['candidates']:return 'ERROR: unknown candidate.'
        item=data['candidates'][candidate];item['attempts']+=1;item.setdefault('notes',[]).append({'type':error_type or 'unknown','message':error_message[:2000],'source_url':source_url,'at_utc':_now()})
        if source_url and source_url not in item['tried_sources']:item['tried_sources'].append(source_url)
        if item['attempts']>=data['limits']['max_attempts_per_candidate']:item['status']='blocked'
        data['history'].append({'iteration':data['iteration'],'action':'fail','candidate':candidate,'error_type':error_type,'at_utc':_now()})
    elif action=='status':
        _save(data,p);return json.dumps({'status':data['status'],'iteration':data['iteration'],'progress':_progress(data),'next_step':data.get('next_step')},ensure_ascii=False,indent=2)
    elif action=='gate':
        result=_progress(data);result['reason']='Decision blocked until completion threshold is met and unresolved conflicts are zero.' if not result['decision_allowed'] else 'Decision gate passed.';return json.dumps(result,ensure_ascii=False,indent=2)
    elif action=='finish':
        result=_progress(data)
        if not result['decision_allowed']:return json.dumps({'status':'blocked','reason':'Final decision is not allowed: incomplete data or unresolved conflicts.','progress':result},ensure_ascii=False,indent=2)
        data['status']='finished';data['finished_at_utc']=_now();data['next_step']='Generate final report.'
    _save(data,p)
    return json.dumps({'status':data['status'],'iteration':data['iteration'],'progress':_progress(data),'next_step':data.get('next_step')},ensure_ascii=False,indent=2)

TOOLS=[ToolSpec(name='research_controller',description='Checkpointed research controller with short iterations, failure recovery, progress evaluation, budgets and a decision gate.',input_schema={'type':'object','properties':{'action':{'type':'string','enum':['start','step','record','fail','status','gate','finish']},'session_id':{'type':'string'},'goal':{'type':'string'},'candidates':{'type':'string'},'criteria':{'type':'string'},'candidate':{'type':'string'},'attribute':{'type':'string'},'value':{'type':'string'},'source_url':{'type':'string'},'source_type':{'type':'string'},'confidence':{'type':'string'},'note':{'type':'string'},'error_type':{'type':'string'},'error_message':{'type':'string'},'max_iterations':{'type':'integer'},'max_attempts_per_candidate':{'type':'integer'},'min_completion':{'type':'number'}},'required':['action','session_id']},handler=research_controller)]
