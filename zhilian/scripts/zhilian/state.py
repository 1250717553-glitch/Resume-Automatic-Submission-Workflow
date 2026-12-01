"""可恢复的去重状态；坏文件按空状态处理。"""
import json
import os
from pathlib import Path
import tempfile


class CrawlState:
    def __init__(self, path):
        self.path = Path(path)
        self.seen_keys: set[str] = set()
        self.page_hashes: dict[str, list[str]] = {}
        self.seen_pages: set[str] = set()
        self.load()

    def load(self):
        self.seen_keys, self.page_hashes, self.seen_pages = set(), {}, set()
        try:
            value = json.loads(self.path.read_text(encoding='utf-8'))
            if not isinstance(value, dict):
                return self
            self.seen_keys = {k for k in value.get('seen_keys', []) if isinstance(k, str)}
            self.seen_pages = {k for k in value.get('seen_pages', []) if isinstance(k, str)}
            pages = value.get('page_hashes', {})
            if isinstance(pages, dict):
                self.page_hashes = {str(k): [x for x in v if isinstance(x, str)]
                                    for k, v in pages.items() if isinstance(v, list)}
        except (OSError, ValueError, TypeError):
            pass
        return self

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {'seen_keys': sorted(self.seen_keys),
                   'page_hashes': self.page_hashes, 'seen_pages': sorted(self.seen_pages)}
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8',
                                             dir=self.path.parent, delete=False) as handle:
                temporary = handle.name
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)

    def mark_seen(self, key):
        if key:
            self.seen_keys.add(key)

    def is_seen(self, key):
        return bool(key) and key in self.seen_keys
