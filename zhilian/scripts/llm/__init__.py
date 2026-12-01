"""统一 LLM 调用入口。"""
from .config import LLMConfig, ConfigError, resolve, describe, mask_key
from .client import chat, chat_json, extract_json, strip_fence, map_concurrent, Outcome, LLMError, check_config, resolve_llm_config
