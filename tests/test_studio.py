import json
import pytest

from talaria.agent import Agent
from talaria.providers import ProviderResponse, ToolCall, ToolSpec
from talaria.experience import summary
from talaria.evaluate import evaluate
from talaria.review_pairs import review
from tests.conftest import ScriptedProvider
from tests.test_web import app_factory


def test_experience(tmp_path):
    provider = ScriptedProvider([ProviderResponse('',[ToolCall(str(i),'clock',{}) for i in range(3)]),ProviderResponse('ok')])
    tool = ToolSpec('clock','',{},lambda: 'Error: confidential')
    Agent(provider,[tool],experience=(str(tmp_path),'local','Q')).run('secret')
    data = summary(tmp_path)
    assert data['tools'][0]['errors'] == 3 and data['suggestions']
    raw = (tmp_path/'learning'/'experience.sqlite3').read_bytes()
    assert b'confidential' not in raw and b'secret' not in raw


def test_dashboard(app_factory):
    client, _, _ = app_factory([])
    assert client.get('/api/learning').json['tools'] == []
    for name in ['studio.js','studio.css']:
        assert client.get('/static/'+name).status_code == 200


def test_comparison():
    provider = ScriptedProvider([ProviderResponse('221'),ProviderResponse('wrong'),
                                 ProviderResponse('',[ToolCall('1','current_time',{})])])
    assert [row['passed'] for row in evaluate(provider)] == [True,False,True]


def test_review_pairs(tmp_path):
    source = tmp_path/'pairs.jsonl'
    source.write_text('\n'.join(json.dumps(dict(prompt=q, chosen='good', rejected='bad')) for q in ('a','b','a')))
    folder = tmp_path/'learning'
    assert review(source,folder,lambda q,*args:q=='a') == 1
    assert json.loads((folder/'approved-dpo.jsonl').read_text())['rejected']=='bad'
    assert 'bad' not in (folder/'approved-sft.jsonl').read_text()
    assert len(summary(tmp_path)['datasets'])==2
    with pytest.raises(FileExistsError):
        review(source,folder,None)


def test_semantic(tmp_path,monkeypatch):
    from skills import lesson_search
    from talaria.tools.errbook import errbook_add
    np = pytest.importorskip('numpy')
    monkeypatch.setenv('TALARIA_EMBEDDINGS_DIR',str(tmp_path))
    monkeypatch.setenv('WORKSPACE_DIR',str(tmp_path))
    errbook_add(str(tmp_path),'network outage','check server')
    errbook_add(str(tmp_path),'spreadsheet problem','verify file')
    class Fake:
        def encode(self,*a,**kw):
            return np.array([[1,0],[1,0],[0,1]])
    monkeypatch.setattr(lesson_search,'encoder',lambda _:Fake())
    assert 'check server' in json.loads(lesson_search.find('offline'))[0]['example']
