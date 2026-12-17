"""Redis-backed turn locks, idempotency cache and materialised-view cache.

Design goals:
* Real Redis (``redis.asyncio``) when ``REDIS_URL`` points at a server.
* A clean, dependency-free in-memory implementation when the URL is empty,
  ``memory://``, or Redis is unreachable.
* Redis failures NEVER crash a turn: the cache logs a warning and degrades to
  memory for the rest of the process lifetime.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any

try:  # import lazily-compatible so unit tests can run without a redis server
    import redis.asyncio as redis_async
    from redis.exceptions import RedisError
except Exception:  # pragma: no cover - redis is a hard dependency in pyproject
    redis_async = None  # type: ignore[assignment]
    RedisError = Exception  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)

LOCK_PREFIX = "ml:lock:"
VIEW_PREFIX = "ml:view:"
IDEM_PREFIX = "ml:idem:"
STREAM_PREFIX = "ml:stream:"
VIEW_TTL_SECONDS = 1800
IDEMPOTENCY_TTL_SECONDS = 3600
DEFAULT_LOCK_TTL_MS = 45000
STREAM_MAXLEN = 500

# Compare-and-delete so a process can never release another holder's lease.
_UNLOCK_LUA = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


def _lock_key(session_id: str) -> str:
    return f"{LOCK_PREFIX}{session_id}"


def _view_key(session_id: str) -> str:
    return f"{VIEW_PREFIX}{session_id}"


def _idem_key(session_id: str, client_request_id: str) -> str:
    return f"{IDEM_PREFIX}{session_id}:{client_request_id}"


def _stream_key(session_id: str) -> str:
    return f"{STREAM_PREFIX}{session_id}"


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _loads(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw


class Cache:
    """Unified Redis / memory cache with token-checked distributed locks."""

    def __init__(self, redis_url: str = ""):
        self.redis_url = (redis_url or "").strip()
        self.backend = "memory"
        self._redis = None
        self._init_attempted = False
        # key -> (expires_at monotonic seconds | None, serialized JSON value)
        self._memory: dict[str, tuple[float | None, str]] = {}
        # session_id -> bounded list of (monotonic stream id, serialized frame)
        self._memory_streams: dict[str, list[tuple[str, str]]] = {}
        self._stream_seq = 0

    # -------------------------------------------------------------- lifecycle
    @property
    def wants_redis(self) -> bool:
        return bool(self.redis_url) and not self.redis_url.startswith("memory://")

    @property
    def is_redis(self) -> bool:
        return self.backend == "redis"

    async def init(self) -> bool:
        """Try to connect to Redis; fall back to memory without raising."""

        if self._init_attempted:
            return self.is_redis
        self._init_attempted = True
        if not self.wants_redis or redis_async is None:
            self.backend = "memory"
            logger.info("Cache using in-memory fallback (Redis not configured)")
            return False
        try:
            client = redis_async.from_url(
                self.redis_url,
                decode_responses=True,
                socket_connect_timeout=2,
                socket_timeout=2,
                health_check_interval=30,
            )
            await client.ping()
        except Exception as exc:  # noqa: BLE001 - never crash the app
            logger.warning(
                "Redis unavailable (%s); using in-memory cache fallback",
                type(exc).__name__,
            )
            self.backend = "memory"
            self._redis = None
            return False
        self._redis = client
        self.backend = "redis"
        logger.info("Cache connected to Redis")
        return True

    async def close(self) -> None:
        client = self._redis
        self._redis = None
        if client is not None:
            try:
                await client.aclose()
            except Exception:  # pragma: no cover - best effort
                logger.debug("Error closing Redis client", exc_info=True)
        self.backend = "memory"

    async def _ensure_init(self) -> None:
        if not self._init_attempted:
            await self.init()

    def _degrade(self, exc: Exception) -> None:
        if self.is_redis:
            logger.warning(
                "Redis operation failed (%s); degrading to in-memory cache",
                type(exc).__name__,
            )
        self.backend = "memory"
        self._redis = None

    # ------------------------------------------------------------ memory store
    def _mem_get_raw(self, key: str) -> Any:
        entry = self._memory.get(key)
        if entry is None:
            return None
        expires_at, serialized = entry
        if expires_at is not None and expires_at <= time.monotonic():
            self._memory.pop(key, None)
            return None
        return _loads(serialized)

    def _mem_set_raw(self, key: str, value: Any, ttl_seconds: float | None) -> bool:
        expires_at = time.monotonic() + float(ttl_seconds) if ttl_seconds else None
        self._memory[key] = (expires_at, _dumps(value))
        return True

    def _mem_delete_raw(self, key: str) -> bool:
        return self._memory.pop(key, None) is not None

    # --------------------------------------------------------------- primitives
    async def get_json(self, key: str) -> Any:
        await self._ensure_init()
        if self.is_redis and self._redis is not None:
            try:
                raw = await self._redis.get(key)
                return _loads(raw)
            except Exception as exc:  # noqa: BLE001
                self._degrade(exc)
        return self._mem_get_raw(key)

    async def set_json(self, key: str, value: Any, ttl_seconds: int | None = None) -> bool:
        await self._ensure_init()
        if self.is_redis and self._redis is not None:
            try:
                payload = _dumps(value)
                if ttl_seconds:
                    await self._redis.set(key, payload, ex=int(ttl_seconds))
                else:
                    await self._redis.set(key, payload)
                return True
            except Exception as exc:  # noqa: BLE001
                self._degrade(exc)
        return self._mem_set_raw(key, value, ttl_seconds)

    async def delete(self, key: str) -> bool:
        await self._ensure_init()
        if self.is_redis and self._redis is not None:
            try:
                deleted = await self._redis.delete(key)
                return bool(deleted)
            except Exception as exc:  # noqa: BLE001
                self._degrade(exc)
        return self._mem_delete_raw(key)

    # -------------------------------------------------------------------- locks
    async def acquire_lock(self, session_id: str, ttl_ms: int = DEFAULT_LOCK_TTL_MS) -> str | None:
        """Acquire ``ml:lock:{session_id}``; returns the fencing token or None."""

        await self._ensure_init()
        key = _lock_key(session_id)
        token = uuid.uuid4().hex
        try:
            ttl = max(1, int(ttl_ms))
        except (TypeError, ValueError):
            ttl = DEFAULT_LOCK_TTL_MS
        if self.is_redis and self._redis is not None:
            try:
                acquired = await self._redis.set(key, token, nx=True, px=ttl)
                if acquired:
                    # Mirror for emergency fallback release after a redis outage.
                    self._mem_set_raw(key, token, ttl / 1000.0)
                    return token
                return None
            except Exception as exc:  # noqa: BLE001
                self._degrade(exc)
        existing = self._mem_get_raw(key)
        if existing is not None:
            return None
        self._mem_set_raw(key, token, ttl / 1000.0)
        return token

    async def release_lock(self, session_id: str, token: str) -> bool:
        """Release only when the caller still owns the lease."""

        await self._ensure_init()
        if not token:
            return False
        key = _lock_key(session_id)
        if self.is_redis and self._redis is not None:
            try:
                released = await self._redis.eval(_UNLOCK_LUA, 1, key, token)
                if int(released or 0) == 1:
                    self._mem_delete_raw(key)
                    return True
                return False
            except Exception as exc:  # noqa: BLE001
                self._degrade(exc)
        current = self._mem_get_raw(key)
        if current is not None and current == token:
            self._mem_delete_raw(key)
            return True
        return False

    # -------------------------------------------------------------- idempotency
    async def get_idempotent(self, session_id: str, request_id: str) -> dict | None:
        value = await self.get_json(_idem_key(session_id, request_id))
        return value if isinstance(value, dict) else None

    async def set_idempotent(self, session_id: str, request_id: str, response: dict) -> bool:
        return await self.set_json(
            _idem_key(session_id, request_id), response, IDEMPOTENCY_TTL_SECONDS
        )

    # ------------------------------------------------------------- session view
    async def get_view(self, session_id: str) -> dict | None:
        value = await self.get_json(_view_key(session_id))
        return value if isinstance(value, dict) else None

    async def set_view(self, session_id: str, view: dict) -> bool:
        return await self.set_json(_view_key(session_id), view, VIEW_TTL_SECONDS)

    async def delete_view(self, session_id: str) -> bool:
        return await self.delete(_view_key(session_id))

    # ------------------------------------------------------------- SSE stream
    async def append_stream_frame(self, session_id: str, frame: dict) -> str | None:
        """Append one SSE frame to ``ml:stream:{session_id}`` (MAXLEN ~500).

        Returns the monotonic Redis-style entry ID. The in-memory fallback uses
        the same ``<milliseconds>-<sequence>`` shape so reconnect cursors remain
        comparable in both modes.
        """

        await self._ensure_init()
        if not session_id:
            return None
        payload = _dumps(frame)
        if self.is_redis and self._redis is not None:
            try:
                entry_id = await self._redis.xadd(
                    _stream_key(session_id),
                    {"frame": payload},
                    maxlen=STREAM_MAXLEN,
                    approximate=True,
                )
                return str(entry_id)
            except Exception as exc:  # noqa: BLE001
                self._degrade(exc)
        self._stream_seq += 1
        entry_id = f"{int(time.time() * 1000)}-{self._stream_seq}"
        stream = self._memory_streams.setdefault(session_id, [])
        stream.append((entry_id, payload))
        if len(stream) > STREAM_MAXLEN:
            del stream[: len(stream) - STREAM_MAXLEN]
        return entry_id

    async def read_stream_frames(
        self, session_id: str, after_id: str = "0-0", count: int = STREAM_MAXLEN
    ) -> list[dict]:
        """Read frames newer than ``after_id`` for clean SSE reconnect replay."""

        await self._ensure_init()
        if not session_id:
            return []
        limit = max(1, min(int(count or STREAM_MAXLEN), STREAM_MAXLEN))
        if self.is_redis and self._redis is not None:
            try:
                rows = await self._redis.xread(
                    {_stream_key(session_id): after_id or "0-0"}, count=limit
                )
                frames: list[dict] = []
                for _, entries in rows or []:
                    for entry_id, fields in entries or []:
                        raw = fields.get("frame") if isinstance(fields, dict) else None
                        data = _loads(raw)
                        if isinstance(data, dict):
                            frames.append({"id": str(entry_id), **data})
                return frames
            except Exception as exc:  # noqa: BLE001
                self._degrade(exc)
        stream = self._memory_streams.get(session_id, [])
        cursor = _stream_cursor(after_id)
        frames = []
        for entry_id, raw in stream:
            if _stream_id_after(entry_id, cursor):
                data = _loads(raw)
                if isinstance(data, dict):
                    frames.append({"id": entry_id, **data})
            if len(frames) >= limit:
                break
        return frames


def _stream_cursor(value: Any) -> tuple[int, int]:
    text = str(value or "0-0")
    try:
        major, _, minor = text.partition("-")
        return int(major or 0), int(minor or 0)
    except (TypeError, ValueError):
        return 0, 0


def _stream_id_after(entry_id: str, cursor: tuple[int, int]) -> bool:
    major, _, minor = str(entry_id).partition("-")
    try:
        return (int(major or 0), int(minor or 0)) > cursor
    except (TypeError, ValueError):
        return False


def create_cache(redis_url: str = "") -> Cache:
    """Factory used by the app factory and tests."""

    return Cache(redis_url)


__all__ = ["Cache", "create_cache"]
