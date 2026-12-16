from talaria.providers.base import ToolSpec

import csv
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

DB_DIR = Path('research')


def _db():
    DB_DIR.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_DIR / 'dataset.sqlite3')
    conn.execute('''CREATE TABLE IF NOT EXISTS observations(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts_utc TEXT NOT NULL,
        topic TEXT NOT NULL,
        item TEXT NOT NULL,
        attribute TEXT NOT NULL,
        value TEXT,
        unit TEXT,
        currency TEXT,
        source_url TEXT,
        source_domain TEXT,
        source_type TEXT,
        confidence TEXT,
        notes TEXT)''')
    return conn


def _domain(url):
    try:
        return (urlparse(url).hostname or '').lower()
    except Exception:
        return ''


def research_dataset(action: str, topic: str = '', item: str = '', attribute: str = '',
                     value: str = '', unit: str = '', currency: str = '',
                     source_url: str = '', source_type: str = '',
                     confidence: str = 'medium', notes: str = '',
                     filter_text: str = '', limit_rows: int = 50,
                     export_name: str = 'export') -> str:
    """Persistent research dataset: add, list, search, stats, export_csv."""
    action = (action or '').strip().lower()
    conn = _db()
    try:
        if action == 'add':
            if not topic or not item or not attribute:
                return 'ERROR: add requires topic, item and attribute.'
            ts = datetime.now(timezone.utc).isoformat(timespec='seconds')
            cur = conn.execute(
                'INSERT INTO observations(ts_utc,topic,item,attribute,value,unit,currency,source_url,source_domain,source_type,confidence,notes)'
                ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (ts, topic.strip(), item.strip(), attribute.strip(), str(value), unit.strip(), currency.strip(),
                 source_url.strip(), _domain(source_url), source_type.strip(), confidence.strip(), notes.strip()))
            conn.commit()
            return json.dumps({'status': 'added', 'id': cur.lastrowid, 'ts_utc': ts}, ensure_ascii=False)

        if action in ('list', 'search'):
            sql = 'SELECT * FROM observations'
            args = []
            if filter_text:
                sql += ' WHERE topic LIKE ? OR item LIKE ? OR attribute LIKE ? OR value LIKE ? OR source_url LIKE ?'
                like = f'%{filter_text}%'
                args = [like] * 5
            sql += ' ORDER BY id DESC LIMIT ?'
            args.append(max(1, min(int(limit_rows), 500)))
            rows = conn.execute(sql, args).fetchall()
            cols = [d[0] for d in conn.execute('SELECT * FROM observations LIMIT 0').description]
            return json.dumps({'count': len(rows), 'rows': [dict(zip(cols, r)) for r in rows]}, ensure_ascii=False, indent=1)

        if action == 'stats':
            total = conn.execute('SELECT COUNT(*) FROM observations').fetchone()[0]
            by_item = conn.execute('SELECT item, COUNT(*) c FROM observations GROUP BY item ORDER BY c DESC LIMIT 50').fetchall()
            by_attr = conn.execute('SELECT attribute, COUNT(*) c FROM observations GROUP BY attribute ORDER BY c DESC LIMIT 50').fetchall()
            topics = conn.execute('SELECT DISTINCT topic FROM observations LIMIT 50').fetchall()
            return json.dumps({'total': total, 'by_item': by_item, 'by_attribute': by_attr,
                               'topics': [t[0] for t in topics]}, ensure_ascii=False, indent=1)

        if action == 'export_csv':
            safe = re.sub(r'[^A-Za-z0-9_.-]+', '_', export_name or 'export').strip('_') or 'export'
            if not safe.endswith('.csv'):
                safe += '.csv'
            path = DB_DIR / safe
            rows = conn.execute('SELECT * FROM observations ORDER BY id').fetchall()
            cols = [d[0] for d in conn.execute('SELECT * FROM observations LIMIT 0').description]
            with open(path, 'w', newline='', encoding='utf-8-sig') as f:
                w = csv.writer(f, delimiter=';')
                w.writerow(cols)
                w.writerows(rows)
            return json.dumps({'exported': str(path), 'rows': len(rows)}, ensure_ascii=False)

        return 'ERROR: action must be one of: add, list, search, stats, export_csv.'
    finally:
        conn.close()


TOOLS = [
    ToolSpec(
        name='research_dataset',
        description='Persistent research dataset in workspace/research: append observations, list/search, stats and CSV export.',
        input_schema={
            'type': 'object',
            'properties': {
                'action': {'type': 'string', 'description': 'One of: add, list, search, stats, export_csv.'},
                'topic': {'type': 'string', 'description': 'Research topic, e.g. "welders-vols".'},
                'item': {'type': 'string', 'description': 'Item name/model.'},
                'attribute': {'type': 'string', 'description': 'Observed attribute: price, splice_time, battery, warranty, url...'},
                'value': {'type': 'string', 'description': 'Observed value.'},
                'unit': {'type': 'string', 'description': 'Unit, e.g. RUB, sec, mAh.'},
                'currency': {'type': 'string', 'description': 'Currency code if applicable.'},
                'source_url': {'type': 'string', 'description': 'Source URL of the observation.'},
                'source_type': {'type': 'string', 'description': 'manufacturer, dealer, marketplace, aggregator, forum.'},
                'confidence': {'type': 'string', 'description': 'high, medium or low.'},
                'notes': {'type': 'string', 'description': 'Free-form note.'},
                'filter_text': {'type': 'string', 'description': 'Substring filter for list/search.'},
                'limit_rows': {'type': 'integer', 'description': 'Max rows for list/search, 1-500.'},
                'export_name': {'type': 'string', 'description': 'CSV file name inside workspace/research/.'}
            },
            'required': ['action']
        },
        handler=research_dataset,
    )
]
