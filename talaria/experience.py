"""Workspace-local measurements. No conversation text or tool arguments."""
import sqlite3
from contextlib import closing
from pathlib import Path


def database(workspace):
    root = Path(workspace) / 'learning'
    root.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(root / 'experience.sqlite3', timeout=2)


def record(workspace, backend, model, name, result, elapsed):
    failed = result.lstrip().lower().startswith(('error:', 'error running tool ', 'ошибка:', 'failed:'))
    with closing(database(workspace)) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS calls(
            id INTEGER PRIMARY KEY, ts TEXT DEFAULT CURRENT_TIMESTAMP,
            backend TEXT, model TEXT, tool TEXT, failed INTEGER, ms INTEGER)''')
        db.execute('INSERT INTO calls(backend,model,tool,failed,ms) VALUES(?,?,?,?,?)',
                   (backend, model, name, int(failed), round(elapsed * 1000)))
        db.execute('DELETE FROM calls WHERE id <= (SELECT max(id)-10000 FROM calls)')


def summary(workspace):
    from talaria.tools.errbook import _load
    from talaria.tools.state_lock import STATE_LOCK
    with STATE_LOCK:
        count = len(_load(workspace)['entries'])
    rows = []
    trend = []
    evaluations = []
    if (Path(workspace) / 'learning' / 'experience.sqlite3').is_file():
        with closing(database(workspace)) as db:
            db.row_factory = sqlite3.Row
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='calls'").fetchone():
                trend = [dict(r) for r in db.execute('''SELECT date(ts) AS day, count(*) AS calls,
                    sum(failed) AS errors FROM calls GROUP BY day ORDER BY day DESC LIMIT 14''')][::-1]
                rows = [dict(r) for r in db.execute('''SELECT backend,model,tool,count(*) AS calls,
                    sum(failed) AS errors, round(avg(ms)) AS ms FROM calls
                    GROUP BY backend,model,tool ORDER BY calls DESC,tool''')]
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='evaluations'").fetchone():
                import json
                for row in db.execute('SELECT * FROM evaluations ORDER BY rowid DESC LIMIT 10'):
                    results = json.loads(row['results'])
                    evaluations.append(dict(model=row['model'], ts=row['ts'], total=len(results),
                                            passed=sum(r['passed'] for r in results),
                                            seconds=round(sum(r['seconds'] for r in results), 2)))
    suggestions = []
    for row in rows:
        if row['errors'] >= 2:
            suggestions.append(f"{row['tool']} · {row['model']}: проверьте причины повторных ошибок ({row['errors']}).")
        elif row['calls'] >= 5:
            suggestions.append(f"{row['tool']} · {row['model']}: {row['calls']} вызовов. Проверьте, можно ли объединить повторяющиеся действия в навык.")
    datasets = {}
    for name in ('pairs.jsonl', 'approved-sft.jsonl', 'approved-dpo.jsonl', 'reviewed.jsonl'):
        path = Path(workspace) / 'learning' / name
        if path.is_file() and not path.is_symlink():
            datasets[name] = path.stat().st_size
    return dict(trend=trend, lessons=count, tools=rows, suggestions=suggestions[:5], evaluations=evaluations, datasets=datasets)
