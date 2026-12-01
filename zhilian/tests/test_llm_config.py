from pathlib import Path
import json
import sys
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from llm.config import resolve, ConfigError, LLMConfig, mask_key, describe, chat_endpoint
from llm.client import check_config


def test_priority(tmp_path):
    file = tmp_path / '配置.json'
    file.write_text(json.dumps({'model': 'file', 'api_key': 'file-key', 'stages': {'deep': {'model': 'stage'}}}), encoding='utf-8')
    assert resolve('deep', str(file), env={}).model == 'stage'
    env = {'ZHAOPIN_LLM_MODEL': 'env', 'ZHAOPIN_LLM_API_KEY': 'env-key'}
    cfg = resolve('deep', str(file), env=env, model='cli')
    assert cfg.model == 'cli' and cfg.api_key == 'env-key'
    assert cfg.source['model'] == 'cli'
    assert resolve(config_path=str(file), env=env, api_key='cli-key').api_key == 'cli-key'


def test_provider_keys(tmp_path):
    file = str(tmp_path / 'missing')
    cfg = resolve(config_path=file, env={'ANTHROPIC_BASE_URL': 'https://api.anthropic.com', 'ANTHROPIC_API_KEY': 'secret', 'OPENAI_API_KEY': 'other'})
    assert cfg.provider == 'anthropic' and cfg.api_key == 'secret'
    assert cfg.endpoint() == 'https://api.anthropic.com/v1/messages'
    cfg = resolve(config_path=file, env={'ZHAOPIN_LLM_MODEL': 'claude-test', 'ZHAOPIN_LLM_BASE_URL': 'https://proxy.example/v1'})
    assert cfg.provider == 'anthropic'
    assert resolve(config_path=file, env={'ZHAOPIN_LLM_MODEL': 'claude-test'}).provider == 'anthropic'
    assert resolve(config_path=file, env={'ANTHROPIC_API_KEY': 'only-key'}).provider == 'anthropic'
    assert chat_endpoint('https://proxy.example/api/v3') == 'https://proxy.example/api/v3/chat/completions'


def test_no_call_missing_key(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('预检不得联网')
    monkeypatch.setattr('requests.post', forbidden)
    result = check_config(LLMConfig(), make_call=False)
    assert not result['ok'] and 'ZHAOPIN_LLM_API_KEY' in result['message'] and 'OPENAI_API_KEY' in result['message']
    assert check_config(LLMConfig(api_key='secret'), make_call=False)['ok']
    assert 'secret' not in describe(LLMConfig(api_key='secret'))
    assert mask_key('tiny') == '***'


def test_bad_file(tmp_path):
    file = tmp_path / 'bad.json'
    file.write_text('[]', encoding='utf-8')
    with pytest.raises(ConfigError):
        resolve(config_path=str(file), env={})
    with pytest.raises(ConfigError):
        resolve(config_path=str(tmp_path / 'none'), env={'ZHAOPIN_LLM_TIMEOUT': '-1'})


def test_redact_url_hides_userinfo_and_query_secrets():
    from llm.client import redact_url
    hidden = redact_url('https://user:pass@api.example.com/v1?api_key=SECRET&foo=1')
    assert 'SECRET' not in hidden
    assert 'pass' not in hidden
    assert 'api.example.com' in hidden and 'foo=1' in hidden
    assert redact_url('') == ''
