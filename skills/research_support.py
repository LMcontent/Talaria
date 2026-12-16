from talaria.providers.base import ToolSpec

import csv
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path


def _root():
    p = (Path('.').resolve() / 'workspace' / 'research_support').resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _safe(value):
    return re.sub(r'[^A-Za-z0-9А-Яа-я._-]+', '_', value.strip())[:100] or 'item'


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _quality(source_type, url=''):
    t = (source_type or '').lower()
    if 'manufacturer' in t or 'производ' in t: return 1.00
    if 'official dealer' in t or 'официальн' in t: return 0.85
    if 'dealer' in t or 'дилер' in t: return 0.75
    if 'store' in t or 'магазин' in t: return 0.65
    if 'marketplace' in t or 'маркетплейс' in t: return 0.55
    if 'aggregator' in t or 'агрегатор' in t: return 0.40
    if 'forum' in t or 'форум' in t: return 0.25
    host = (url.split('/')[2] if '://' in url else '').lower()
    if host.startswith('www.') and any(x in host for x in ('manufacturer', 'jilong', 'snr')): return 0.90
    return 0.50


def research_support(action: str, topic: str = '', item: str = '', attribute: str = '', value: str = '', source_url: str = '', source_type: str = '', confidence: str = 'medium', note: str = '', old_value: str = '', new_value: str = '', tolerance_percent: float = 1.0, evidence_text: str = '', output_name: str = '') -> str:
    """Support persistent research: source quality, conflicts, evidence, reports and price deltas."""
    valid = {'source_quality', 'conflict', 'evidence', 'report_csv', 'price_delta'}
    if action not in valid: return 'ERROR: action must be one of: ' + ', '.join(sorted(valid))
    if not topic.strip(): return 'ERROR: topic is required.'
    base = _root() / _safe(topic)
    base.mkdir(parents=True, exist_ok=True)
    now = _now()

    if action == 'source_quality':
        score = _quality(source_type, source_url)
        level = 'high' if score >= .85 else 'medium' if score >= .55 else 'low'
        return json.dumps({'source_url': source_url, 'source_type': source_type or 'unknown', 'score': score, 'quality': level, 'checked_at_utc': now}, ensure_ascii=False, indent=2)

    if action == 'conflict':
        try:
            a = float(re.sub(r'[^0-9.-]', '', old_value.replace(',', '.')))
            b = float(re.sub(r'[^0-9.-]', '', new_value.replace(',', '.')))
            spread = abs(a-b)/max(abs(a),abs(b))*100 if max(abs(a),abs(b)) else 0
            verdict = 'agreement' if spread <= tolerance_percent else 'conflict'
        except Exception:
            spread = None; verdict = 'unresolved_non_numeric'
        return json.dumps({'item': item, 'attribute': attribute, 'old_value': old_value, 'new_value': new_value, 'spread_percent': spread, 'tolerance_percent': tolerance_percent, 'verdict': verdict, 'note': 'Do not average different product versions; verify model/variant.' if verdict == 'conflict' else '', 'checked_at_utc': now}, ensure_ascii=False, indent=2)

    if action == 'evidence':
        if not item or not evidence_text: return 'ERROR: item and evidence_text are required.'
        folder = base / _safe(item); folder.mkdir(exist_ok=True)
        digest = hashlib.sha256(evidence_text.encode('utf-8')).hexdigest()
        stem = _safe(attribute or 'observation') + '_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        text_path = folder / (stem + '.txt'); manifest_path = folder / (stem + '.json')
        text_path.write_text(evidence_text, encoding='utf-8')
        manifest = {'topic': topic, 'item': item, 'attribute': attribute, 'value': value, 'source_url': source_url, 'source_type': source_type, 'confidence': confidence, 'sha256': digest, 'saved_at_utc': now, 'evidence_file': str(text_path.relative_to(_root()))}
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        return json.dumps(manifest, ensure_ascii=False, indent=2)

    if action == 'price_delta':
        try:
            a = float(re.sub(r'[^0-9.-]', '', old_value.replace(',', '.'))); b = float(re.sub(r'[^0-9.-]', '', new_value.replace(',', '.')))
            delta = b-a; percent = delta/a*100 if a else None
        except Exception: return 'ERROR: old_value and new_value must contain numeric prices.'
        return json.dumps({'item': item, 'old_price': a, 'new_price': b, 'delta': delta, 'delta_percent': percent, 'direction': 'down' if delta < 0 else 'up' if delta > 0 else 'unchanged', 'checked_at_utc': now}, ensure_ascii=False, indent=2)

    # report_csv: read JSONL observations in the topic directory, if present; otherwise write supplied row.
    report = base / (_safe(output_name or 'research_report') + '.csv')
    rows = []
    observations = base / 'observations.jsonl'
    if observations.exists():
        for line in observations.read_text(encoding='utf-8').splitlines():
            try: rows.append(json.loads(line))
            except Exception: pass
    if item or attribute or value:
        rows.append({'item': item, 'attribute': attribute, 'value': value, 'source_url': source_url, 'source_type': source_type, 'confidence': confidence, 'note': note, 'observed_at_utc': now})
    keys = sorted({k for row in rows for k in row})
    with report.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=keys or ['item', 'attribute', 'value'], extrasaction='ignore'); writer.writeheader(); writer.writerows(rows)
    return json.dumps({'report': str(report.relative_to(_root())), 'rows': len(rows), 'created_at_utc': now}, ensure_ascii=False, indent=2)


TOOLS = [ToolSpec(name='research_support', description='Supports long-running research with source quality scoring, conflict checks, evidence manifests, CSV reports and price deltas.', input_schema={'type':'object','properties':{'action':{'type':'string','enum':['source_quality','conflict','evidence','report_csv','price_delta']},'topic':{'type':'string'},'item':{'type':'string'},'attribute':{'type':'string'},'value':{'type':'string'},'source_url':{'type':'string'},'source_type':{'type':'string'},'confidence':{'type':'string'},'note':{'type':'string'},'old_value':{'type':'string'},'new_value':{'type':'string'},'tolerance_percent':{'type':'number'},'evidence_text':{'type':'string'},'output_name':{'type':'string'}},'required':['action','topic']}, handler=research_support)]
