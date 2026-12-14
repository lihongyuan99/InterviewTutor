"""Process-local bounded caches, expiry and per-session invalidation."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app.core.cache import GenerationCache, RetrievalCache


def test_monotonic_ttl_and_lru_do_not_extend_expiration():
    now = [0]
    cache = RetrievalCache(ttl=10, maxsize=2, timer=lambda: now[0])
    key = cache.make_key("  RAG ")
    assert key == cache.make_key("RAG")
    cache.set(key, "")
    now[0] = 1
    cache.set("second", 2)
    assert cache.get(key) == ""
    cache.set("third", 3)
    assert cache.get("second") is None
    now[0] = 10
    assert cache.get(key) is None
    assert cache.get("third") == 3
    cache.clear()
    assert cache.get("third") is None


def test_generation_cache_expiry_eviction_and_reassignment():
    now = [0]
    cache = GenerationCache(ttl=5, maxsize=3, timer=lambda: now[0])
    key = cache.make_key("a", "n", "p", "h")
    assert key != cache.make_key("b", "n", "p", "h")
    for i in range(100):
        cache.set(str(i), i, session_id=str(i))
    assert len(cache._data) == 3
    cache.set(key, "old", session_id="a")
    now[0] = 1
    cache.set(key, "new", session_id="b")
    cache.set("other", False, session_id="a")
    cache.set("anonymous", "no owner")
    cache.clear_session("a")
    cache.clear_session("")
    assert cache.get(key) == "new"
    assert cache.get("other") is None
    assert cache.get("anonymous") == "no owner"
    assert GenerationCache().get(key) is None
    now[0] = 6
    assert cache.get(key) is None
    cache.set(key, "fresh", session_id="a")
    cache.clear_session("b")
    assert cache.get(key) == "fresh"
    cache.clear()
    assert cache.get(key) is None


def test_generation_cache_concurrent_session_reset():
    cache = GenerationCache(maxsize=64)
    cache.set("keep", "unchanged", session_id="other")
    ready = Barrier(4)

    def worker(n):
        sid = str(n)
        ready.wait(timeout=5)
        for i in range(50):
            key = f"{sid}:{i}"
            cache.set(key, i, session_id=sid)
            assert cache.get(key) == i
            cache.clear_session(sid)
            assert cache.get(key) is None

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(worker, range(4)))
    assert cache.get("keep") == "unchanged"
