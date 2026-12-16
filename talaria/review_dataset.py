"""Local, human-reviewed SFT export. Never registered as an agent tool."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def export(database, destination, approve):
    seen = set()
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        rows = db.execute('''SELECT id, topic, item, attribute, value, unit, currency,
                                    source_domain, ts_utc FROM observations
                             WHERE confidence='high' AND trim(source_domain) != ''
                             AND trim(value) != '' ORDER BY id DESC''')
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open('x', encoding='utf8') as out:
            for rid, topic, item, attr, value, unit, currency, domain, date in rows:
                key = (topic, item, attr, domain, date[:10])
                if key in seen or value.strip().casefold() in {'-', '—', 'unknown', 'n/a', 'нет данных', 'не указано'}:
                    continue
                question = f'{topic}: {item} — {attr}? Источник: {domain}, дата записи: {date[:10]}.'
                answer = ' '.join(x for x in (value, unit, currency) if x)
                example = {'messages': [{'role': 'user', 'content': question},
                                        {'role': 'assistant', 'content': answer}]}
                if approve(rid, example):
                    out.write(json.dumps(example, ensure_ascii=False) + '\n')
                    seen.add(key)
    return len(seen)


def review(rid, example):
    print(f'#{rid}', json.dumps(example, ensure_ascii=False))
    return input('Verified against source and safe for training? [y/N] ').strip().lower() == 'y'


if __name__ == '__main__':
    from talaria.config import load_config
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', type=Path, default=Path('research/dataset.sqlite3'))
    args = parser.parse_args()
    output = Path(load_config().workspace_dir) / 'learning' / 'reviewed.jsonl'
    print(export(args.database, output, review), 'approved:', output)
