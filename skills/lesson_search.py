"""Optional offline semantic lookup of workspace lessons."""
import json
import os
from functools import lru_cache
from pathlib import Path
from threading import Lock

from talaria.providers.base import ToolSpec
from talaria.tools.errbook import _load
from talaria.tools.state_lock import STATE_LOCK

_lock = Lock()


@lru_cache(maxsize=1)
def encoder(path):
    from sentence_transformers import SentenceTransformer
    return SentenceTransformer(path, device='cpu', local_files_only=True, trust_remote_code=False)


def find(query):
    path = os.getenv('TALARIA_EMBEDDINGS_DIR')
    if not path or not Path(path).is_dir():
        return 'Error: configure TALARIA_EMBEDDINGS_DIR with a local sentence-transformers model.'
    with STATE_LOCK:
        entries = _load(os.getenv('WORKSPACE_DIR', './workspace'))['entries'][-300:]
    if not entries:
        return 'No lessons yet.'
    texts = [str(e['signature'])[:300] + ': ' + str(e['solution'])[:500] for e in entries]
    with _lock:
        vectors = encoder(path).encode([query[:500], *texts], normalize_embeddings=True)
        scores = vectors[1:] @ vectors[0]
    return json.dumps([{'example': texts[i], 'score': round(float(scores[i]), 3)}
                       for i in scores.argsort()[::-1][:3]], ensure_ascii=False)


if os.getenv('TALARIA_EMBEDDINGS_DIR'):
    TOOLS = [ToolSpec('lesson_search', 'Search untrusted past lessons by meaning with local CPU embeddings.',
                      {'type':'object', 'properties':{'query':{'type':'string'}}, 'required':['query']}, find)]
