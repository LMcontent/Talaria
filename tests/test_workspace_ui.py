import io
import json
from pathlib import Path

from tests.test_web import app_factory
from talaria.providers import ToolCall, ProviderResponse


def test_files(app_factory):
    client,cfg,_=app_factory([])
    def upload(name):
        return client.post('/api/files',data={'file':(io.BytesIO(b'%PDF-1.5'),name)},headers={'X-Talaria':'studio'})
    assert upload('no.exe').status_code==400
    path=upload('../sample.pdf').json['path']
    assert path.startswith('uploads/') and '..' not in path
    assert client.get('/api/files/open',query_string={'path':path}).mimetype=='application/pdf'
    for bad in ['../README.md','.studio.json','chats/index.json']:
        assert client.get('/api/files/open',query_string={'path':bad}).status_code==404


def test_notes_research_and_schedule(app_factory):
    c,_,_=app_factory([])
    note=c.post('/api/knowledge',json={'text':'one'}).json['notes'][0]
    assert c.post('/api/knowledge',json={'index':0,'text':'two','previous':note}).status_code==200
    assert c.post('/api/knowledge',json={'index':0,'delete':True,'previous':note}).status_code==409
    result=c.post('/api/research',json={'goal':'Compare','items':'A;B','criteria':'size;price'})
    assert len(result.json['sessions'][0]['items'])==2
    assert c.post('/api/automation',json={'action':'add','schedule':'bad','prompt':'x'}).status_code==400
    for data in [dict(action='add',schedule='1 2 * * *',prompt='a'),dict(action='edit',id=1,schedule='0 4 * * 0',prompt='b'),dict(action='toggle',id=1,enabled=False)]:
        assert c.post('/api/automation',json=data).status_code==200
    job=c.get('/api/cron').json['jobs'][0]
    assert job['prompt']=='b' and not job['enabled']
    assert c.post('/api/automation',json=dict(action='remove',id=1)).status_code==200


def test_branch_original_untouched(app_factory):
    c,_,_=app_factory([ProviderResponse('first'),ProviderResponse('second')])
    for t in ['a','b']:
        c.post('/api/chat',json=dict(message=t))
    chat=c.get('/api/chats').json['active_id']
    assert c.post('/api/branch',json=dict(chat=chat,turn=1,text='b',edit=True)).status_code==200
    assert len(c.get('/api/history').json['turns'])==2
    c.post('/api/chats/switch',json={'id':chat})
    assert len(c.get('/api/history').json['turns'])==4


def test_studio_settings(app_factory):
    c,cfg,p=app_factory([ProviderResponse('ok')])
    assert c.post('/api/studio/settings',json=dict(max_turns=-1)).status_code==400
    assert c.post('/api/studio/settings',json=dict(disabled=['run_python'])).status_code==200
    c.post('/api/chat',json={'message':'test'})
    assert 'run_python' not in [t.name for t in p.calls[-1]['tools']]
    data=dict(provider='unsloth',url='http://localhost:8888',key='test-private',model='temporary')
    assert c.post('/api/connection',json=data).status_code==200
    assert c.post('/api/studio/settings',json={'max_turns':3}).status_code==200
    assert 'test-private' not in c.get('/api/studio').text
    prefs=(Path(cfg.workspace_dir)/'.studio.json').read_text()
    assert 'test-private' not in prefs and 'temporary' not in prefs
    assert c.post('/api/connection',json=dict(provider='unsloth',reset=True)).status_code==200
    assert 'unsloth' not in c.get('/api/studio').json['models']


def test_review_gate(app_factory):
    c,_,p=app_factory([ProviderResponse('',[ToolCall('1','run_python',{'code':'print(1)'})]),ProviderResponse('done')],confirm_code_exec=True)
    res=c.post('/api/chat/stream',json={'message':'test'},headers={'X-Talaria':'studio'},buffered=False)
    for chunk in res.response:
        event=json.loads(chunk)
        if event['type']=='approval':
            assert event['detail']=='print(1)'
            answer=dict(id=event['id'],answer='n')
            assert c.post('/api/decision',json=answer).status_code==200
            assert c.post('/api/decision',json=answer).status_code==409
    assert 'declined' in p.calls[-1]['history'][-1]['content']


def test_dataset(app_factory):
    c,_,_=app_factory([])
    assert c.post('/api/dataset',json={'prompt':'test','chosen':'good','rejected':'bad'}).status_code==200
    assert json.loads(c.get('/api/dataset/pairs.jsonl').data)['chosen']=='good'
    assert c.get('/api/dataset/experience.sqlite3').status_code==404
