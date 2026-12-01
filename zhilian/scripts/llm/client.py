"""基于 requests 的双协议 LLM 客户端。"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import random
import re
import threading
import time
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone

import requests
from paths import RUNS_DIR, llm_usage_path
from .config import ConfigError, LLMConfig, resolve, resolve_llm_config

_LOCK = threading.Lock()
_RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}


class LLMError(Exception):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


def strip_fence(text):
    value = text.strip().lstrip('\ufeff')
    match = re.fullmatch(r'```[^\n`]*\n(.*?)\n?```\s*', value, re.S)
    return match.group(1).strip() if match else value


def extract_json(text):
    if not isinstance(text, str):
        raise LLMError('模型没有返回文本')
    raw = text.strip().lstrip('\ufeff')
    for candidate in (raw, strip_fence(raw)):
        try:
            return json.loads(candidate)
        except ValueError:
            pass
    # raw_decode 正确识别引号与转义，不会把字符串里的括号当边界。
    decoder = json.JSONDecoder()
    for match in re.finditer(r'[\[{]', raw):
        try:
            value, _ = decoder.raw_decode(raw, match.start())
            return value
        except ValueError:
            pass
    raise LLMError(f'输出无法解析为 JSON（前 300 字）：{raw[:300]}')


def _messages(prompt, system, messages):
    result = [dict(m) for m in messages] if messages is not None else [{'role': 'user', 'content': prompt}]
    if system:
        result.insert(0, {'role': 'system', 'content': system})
    return result


_SECRET_KEYS = ('key', 'token', 'secret', 'password', 'passwd', 'authorization', 'signature')


def redact_url(url: str) -> str:
    """日志/异常里的 URL 去掉 userinfo 与敏感 query 值，避免密钥落盘。"""
    if not url:
        return ''
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    parts = urlsplit(str(url))
    netloc = parts.netloc
    if '@' in netloc:
        netloc = netloc.rsplit('@', 1)[1]
    query = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lowered = key.lower()
        query.append((key, '***' if any(word in lowered for word in _SECRET_KEYS) else value))
    return urlunsplit((parts.scheme, netloc, parts.path, urlencode(query), ''))


def redact_headers(headers) -> dict:
    hidden = {'authorization', 'x-api-key', 'api-key', 'cookie', 'proxy-authorization'}
    return {key: ('***' if str(key).lower() in hidden else value) for key, value in (headers or {}).items()}


def _record(run_dir, record):
    targets = [Path(os.environ.get('DSH_STATE_DIR') or Path(RUNS_DIR) / '.state') / 'llm_usage.jsonl']
    if run_dir:
        targets.append(Path(llm_usage_path(run_dir)))
    for path in set(targets):
        try:
            with _LOCK:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(record, ensure_ascii=False) + '\n')
        except (OSError, ValueError, TypeError):
            logging.getLogger(__name__).warning('无法写入 LLM 用量记录')


def _retry_delay(attempt, retry_after=None):
    if retry_after:
        try:
            return min(30, max(0, float(retry_after)))
        except ValueError:
            try:
                return min(30, max(0, (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds()))
            except (ValueError, TypeError, OverflowError):
                pass
    return min(30, 2 ** attempt + random.random())


def _call(cfg, messages, *, stage, run_dir, max_tokens, want_json=False):
    started = time.perf_counter()
    record = dict(provider=cfg.provider, model=cfg.model, stage=stage, prompt_tokens=0, completion_tokens=0, elapsed_ms=0, ok=False)
    try:
        cfg.require_key()
        endpoint = cfg.endpoint()
        payload = {'model': cfg.model, 'max_tokens': max_tokens or cfg.max_tokens, 'temperature': cfg.temperature}
        if cfg.provider == 'anthropic':
            headers = {'x-api-key': cfg.api_key, 'anthropic-version': '2023-06-01', 'Content-Type': 'application/json'}
            system = '\n\n'.join(str(m['content']) for m in messages if m['role'] == 'system')
            payload['messages'] = [m for m in messages if m['role'] != 'system']
            if system:
                payload['system'] = system
        else:
            headers = {'Authorization': f'Bearer {cfg.api_key}', 'Content-Type': 'application/json'}
            payload['messages'] = messages
            if want_json and cfg.json_mode:
                payload['response_format'] = {'type': 'json_object'}
        for attempt in range(cfg.max_retries + 1):
            retry_after = None
            try:
                response = requests.post(endpoint, headers=headers, json=payload, timeout=cfg.timeout)
                if response.status_code >= 400:
                    if response.status_code in _RETRY_STATUS:
                        retry_after = response.headers.get('Retry-After')
                        raise requests.ConnectionError(f'HTTP {response.status_code}: {response.text[:300]}')
                    raise LLMError(f'HTTP {response.status_code}: {response.text[:300]}', response.status_code)
                try:
                    body = response.json()
                    usage = body.get('usage') or {}
                    record['prompt_tokens'] = usage.get('input_tokens' if cfg.provider == 'anthropic' else 'prompt_tokens', 0)
                    record['completion_tokens'] = usage.get('output_tokens' if cfg.provider == 'anthropic' else 'completion_tokens', 0)
                    if cfg.provider == 'anthropic':
                        content = ''.join(block.get('text', '') for block in body['content'] if block.get('type') == 'text')
                    else:
                        content = body['choices'][0]['message']['content']
                    if not isinstance(content, str) or not content.strip():
                        raise ValueError('模型返回空正文')
                except (KeyError, IndexError, TypeError, ValueError) as exc:
                    raise LLMError(f'LLM 响应结构无效：{str(exc)[:200]}') from exc
                record['ok'] = True
                return content
            except (requests.Timeout, requests.ConnectionError) as exc:
                if attempt >= cfg.max_retries:
                    raise LLMError(f'重试 {attempt} 次后请求失败（{redact_url(endpoint)}）：{str(exc)[:300]}') from exc
                time.sleep(_retry_delay(attempt, retry_after))
            except requests.RequestException as exc:
                raise LLMError(f'请求失败（{redact_url(endpoint)}）：{str(exc)[:300]}') from exc
    except ConfigError as exc:
        raise LLMError(str(exc)) from exc
    finally:
        record['elapsed_ms'] = round((time.perf_counter() - started) * 1000)
        _record(run_dir, record)


def chat(prompt='', *, system=None, messages=None, stage=None, run_dir=None, cfg=None, max_tokens=None, **overrides):
    config = (cfg or resolve(stage=stage)).merged(**overrides)
    return _call(config, _messages(prompt, system, messages), stage=stage or config.stage or 'chat', run_dir=run_dir, max_tokens=max_tokens)


def chat_json(prompt='', *, system=None, messages=None, stage=None, run_dir=None, cfg=None, max_tokens=None, schema_hint=None, max_retries=1, **overrides):
    if max_retries < 0:
        raise ValueError('max_retries 不得为负数')
    config = (cfg or resolve(stage=stage)).merged(**overrides)
    conversation = _messages(prompt, system, messages)
    if schema_hint:
        conversation.append({'role': 'user', 'content': f'请只返回符合此结构的 JSON：{schema_hint}'})
    for attempt in range(max_retries + 1):
        raw = _call(config, conversation, stage=stage or config.stage or 'chat_json', run_dir=run_dir, max_tokens=max_tokens, want_json=True)
        try:
            return extract_json(raw)
        except LLMError as exc:
            if attempt == max_retries:
                raise LLMError(f'无法取得合法 JSON，最后原文（截断）：{raw[:500]}') from exc
            conversation.extend([{'role': 'assistant', 'content': raw[:8000]}, {'role': 'user', 'content': '上面的输出无法解析，请修正为合法 JSON，只输出 JSON 本身，不加解释或代码围栏。'}])


@dataclass
class Outcome:
    index: int
    item: object
    ok: bool
    value: object = None
    error: str = ''


def map_concurrent(items, fn, *, workers=4, label=None, quiet=False):
    values = list(items)
    def run(pair):
        index, item = pair
        try:
            return Outcome(index, item, True, fn(item))
        except Exception as exc:
            message = f'{type(exc).__name__}: {exc}'
            logging.getLogger(__name__).error('%s: %s', label(item, index) if callable(label) else f'#{index + 1}', message)
            return Outcome(index, item, False, error=message)
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return list(pool.map(run, enumerate(values)))


def check_config(cfg, *, make_call=False):
    try:
        cfg.require_key()
        cfg.endpoint()
        if not cfg.model.strip():
            raise ConfigError('缺少模型，请设置 ZHAOPIN_LLM_MODEL')
    except ConfigError as exc:
        return {'ok': False, 'message': str(exc), 'kind': 'config'}
    if make_call:
        try:
            chat('请只回复 OK', cfg=cfg, max_tokens=16, stage='check')
        except LLMError as exc:
            return {'ok': False, 'message': str(exc), 'kind': 'call'}
    return {'ok': True, 'message': '配置完整' + ('，调用成功' if make_call else '（未联网）')}
