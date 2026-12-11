"""Versioned caching helpers and targeted invalidation for LibraryHub read-heavy views."""

from django.core.cache import cache

CACHE_GEN_KEY = 'lib:cache_gen'
DEFAULT_CACHE_TIMEOUT = 300  # 5 minutes


def get_cache_generation() -> int:
    """Return the active cache generation counter, initializing it if missing."""
    gen = cache.get(CACHE_GEN_KEY)
    if gen is None:
        cache.add(CACHE_GEN_KEY, 1, timeout=None)
        gen = cache.get(CACHE_GEN_KEY, 1)
    return int(gen)


def make_versioned_key(name: str) -> str:
    """Build a generation-scoped cache key safe for LocMemCache and Redis."""
    return f'lib:v{get_cache_generation()}:{name}'


def get_or_set_library_cache(name: str, builder, timeout: int = DEFAULT_CACHE_TIMEOUT):
    """Fetch a value by versioned key or compute, cache, and return it."""
    key = make_versioned_key(name)
    value = cache.get(key)
    if value is not None:
        return value
    value = builder()
    cache.set(key, value, timeout=timeout)
    return value


def invalidate_library_caches(*args, **kwargs) -> None:
    """Invalidate dashboard stats, category lists, charts, and popular shelves in O(1)."""
    try:
        cache.incr(CACHE_GEN_KEY)
    except ValueError:
        cache.set(CACHE_GEN_KEY, get_cache_generation() + 1, timeout=None)
