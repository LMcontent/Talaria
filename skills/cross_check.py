from talaria.providers.base import ToolSpec

import json
import re
import sqlite3
from pathlib import Path

DB = Path('research') / 'dataset.sqlite3'
WEIGHTS = {'manufacturer': 0.9, 'dealer': 0.8, 'marketplace': 0.6, 'aggregator': 0.35, 'forum': 0.3}


def _norm(value):
    s = re.sub(r'\s+', '', str(value or '')).replace(',', '.')
    m = re.search(r'-?\d+(?:\.\d+)?', s)
    return float(m.group(0)) if m else None


def cross_check(topic: str, item: str, attribute: str, tolerance_percent: float = 1.0) -> str:
    """Cross-check an attribute of an item across recorded sources and return an agreement verdict."""
    if not DB.exists():
        return json.dumps({'verdict': 'insufficient', 'reason': 'dataset is empty'}, ensure_ascii=False)
    conn = sqlite3.connect(DB)
    try:
        rows = conn.execute(
            'SELECT value, source_url, source_domain, source_type, confidence, ts_utc FROM observations'
            ' WHERE topic=? AND item=? AND attribute=? ORDER BY id',
            (topic, item, attribute)).fetchall()
    finally:
        conn.close()
    if not rows:
        return json.dumps({'verdict': 'insufficient', 'reason': 'no observations recorded'}, ensure_ascii=False)

    entries = [{'value': r[0], 'url': r[1], 'domain': r[2], 'type': (r[3] or '').lower(),
                'confidence': r[4], 'ts_utc': r[5], 'numeric': _norm(r[0])} for r in rows]

    numerics = [e['numeric'] for e in entries if e['numeric'] is not None]
    distinct_domains = {e['domain'] for e in entries if e['domain']}
    max_weight = max((WEIGHTS.get(e['type'], 0.4) for e in entries), default=0.4)

    if len(entries) == 1:
        verdict, conf = 'single-source', max_weight * 0.8
    elif len(numerics) == len(entries):
        base = max(numerics, key=abs) or 1.0
        tol = abs(base) * tolerance_percent / 100.0
        spread = max(numerics) - min(numerics)
        if spread <= tol:
            verdict = 'confirmed' if len(distinct_domains) >= 2 else 'partial'
            conf = min(0.95, max_weight + (0.1 if len(distinct_domains) >= 2 else 0))
        else:
            verdict, conf = 'conflict', 0.3
    else:
        texts = {re.sub(r'\s+', ' ', str(e['value'])).strip().lower() for e in entries}
        verdict = 'confirmed' if len(texts) == 1 and len(distinct_domains) >= 2 else 'partial'
        conf = min(0.9, max_weight + (0.05 if len(distinct_domains) >= 2 else 0))

    if verdict == 'conflict':
        conf = min(conf, 0.3)
    label = 'high' if conf >= 0.75 else ('medium' if conf >= 0.5 else 'low')
    return json.dumps({
        'topic': topic, 'item': item, 'attribute': attribute,
        'verdict': verdict, 'recommended_confidence': label,
        'observations': entries, 'distinct_domains': sorted(distinct_domains),
        'tolerance_percent': tolerance_percent,
        'note': {'confirmed': 'values agree across 2+ domains',
                 'partial': 'agrees but from one domain only - find a second source',
                 'single-source': 'only one observation - search other sites',
                 'conflict': 'values diverge beyond tolerance - verify manually',
                 'insufficient': 'no data'}[verdict]
    }, ensure_ascii=False, indent=1)


TOOLS = [
    ToolSpec(
        name='cross_check',
        description='Cross-checks a recorded attribute across sources in the research dataset and returns an agreement verdict with recommended confidence.',
        input_schema={
            'type': 'object',
            'properties': {
                'topic': {'type': 'string', 'description': 'Research topic, e.g. welders-vols.'},
                'item': {'type': 'string', 'description': 'Item name/model, e.g. SAIVXIAN A-3.'},
                'attribute': {'type': 'string', 'description': 'Attribute to verify, e.g. price.'},
                'tolerance_percent': {'type': 'number', 'description': 'Allowed numeric spread in percent. Default 1.0.'}
            },
            'required': ['topic', 'item', 'attribute']
        },
        handler=cross_check,
    )
]
