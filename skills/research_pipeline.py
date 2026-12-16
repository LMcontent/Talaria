from talaria.providers.base import ToolSpec

import json
import re
from datetime import datetime, timezone
from pathlib import Path

ATTR_ALIASES = {
    'price': ['цена', 'стоимость', 'price'],
    'availability': ['наличие', 'в наличии', 'availability', 'stock'],
    'url': ['ссылка', 'url', 'карточка'],
    'splice_time': ['скорость сварки', 'время сварки', 'splice time'],
    'alignment': ['юстировка', 'выравнивание', 'alignment'],
    'battery': ['аккумулятор', 'батарея', 'циклы', 'battery'],
    'kit': ['комплектация', 'комплект', 'kit'],
    'warranty': ['гарантия', 'warranty'],
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def safe(s):
    return re.sub(r'[^A-Za-z0-9А-Яа-я._-]+', '_', str(s).strip())[:100] or 'pipeline'


def root():
    p = (Path('.').resolve() / 'workspace' / 'research_pipelines').resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def path(session_id):
    p = (root() / (safe(session_id) + '.json')).resolve()
    p.relative_to(root().resolve())
    return p


def split(s):
    return [x.strip() for x in re.split(r'[\n;|]', s or '') if x.strip()]


def canonical(attr):
    x = attr.lower().strip()
    for key, aliases in ATTR_ALIASES.items():
        if x == key or x in aliases:
            return key
    return x


def research_pipeline(action: str, session_id: str, goal: str = '', candidates: str = '', criteria: str = '', candidate: str = '', attribute: str = '', value: str = '', source_url: str = '', source_type: str = '', confidence: str = 'medium', note: str = '', status: str = '', max_attempts: int = 3) -> str:
    """Persistent research pipeline: plans next source/attribute, records observations, detects missing data and resumes."""
    valid = {'start', 'status', 'next', 'record', 'mark_missing', 'set_status', 'finish'}
    if action not in valid:
        return 'ERROR: action must be one of: ' + ', '.join(sorted(valid))
    if not session_id.strip(): return 'ERROR: session_id is required.'
    p = path(session_id)
    if action == 'start':
        if p.exists(): return 'ERROR: pipeline already exists; use status or next.'
        attrs = [canonical(x) for x in split(criteria)]
        data = {
            'session_id': session_id, 'goal': goal.strip(), 'criteria': attrs,
            'created_at_utc': now(), 'updated_at_utc': now(), 'max_attempts': max(1, min(int(max_attempts), 10)),
            'candidates': {}, 'history': [], 'status': 'active', 'next_step': ''
        }
        for c in split(candidates):
            data['candidates'][c] = {'status': 'new', 'attempts': 0, 'observations': [], 'missing': list(attrs), 'tried_sources': []}
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    else:
        if not p.exists(): return 'ERROR: pipeline does not exist; use start first.'
        try: data = json.loads(p.read_text(encoding='utf-8'))
        except Exception as exc: return f'ERROR: invalid pipeline file: {exc}'

    if action == 'record':
        if not candidate or not attribute or not value: return 'ERROR: candidate, attribute and value are required.'
        if candidate not in data['candidates']: return 'ERROR: unknown candidate.'
        a = canonical(attribute)
        obs = {'attribute': a, 'value': value[:20000], 'source_url': source_url, 'source_type': source_type, 'confidence': confidence, 'note': note[:2000], 'observed_at_utc': now()}
        data['candidates'][candidate]['observations'].append(obs)
        data['candidates'][candidate]['attempts'] += 1
        data['candidates'][candidate]['missing'] = [x for x in data['candidates'][candidate]['missing'] if x != a]
        if source_url and source_url not in data['candidates'][candidate]['tried_sources']: data['candidates'][candidate]['tried_sources'].append(source_url)
    elif action == 'mark_missing':
        if candidate not in data['candidates'] or not attribute: return 'ERROR: candidate and attribute are required.'
        a = canonical(attribute)
        if a not in data['candidates'][candidate]['missing']: data['candidates'][candidate]['missing'].append(a)
        data['candidates'][candidate]['attempts'] += 1
        if source_url and source_url not in data['candidates'][candidate]['tried_sources']: data['candidates'][candidate]['tried_sources'].append(source_url)
        if note: data['candidates'][candidate].setdefault('notes', []).append(note[:2000])
    elif action == 'set_status':
        if candidate not in data['candidates']: return 'ERROR: unknown candidate.'
        allowed = {'new','researching','partial','confirmed','blocked','dropped','done'}
        if status not in allowed: return 'ERROR: invalid status: ' + ', '.join(sorted(allowed))
        data['candidates'][candidate]['status'] = status
        if note: data['candidates'][candidate].setdefault('notes', []).append(note[:2000])
    elif action == 'next':
        target = None
        for name, item in data['candidates'].items():
            if item['status'] in ('confirmed','done','dropped'): continue
            if item['attempts'] >= data['max_attempts'] and item['missing']:
                item['status'] = 'blocked'; continue
            if item['missing']:
                target = (name, item['missing'][0]); break
        if target:
            name, attr = target
            item = data['candidates'][name]
            source_hint = {'price':'Ozon/marketplace then dealer','availability':'Ozon/marketplace','url':'marketplace','warranty':'manufacturer or official dealer','kit':'product card/manual','battery':'manufacturer/manual/PDF','splice_time':'manufacturer/manual/PDF','alignment':'manufacturer/manual/PDF'}.get(attr, 'manufacturer/dealer')
            data['next_step'] = {'candidate': name, 'attribute': attr, 'source_hint': source_hint, 'avoid_urls': item['tried_sources'], 'instruction': f'Find {attr} for {name}; use {source_hint}; do not guess missing data.'}
        else:
            data['next_step'] = {'instruction':'All candidates are complete, blocked, or dropped; compare confirmed observations and prepare report.'}
    elif action == 'finish':
        data['status'] = 'finished'; data['finished_at_utc'] = now(); data['next_step'] = {'instruction':'Review conflicts and generate final report.'}
    data['updated_at_utc'] = now()
    data['history'].append({'action': action, 'at_utc': now(), 'candidate': candidate, 'attribute': canonical(attribute) if attribute else ''})
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    return json.dumps(data if action != 'next' else {'next_step': data['next_step'], 'session_id': session_id, 'updated_at_utc': data['updated_at_utc']}, ensure_ascii=False, indent=2)

TOOLS = [ToolSpec(name='research_pipeline', description='Persistent iterative research pipeline: plans the next source/attribute, records observations, tracks missing data, attempts, statuses and resumes after interruptions.', input_schema={'type':'object','properties':{'action':{'type':'string','enum':['start','status','next','record','mark_missing','set_status','finish']},'session_id':{'type':'string'},'goal':{'type':'string'},'candidates':{'type':'string'},'criteria':{'type':'string'},'candidate':{'type':'string'},'attribute':{'type':'string'},'value':{'type':'string'},'source_url':{'type':'string'},'source_type':{'type':'string'},'confidence':{'type':'string'},'note':{'type':'string'},'status':{'type':'string'},'max_attempts':{'type':'integer'}},'required':['action','session_id']}, handler=research_pipeline)]
