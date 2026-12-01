from pathlib import Path
import json
import sys
import pytest
import requests
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from llm import client
from llm.config import LLMConfig


@pytest.mark.parametrize('raw,expected', [
    ('{"x":1}', {'x': 1}),
    ('```json\n{"名字":"中文"}\n```', {'名字': '中文'}),
    ('好的： {"x":"括号 } [ 与转义 \\\""} 完成', {'x': '括号 } [ 与转义 "'}),
    ('说明 [1,{"a":[2]}] 结束', [1, {'a': [2]}]),
    ('前缀 {错误} 然后 {"ok":true}', {'ok': True}),
    ('\ufeff{"a":0}', {'a': 0}),
])
def test_extract(raw, expected):
    assert client.extract_json(raw) == expected


def test_invalid():
    for value in ('不含 JSON', '{"bad":', None):
        with pytest.raises(client.LLMError):
            client.extract_json(value)


def test_json_correction(monkeypatch):
    calls = []
    outputs = iter(['错误原文', '```json\n{"ok":true}\n```'])
    def call(cfg, messages, **kwargs):
        calls.append([dict(m) for m in messages])
        return next(outputs)
    monkeypatch.setattr(client, '_call', call)
    assert client.chat_json('prompt', cfg=LLMConfig()) == {'ok': True}
    assert calls[1][-2] == {'role': 'assistant', 'content': '错误原文'}
    monkeypatch.setattr(client, '_call', lambda *a, **k: '仍不是JSON')
    with pytest.raises(client.LLMError, match='无法解析为合法 JSON') as error:
        client.chat_json('prompt')


@pytest.mark.parametrize('provider', ['openai', 'anthropic'])
def test_wire_usage_and_retry(monkeypatch, tmp_path, provider):
    calls = []
    body = {'content': [{'type': 'text', 'text': 'OK'}], 'usage': {'input_tokens': 2, 'output_tokens': 1}} if provider == 'anthropic' else {'choices': [{'message': {'content': 'OK'}}], 'usage': {'prompt_tokens': 2, 'completion_tokens': 1}}
    class Response:
        status_code = 200
        def json(self): return body
    def post(url, **kwargs):
        calls.append((url, kwargs))
        if len(calls) == 1:
            raise requests.Timeout('测试超时')
        return Response()
    monkeypatch.setattr(requests, 'post', post)
    monkeypatch.setattr(client.time, 'sleep', lambda _: None)
    monkeypatch.setenv('DSH_STATE_DIR', str(tmp_path / '全局'))
    cfg = LLMConfig(provider=provider, api_key='test', base_url='https://example.test/v1')
    assert client.chat('你好', system='系统', stage='parse', cfg=cfg, run_dir=tmp_path) == 'OK'
    assert len(calls) == 2
    payload = calls[-1][1]['json']
    if provider == 'anthropic':
        assert payload['system'] == '系统'
        assert calls[-1][1]['headers']['x-api-key'] == 'test'
        assert calls[-1][0].endswith('/v1/messages')
    else:
        assert payload['messages'][0]['role'] == 'system'
        assert calls[-1][1]['headers']['Authorization'] == 'Bearer test'
    for path in (tmp_path / '全局/llm_usage.jsonl', tmp_path / 'intermediate/llm_usage.jsonl'):
        record = json.loads(path.read_text(encoding='utf-8'))
        assert record['provider'] == provider and record['ok']
        assert record['prompt_tokens'] == 2 and record['completion_tokens'] == 1
        assert record['stage'] == 'parse' and record['elapsed_ms'] >= 0


def test_permanent_failure_logged(monkeypatch, tmp_path):
    calls = []
    class Response:
        status_code = 401
        text = 'unauthorized'
        headers = {}
    def post(*args, **kwargs):
        calls.append(1)
        return Response()
    monkeypatch.setattr(requests, 'post', post)
    monkeypatch.setenv('DSH_STATE_DIR', str(tmp_path))
    with pytest.raises(client.LLMError) as exc:
        client.chat('x', cfg=LLMConfig(api_key='test'))
    assert exc.value.status_code == 401 and len(calls) == 1
    assert not json.loads((tmp_path / 'llm_usage.jsonl').read_text(encoding='utf-8'))['ok']


def test_concurrent():
    def fn(item):
        if item == 2: raise ValueError('单条失败')
        return item * 3
    result = client.map_concurrent([1, 2, 3], fn, workers=2, quiet=True)
    assert [r.ok for r in result] == [True, False, True]
    assert result[2].value == 9 and '单条失败' in result[1].error
