import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from talaria import web
from talaria.agent import Agent
from talaria.providers.base import ProviderResponse, ToolCall, ToolSpec
from talaria.skill_router import route
from talaria.tools.errbook import make_errbook_tools, errbook_lookup
from tests.conftest import ScriptedProvider
from tests.test_web import make_config


def test_router():
    tools = [ToolSpec(name, '', {}, str) for name in ('run_shell','xlsx_read','pdf_info','pdf_merge','current_time')]
    assert [t.name for t in route('Объедини PDF', tools, 2)] == ['pdf_info','pdf_merge']
    assert route('Вызови pdf_merge', tools, 1)[0].name == 'pdf_merge'
    assert route('Сколько времени?', tools, 1)[0].name == 'current_time'
    assert route('продолжай', tools, 2) is tools
    assert route('excel', tools, 0) is tools


def test_retry_review(tmp_path):
    replies = iter(['Error: missing workbook dependency', 'done'])
    tools = make_errbook_tools(str(tmp_path)) + [ToolSpec('read', '', {}, lambda: next(replies))]
    provider = ScriptedProvider([ProviderResponse('', [ToolCall(i, 'read', {})]) for i in ('a','b')]
                                + [ProviderResponse('ok')])
    events = []
    Agent(provider, tools, recall_tool_errors=True, tool_limit=1).run('read', on_event=lambda k,v: events.append((k,v)))
    assert len(provider.calls[0]['tools']) == 1 and len(provider.calls[1]['tools']) == len(tools)
    assert [e['tool'] for k,e in events if k == 'review_retry'] == ['read']
    assert errbook_lookup(str(tmp_path), 'missing workbook dependency').startswith('NO MATCH')


def test_studio_roundtrip(tmp_path, monkeypatch):
    requests = []
    class Studio(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != '/v1/models' or self.headers.get('Authorization') != 'Bearer test-key':
                return self.send_error(401)
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"object":"list","data":[{"id":"local-gguf","loaded":true}]}')

        def do_POST(self):
            requests.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream')
            self.end_headers()
            self.wfile.write(b'data: {"choices":[{"index":0,"delta":{"content":"hello"}}]}\n\n'
                             b'data: {"choices":[],"usage":{"prompt_tokens":42,"completion_tokens":3}}\n\n'
                             b'data: [DONE]\n\n')

    with HTTPServer(('127.0.0.1',0), Studio) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            cfg = make_config(tmp_path, provider='unsloth', unsloth_api_key='test-key',
                              unsloth_base_url=f'http://127.0.0.1:{server.server_port}',
                              recall_tool_errors=True, unsloth_context_tokens=8192)
            monkeypatch.setattr(web,'start_cron_scheduler',lambda *a: None)
            client = web.create_app(cfg).test_client()
            assert b'probe-studio' in client.get('/').data
            assert client.post('/api/chat',json=dict(message='x',model='unknown')).status_code == 400
            res = client.get('/api/unsloth/models')
            assert res.json['models'] == [{'id':'local-gguf','loaded':True}]
            assert not requests and b'test-key' not in res.data
            res = client.post('/api/chat/stream',json=dict(message='git_status',model='local-gguf'))
            events = [json.loads(line) for line in res.data.splitlines()]
            metrics = next(e for e in events if e['type']=='performance')
            assert metrics['input']==42 and metrics['capacity']==8192 and metrics['tools'] < metrics['total']
            assert requests[0][0]=='/v1/chat/completions' and requests[0][1]['model']=='local-gguf'
            assert client.post('/api/lessons',json=dict(error='missing workbook dependency',solution='check openpyxl')).status_code == 200
            assert 'openpyxl' in errbook_lookup(cfg.workspace_dir,'missing workbook dependency')
            cfg.unsloth_api_key='bad'
            assert client.get('/api/unsloth/models').status_code == 502
        finally:
            server.shutdown()
