"""Review paired answers locally; publish only explicitly accepted training examples."""
import argparse
import json
from pathlib import Path

from talaria.config import load_config


def review(source, folder, approve):
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / name for name in ('approved-sft.jsonl', 'approved-dpo.jsonl')]
    if any(p.exists() for p in paths):
        raise FileExistsError('Archive previous exports first')
    pairs = {}
    with source.open(encoding='utf-8-sig') as data:
        for line in data:
            if not line.strip():
                continue
            row = json.loads(line)
            fields = [row[k] for k in ('prompt', 'chosen', 'rejected')]
            if not all(isinstance(x, str) and x.strip() for x in fields):
                raise ValueError('Expected three nonempty strings')
            prompt, good, bad = (x.strip() for x in fields)
            if good != bad and prompt not in pairs and approve(prompt, good, bad):
                pairs[prompt] = (good, bad)
    if not pairs:
        return 0
    with paths[0].open('x', encoding='utf8') as sft, paths[1].open('x', encoding='utf8') as dpo:
        for prompt, (good, bad) in pairs.items():
            messages = [{'role':'user','content':prompt}, {'role':'assistant','content':good}]
            sft.write(json.dumps(dict(messages=messages), ensure_ascii=False)+'\n')
            dpo.write(json.dumps(dict(prompt=prompt, chosen=good, rejected=bad), ensure_ascii=False)+'\n')
    return len(pairs)


def approve(prompt, good, bad):
    print(json.dumps(dict(prompt=prompt,chosen=good,rejected=bad), ensure_ascii=False, indent=2))
    return input('Correct, verified and free of sensitive data? [y/N] ').strip().lower() == 'y'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pairs', type=Path)
    args = parser.parse_args()
    print(review(args.pairs, Path(load_config().workspace_dir)/'learning', approve), 'approved pairs')
