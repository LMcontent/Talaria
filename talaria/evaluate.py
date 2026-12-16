"""Opt-in local model smoke test. No agent, workspace data or tool execution."""
import argparse
import json
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from talaria.config import load_config
from talaria.experience import database
from talaria.providers import ToolSpec, make_provider


def evaluate(provider):
    result = []
    for label, question, expected in [('arithmetic', 'Return only the number: 13 * 17', '221'),
            ('format', 'Ответь только словом ТАЛАРИЯ без кавычек.', 'ТАЛАРИЯ'),
            ('tool', 'Call current_time once with no arguments.', None)]:
        tools = [] if expected else [ToolSpec('current_time', 'Tell current time',
                 {'type':'object','properties':{}}, lambda: None)]
        started = time.monotonic()
        reply = provider.chat([{'role':'user','content':question}], 'Follow instructions exactly.', tools)
        passed = (reply.text.strip() == expected if expected else
                  len(reply.tool_calls) == 1 and reply.tool_calls[0].name == 'current_time'
                  and reply.tool_calls[0].input == {})
        result.append(dict(test=label, passed=passed, seconds=round(time.monotonic()-started, 2)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('models', nargs='+', help='Exact local Studio IDs')
    args = parser.parse_args()
    cfg = replace(load_config(), provider='unsloth')
    for name in args.models:
        provider = make_provider(replace(cfg, unsloth_model=name))
        try:
            if name not in provider.discover():
                raise SystemExit(f'Model not listed: {name}')
            results = evaluate(provider)
        finally:
            provider.client.close()
        with closing(database(cfg.workspace_dir)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS evaluations(ts TEXT DEFAULT CURRENT_TIMESTAMP, model TEXT, results TEXT)')
            db.execute('INSERT INTO evaluations(model,results) VALUES(?,?)', (name,json.dumps(results)))
        print(name, results)


if __name__ == '__main__':
    main()
