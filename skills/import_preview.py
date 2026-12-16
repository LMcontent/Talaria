from talaria.providers.base import ToolSpec

import csv
import io
from pathlib import Path


def import_preview(path: str, max_rows: int = 50) -> str:
    """Preview CSV or Markdown records from a workspace file without changing it."""
    root = Path('.').resolve()
    requested = Path(path)
    candidates = [(root / requested).resolve(), (root / 'workspace' / requested).resolve()]
    source = next((item for item in candidates if item.is_file()), None)
    if source is None:
        return 'ERROR: file not found in workspace.'
    try:
        source.relative_to(root)
    except ValueError:
        return 'ERROR: file must stay inside workspace.'
    if source.suffix.lower() not in ('.csv', '.md', '.markdown'):
        return 'ERROR: only CSV and Markdown files are supported.'
    limit = max(1, min(int(max_rows), 200))
    text = source.read_text(encoding='utf-8-sig', errors='replace')
    rows = []
    if source.suffix.lower() == '.csv':
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            rows.append(dict(row))
            if len(rows) >= limit: break
    else:
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith('- '):
                rows.append({'title': stripped[2:].strip(), 'body': '', 'kind': 'note'})
            elif stripped.startswith('## '):
                rows.append({'title': stripped[3:].strip(), 'body': '', 'kind': 'note'})
            if len(rows) >= limit: break
    if not rows:
        return f'No importable records found in {source.name}.'
    lines=[f'Preview: {source.name}',f'Records shown: {len(rows)}']
    for n,row in enumerate(rows,1):
        title=row.get('title') or row.get('name') or row.get('task') or '(untitled)'
        kind=row.get('kind') or row.get('type') or 'note'
        body=row.get('body') or row.get('description') or row.get('text') or ''
        lines.append(f'{n}. [{kind}] {title}' + (f' — {body[:160]}' if body else ''))
    return '\n'.join(lines)


TOOLS = [
    ToolSpec(
        name='import_preview',
        description='Previews records that could be imported from a local CSV or Markdown file without modifying data.',
        input_schema={
            'type': 'object',
            'properties': {
                'path': {'type': 'string', 'description': 'CSV or Markdown file path inside workspace.'},
                'max_rows': {'type': 'integer', 'description': 'Maximum records to preview, 1-200. Default 50.'}
            },
            'required': ['path']
        },
        handler=import_preview,
    )
]
