import pytest

from talaria import web
from talaria.agent import Agent
from talaria.config import load_config
from talaria.providers import make_provider
from talaria.providers.base import ProviderResponse, ToolCall, ToolSpec
from talaria.tools.errbook import errbook_add, make_errbook_tools
from tests.conftest import ScriptedProvider
from tests.test_web import make_config


def test_lan_config(monkeypatch):
    monkeypatch.setenv('LLM_PROVIDER', 'unsloth')
    monkeypatch.setenv('UNSLOTH_BASE_URL', 'http://192.168.1.100:8888/')
    monkeypatch.setenv('UNSLOTH_MODEL', 'test-gguf')
    monkeypatch.setenv('UNSLOTH_API_KEY', '')
    monkeypatch.setenv('OPENAI_COMPAT_API_KEY', 'never-send')
    cfg = load_config()
    with pytest.raises(RuntimeError, match='UNSLOTH_API_KEY'):
        make_provider(cfg)
    cfg.unsloth_api_key = 'local'
    p = make_provider(cfg)
    assert str(p.client.base_url).rstrip('/') == 'http://192.168.1.100:8888/v1'
    assert p.model == 'test-gguf' and p.client.api_key == 'local'
    p.client.close()
    cfg.unsloth_base_url = ''
    with pytest.raises(ValueError):
        make_provider(cfg)


def test_switch(tmp_path, monkeypatch):
    cfg = make_config(tmp_path, provider='unsloth', unsloth_model='gguf', unsloth_api_key='local',
                      unsloth_base_url='http://localhost:8888', claude_api_key='secret-test-key')
    def fake(cfg):
        return ScriptedProvider([ProviderResponse(text='answer-' + cfg.provider)])
    monkeypatch.setattr(web, 'make_provider', fake)
    monkeypatch.setattr(web, 'start_cron_scheduler', lambda *args: None)
    client = web.create_app(cfg).test_client()
    page = client.get('/').data
    assert b'gguf' in page and b'secret-test-key' not in page
    assert client.post('/api/chat', json=dict(message='hi', provider='unknown')).status_code == 400
    resp = client.post('/api/chat/stream', json=dict(message='hi', provider='claude'))
    assert b'answer-claude' in resp.data
    assert client.post('/api/chat', json=dict(message='hello')).json['reply'] == 'answer-unsloth'


@pytest.mark.parametrize('enabled', [True, False])
def test_reuse(tmp_path, enabled):
    errbook_add(str(tmp_path), 'missing workbook dependency', 'check openpyxl')
    tools = make_errbook_tools(str(tmp_path)) + [ToolSpec('read', '', {}, lambda: 'Error: missing workbook dependency')]
    provider = ScriptedProvider([ProviderResponse('', [ToolCall('a', 'read', {})]), ProviderResponse('done')])
    Agent(provider, tools, recall_tool_errors=enabled).run('read')
    assert ('check openpyxl' in provider.calls[-1]['history'][-1]['content']) == enabled


def test_review(tmp_path, monkeypatch):
    import json
    from skills import research_dataset as dataset
    from talaria.review_dataset import export
    monkeypatch.setattr(dataset, 'DB_DIR', tmp_path)
    for confidence, value in [('low', '7'), ('high', '8'), ('high', '9'), ('high', 'unknown')]:
        dataset.research_dataset('add', 'demo', 'item', 'weight', value, 'kg',
                                 source_url='https://example.org/private', notes='private', confidence=confidence)
    seen = []
    def approve(rid, example):
        seen.append(rid)
        return rid == 2
    dest = tmp_path / 'out.jsonl'
    db = tmp_path / 'dataset.sqlite3'
    assert export(db, dest, approve) == 1
    assert seen == [3, 2]
    text = dest.read_text(encoding='utf8')
    assert 'private' not in text and json.loads(text)['messages'][1]['content'] == '8 kg'
    with pytest.raises(FileExistsError):
        export(db, dest, approve)


def test_workbench_fresh_workspace(tmp_path, monkeypatch):
    from skills.research_workbench import research_workbench
    from skills.research_store import research_store
    monkeypatch.setenv('WORKSPACE_DIR', str(tmp_path))
    research_workbench('start', 'first', goal='test-goal', criteria='color', candidates_text='A')
    assert 'test-goal' in research_store('get', 'first')
    assert (tmp_path / 'research.sqlite3').exists()
