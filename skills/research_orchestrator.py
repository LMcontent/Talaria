from talaria.providers.base import ToolSpec

import json
import re
from datetime import datetime, timezone
from pathlib import Path


MAX_TEXT = 20000


def _safe_name(value):
    value = re.sub(r'[^A-Za-z0-9А-Яа-я._-]+', '_', value.strip())
    return value[:100] or 'session'


def _workspace():
    root = Path('.').resolve()
    path = root / 'workspace' / 'research_sessions'
    path.mkdir(parents=True, exist_ok=True)
    return path


def _path(session_id):
    p = (_workspace() / (_safe_name(session_id) + '.json')).resolve()
    p.relative_to(_workspace().resolve())
    return p


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def research_orchestrator(
    action: str,
    session_id: str,
    goal: str = '',
    candidates: str = '',
    criteria: str = '',
    candidate: str = '',
    attribute: str = '',
    value: str = '',
    source_url: str = '',
    source_type: str = '',
    confidence: str = 'medium',
    note: str = '',
    status: str = '',
    next_step: str = '',
) -> str:
    """Create/update/resume a persistent research session in workspace."""
    actions = {'create', 'get', 'add_observation', 'missing', 'set_status', 'next', 'finish'}
    if action not in actions:
        return 'ERROR: action must be one of: ' + ', '.join(sorted(actions))
    if not session_id.strip():
        return 'ERROR: session_id is required.'
    path = _path(session_id)

    if action == 'create':
        if path.exists():
            return 'ERROR: session already exists; use get or update actions.'
        def split(value):
            return [x.strip() for x in re.split(r'[\n;|]', value or '') if x.strip()]
        data = {
            'session_id': session_id.strip(), 'created_at_utc': _now(), 'updated_at_utc': _now(),
            'goal': goal.strip()[:MAX_TEXT], 'criteria': split(criteria),
            'candidates': {x: {'status': 'new', 'attempts': 0, 'observations': [], 'missing': [], 'notes': []}
                          for x in split(candidates)},
            'next_step': next_step.strip(), 'history': []
        }
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        return json.dumps(data, ensure_ascii=False, indent=2)

    if not path.exists():
        return 'ERROR: research session does not exist; create it first.'
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except Exception as exc:
        return f'ERROR: session file is invalid: {exc}'

    if action == 'get':
        return json.dumps(data, ensure_ascii=False, indent=2)

    if action == 'add_observation':
        if not candidate.strip() or not attribute.strip() or not value.strip():
            return 'ERROR: candidate, attribute and value are required.'
        if candidate not in data['candidates']:
            data['candidates'][candidate] = {'status': 'new', 'attempts': 0, 'observations': [], 'missing': [], 'notes': []}
        obs = {
            'attribute': attribute.strip(), 'value': value.strip()[:MAX_TEXT],
            'source_url': source_url.strip(), 'source_type': source_type.strip(),
            'confidence': confidence.strip() or 'medium', 'observed_at_utc': _now(),
            'note': note.strip()[:2000]
        }
        data['candidates'][candidate]['observations'].append(obs)
        data['candidates'][candidate]['attempts'] += 1
        data['updated_at_utc'] = _now()
        data['history'].append({'at_utc': _now(), 'action': action, 'candidate': candidate, 'attribute': attribute})

    elif action == 'missing':
        if not candidate.strip() or not attribute.strip():
            return 'ERROR: candidate and attribute are required.'
        if candidate not in data['candidates']:
            data['candidates'][candidate] = {'status': 'new', 'attempts': 0, 'observations': [], 'missing': [], 'notes': []}
        if attribute not in data['candidates'][candidate]['missing']:
            data['candidates'][candidate]['missing'].append(attribute.strip())
        data['updated_at_utc'] = _now()

    elif action == 'set_status':
        if candidate not in data['candidates']:
            return 'ERROR: unknown candidate.'
        allowed = {'new', 'researching', 'partial', 'confirmed', 'conflict', 'blocked', 'dropped', 'done'}
        if status not in allowed:
            return 'ERROR: invalid status; use: ' + ', '.join(sorted(allowed))
        data['candidates'][candidate]['status'] = status
        if note.strip(): data['candidates'][candidate]['notes'].append(note.strip()[:2000])
        data['updated_at_utc'] = _now()

    elif action == 'next':
        if next_step.strip(): data['next_step'] = next_step.strip()[:MAX_TEXT]
        else:
            pending = []
            for name, item in data['candidates'].items():
                if item['status'] not in ('confirmed', 'done', 'dropped'):
                    pending.append({'candidate': name, 'status': item['status'], 'missing': item['missing']})
            data['next_step'] = 'Continue with: ' + json.dumps(pending, ensure_ascii=False)
        data['updated_at_utc'] = _now()

    elif action == 'finish':
        data['finished_at_utc'] = _now()
        data['next_step'] = next_step.strip() or 'Manual review of conflicts and final recommendation.'
        data['updated_at_utc'] = _now()

    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    return json.dumps(data, ensure_ascii=False, indent=2)


TOOLS = [
    ToolSpec(
        name='research_orchestrator',
        description='Persists long-running research sessions: goal, candidates, observations, sources, missing attributes, conflicts, statuses and next steps.',
        input_schema={
            'type': 'object',
            'properties': {
                'action': {'type': 'string', 'enum': ['create', 'get', 'add_observation', 'missing', 'set_status', 'next', 'finish']},
                'session_id': {'type': 'string'}, 'goal': {'type': 'string'}, 'candidates': {'type': 'string'},
                'criteria': {'type': 'string'}, 'candidate': {'type': 'string'}, 'attribute': {'type': 'string'},
                'value': {'type': 'string'}, 'source_url': {'type': 'string'}, 'source_type': {'type': 'string'},
                'confidence': {'type': 'string'}, 'note': {'type': 'string'}, 'status': {'type': 'string'},
                'next_step': {'type': 'string'}
            },
            'required': ['action', 'session_id']
        },
        handler=research_orchestrator,
    )
]
