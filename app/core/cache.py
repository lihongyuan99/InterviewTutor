import hashlib
import json
from threading import RLock
from time import monotonic
from typing import Any, Optional

from cachetools import TTLCache as BoundedTTLCache


class TTLCache:
    """Bounded, process-local TTL/LRU storage. cachetools needs external locking."""

    def __init__(self, ttl: int = 300, *, maxsize: int = 512, timer=monotonic):
        self.ttl = ttl
        self._data = BoundedTTLCache(maxsize=maxsize, ttl=ttl, timer=timer)
        self._lock = RLock()

    def get(self, key: str):
        with self._lock:
            entry = self._data.get(key)
            return entry[0] if entry is not None else None

    def set(self, key: str, value: Any, session_id: Optional[str] = None):
        # Store ownership with the value, so expiry/eviction can't leak session keys.
        with self._lock:
            self._data[key] = (value, session_id)

    def clear(self):
        with self._lock:
            self._data.clear()


class RetrievalCache(TTLCache):
    def make_key(self, query: str) -> str:
        return hashlib.md5(query.strip().encode("utf-8")).hexdigest()


class GenerationCache(TTLCache):
    def make_key(
        self,
        session_id: str,
        node: str,
        prompt: str,
        history_sig: str,
        tool_sig: str = "",
    ) -> str:
        payload = {
            "sid": session_id,
            "node": node,
            "prompt": prompt,
            "history": history_sig,
            "tool": tool_sig,
        }
        return hashlib.md5(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()

    def clear_session(self, session_id: str):
        if not session_id:
            return
        # Session resets are rare; scan the bounded cache rather than keeping
        # a second, potentially unbounded index in sync with TTL and LRU.
        with self._lock:
            for key in list(self._data):
                entry = self._data.get(key)
                if entry is not None and entry[1] == session_id:
                    self._data.pop(key, None)


retrieval_cache = RetrievalCache(ttl=180)
generation_cache = GenerationCache(ttl=300)
