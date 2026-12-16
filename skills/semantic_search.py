from talaria.providers.base import ToolSpec

import math
import re
from collections import Counter
from pathlib import Path


def semantic_search(query: str, extensions: str = 'md,txt,py', max_results: int = 20) -> str:
    """Rank local text files by token overlap with the query."""
    root=Path('.').resolve(); terms=set(re.findall(r'[\wА-Яа-яЁё]{3,}',query.lower()))
    if not terms: return 'ERROR: query is empty or too short.'
    allowed={x.strip().lower().lstrip('.') for x in extensions.split(',') if x.strip()}
    scores=[]
    for path in root.rglob('*'):
        if not path.is_file() or path.suffix.lower().lstrip('.') not in allowed or any(x in path.parts for x in ('.git','__pycache__','.venv','node_modules','.sandbox')): continue
        try: text=path.read_text(encoding='utf-8',errors='ignore').lower()
        except OSError: continue
        words=re.findall(r'[\wА-Яа-яЁё]{3,}',text); counts=Counter(words); overlap=terms & set(counts)
        if overlap:
            score=sum(1+math.log(counts[w]) for w in overlap)/math.sqrt(len(words) or 1)
            scores.append((score,path,overlap))
    scores.sort(reverse=True,key=lambda x:x[0]); lines=[f'Semantic search: {query}']
    for score,path,overlap in scores[:max(1,min(int(max_results),100))]: lines.append(f'{score:.4f} {path.relative_to(root).as_posix()} [matched: {", ".join(sorted(overlap))}]')
    return '\n'.join(lines) if len(lines)>1 else 'No related documents found.'

TOOLS=[ToolSpec(name='semantic_search',description='Ranks local text files by vocabulary overlap with a query; documents remain local.',input_schema={'type':'object','properties':{'query':{'type':'string','description':'Question or terms to search for.'},'extensions':{'type':'string','description':'Comma-separated extensions. Default md,txt,py.'},'max_results':{'type':'integer','description':'Maximum results, 1-100.'}},'required':['query']},handler=semantic_search)]
