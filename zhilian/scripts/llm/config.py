"""LLM 配置：命令行 > 环境变量 > 配置文件 > 默认值。"""
from dataclasses import dataclass, field, replace
import json
import os
from pathlib import Path
from urllib.parse import urlparse
from paths import CONFIG_DIR
from utils.log import write_json

CONFIG_PATH = str(Path(CONFIG_DIR) / 'llm_config.json')
_ENV = {
    'base_url': ('ZHAOPIN_LLM_BASE_URL', 'LLM_BASE_URL', 'OPENAI_BASE_URL', 'OPENAI_API_BASE', 'ANTHROPIC_BASE_URL'),
    'model': ('ZHAOPIN_LLM_MODEL', 'LLM_MODEL', 'OPENAI_MODEL', 'ANTHROPIC_MODEL'),
    'provider': ('ZHAOPIN_LLM_PROVIDER', 'LLM_PROTOCOL'),
    'timeout': ('ZHAOPIN_LLM_TIMEOUT', 'LLM_TIMEOUT'),
    'max_retries': ('ZHAOPIN_LLM_MAX_RETRIES', 'LLM_MAX_RETRIES'),
    'max_tokens': ('ZHAOPIN_LLM_MAX_TOKENS', 'LLM_MAX_TOKENS'),
    'temperature': ('ZHAOPIN_LLM_TEMPERATURE', 'LLM_TEMPERATURE'),
    'concurrency': ('ZHAOPIN_LLM_CONCURRENCY', 'LLM_CONCURRENCY'),
    'json_mode': ('ZHAOPIN_LLM_JSON_MODE', 'LLM_JSON_MODE'),
}


class ConfigError(Exception):
    pass


def detect_provider(base_url, model=''):
    url = base_url.lower()
    if 'deepseek' in url or 'deepseek' in model.lower():
        return 'deepseek'
    if 'anthropic' in url or url.rstrip('/').endswith('/messages'):
        return 'anthropic'
    if 'openai' in url or url.rstrip('/').endswith('/chat/completions'):
        return 'openai'
    return 'anthropic' if 'claude' in model.lower() else 'openai'


def chat_endpoint(base_url, protocol='openai'):
    base = base_url.strip().rstrip('/')
    parsed = urlparse(base)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ConfigError('base_url 必须为有效的 http/https URL')
    ending = '/messages' if protocol == 'anthropic' else '/chat/completions'
    if base.endswith(ending):
        return base
    if not parsed.path.strip('/'):
        base += '/v1'
    return base + ending


@dataclass
class LLMConfig:
    provider: str = 'openai'
    base_url: str = 'https://api.openai.com/v1'
    model: str = 'gpt-4o-mini'
    api_key: str = field(default='', repr=False)
    timeout: float = 120
    max_retries: int = 1
    max_tokens: int = 4096
    temperature: float = 0.3
    concurrency: int = 4
    json_mode: bool = False
    stages: dict = field(default_factory=dict)
    stage: str = ''
    source: dict = field(default_factory=dict)
    protocol: str = ''

    def __post_init__(self):
        self.provider = self.protocol or self.provider
        self.protocol = self.provider

    def require_key(self):
        if not self.api_key.strip():
            fallback = {'anthropic': 'ANTHROPIC_API_KEY', 'deepseek': 'DEEPSEEK_API_KEY'}.get(self.provider, 'OPENAI_API_KEY')
            raise ConfigError(f'缺少 API key：请设置环境变量 ZHAOPIN_LLM_API_KEY（或 {fallback}），或在配置文件设置 api_key，或传 --api-key。')
        return self

    def endpoint(self):
        return chat_endpoint(self.base_url, self.provider)

    def merged(self, **overrides):
        values = {k: v for k, v in overrides.items() if v is not None and k in self.__dataclass_fields__ and k not in ('source', 'stage')}
        if not values:
            return self
        if 'protocol' in values:
            values['provider'] = values.pop('protocol')
        if 'provider' not in values and ('base_url' in values or 'model' in values):
            values['provider'] = detect_provider(values.get('base_url', self.base_url), values.get('model', self.model))
        values['protocol'] = values.get('provider', self.provider)
        source = dict(self.source)
        source.update({k: 'call' for k in values})
        return replace(self, source=source, **values)


def user_config_path():
    base = Path(os.environ['APPDATA']) if os.name == 'nt' and os.environ.get('APPDATA') else Path.home() / '.config'
    return base / 'zhilian-auto-apply' / 'config.json'


def load_config(path):
    file = Path(path)
    if not file.exists():
        return {}
    try:
        data = json.loads(file.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ConfigError(f'无法读取配置 {file}: {exc}') from exc
    if not isinstance(data, dict):
        raise ConfigError('配置文件顶层必须为 JSON 对象')
    return data


def save_config(data, config_path=None):
    write_json(config_path or user_config_path(), data)


def _coerce(key, value):
    if key in ('max_retries', 'max_tokens', 'concurrency'):
        return int(value)
    if key in ('timeout', 'temperature'):
        return float(value)
    if key == 'json_mode':
        return value if isinstance(value, bool) else str(value).lower() in ('true', 'yes', '1', 'on')
    return value


def resolve(stage=None, config_path=None, env=None, warnings_out=None, **overrides):
    env = os.environ if env is None else env
    data = {}
    if config_path is None:
        env_path = (env.get('ZHAOPIN_LLM_CONFIG') or '').strip()
        if env_path:
            data.update(load_config(env_path))
        else:
            data.update(load_config(user_config_path()))
            data.update(load_config(CONFIG_PATH))
    else:
        data.update(load_config(config_path))
    stages = data.get('stages', {})
    values, sources = {}, {}
    allowed = set(LLMConfig.__dataclass_fields__) - {'source', 'stage'}

    def apply(layer, origin):
        for key, value in layer.items():
            if key == 'protocol':
                key = 'provider'
            if key not in allowed or value is None:
                continue
            try:
                values[key] = _coerce(key, value)
                sources[key] = origin
            except (ValueError, TypeError) as exc:
                raise ConfigError(f'{origin} 的 {key} 配置无效') from exc

    apply(data, 'file')
    if stage and isinstance(stages, dict):
        stage_values = stages.get(stage, {})
        if isinstance(stage_values, str):
            stage_values = {'model': stage_values}
        if isinstance(stage_values, dict):
            apply(stage_values, f'file:stages.{stage}')
    for key, names in _ENV.items():
        for name in names:
            if env.get(name, '').strip():
                apply({key: env[name]}, f'env:{name}')
                break
    apply({k: v for k, v in overrides.items() if v is not None and k != 'api_key'}, 'cli')
    hint_url = values.get('base_url', '')
    hint_model = values.get('model', '')
    provider = values.get('provider') or detect_provider(hint_url, hint_model)
    if not values.get('provider') and not hint_url and not hint_model and env.get('ANTHROPIC_API_KEY') and not env.get('OPENAI_API_KEY'):
        provider = 'anthropic'
    if provider not in ('openai', 'anthropic', 'deepseek'):
        raise ConfigError('provider/protocol 只能是 openai、anthropic 或 deepseek')
    values['provider'] = provider
    defaults = {
        'anthropic': ('https://api.anthropic.com', 'claude-sonnet-4-6'),
        'openai': ('', 'gpt-5.2'),
        'deepseek': ('https://api.deepseek.com/v1', 'deepseek-chat'),
    }
    default_url, default_model = defaults[provider]
    if 'base_url' not in values and default_url:
        values['base_url'] = default_url
    if 'model' not in values and default_model:
        values['model'] = default_model
    keys = ('ZHAOPIN_LLM_API_KEY', 'LLM_API_KEY') + {
        'anthropic': ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN'),
        'deepseek': ('DEEPSEEK_API_KEY',),
    }.get(provider, ('OPENAI_API_KEY',))
    for name in keys:
        if env.get(name, '').strip():
            apply({'api_key': env[name]}, f'env:{name}')
            break
    if overrides.get('api_key') is not None:
        apply({'api_key': overrides['api_key']}, 'cli')
    values.pop('protocol', None)
    cfg = LLMConfig(stage=stage or '', source=sources, **values)
    if cfg.timeout <= 0 or cfg.max_retries < 0 or cfg.max_tokens < 1 or cfg.concurrency < 1:
        raise ConfigError('timeout/max_tokens/concurrency 必须为正数，max_retries 不得为负数')
    return cfg


def resolve_llm_config(model=None, base_url=None, api_key=None, config_path=None):
    return resolve(model=model, base_url=base_url, api_key=api_key, config_path=config_path)


def mask_key(key):
    return '(未设置)' if not key else '***' if len(key) <= 8 else key[:3] + '...' + key[-4:]


def describe(cfg):
    fields = ('provider', 'base_url', 'model', 'api_key', 'timeout', 'max_retries', 'max_tokens')
    return '\n'.join(f'{key}: {mask_key(cfg.api_key) if key == "api_key" else getattr(cfg, key)} [来源: {cfg.source.get(key, "default/auto")}]' for key in fields)
