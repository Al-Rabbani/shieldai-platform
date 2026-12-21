"""Small Redis INCR+EXPIRE rate limiter - no new third-party dependency (Redis is
already a first-class dependency via gds_api.memory), avoiding an unverified
compatibility/maintenance-risk package for what is a well-known ~20-line pattern.

Two flavors: ip_rate_limit (unauthenticated routes, keyed by client IP - protects
POST /auth/login against brute force) and tenant_rate_limit (authenticated routes,
keyed by tenant_id - protects POST /missions, which triggers real, metered Anthropic
API usage per call).
"""

import logging
from collections.abc import Awaitable, Callable

from fastapi import Depends, HTTPException, Request, status
from redis.asyncio import Redis

from gds_api.config import settings
from gds_api.security import CurrentUser, get_current_user

_log = logging.getLogger(__name__)


def trips_for(limit: str) -> str:
    """The Redis key holding how many times one named limit has tripped. Named so tests and operators agree."""
    return f"ratelimit_hits:{limit}"


def _get_redis() -> Redis:
    # Fresh client per call, not a module-level singleton - same reasoning as
    # gds_api.memory._get_redis(): redis-py's connection pool binds to whichever event
    # loop first used it, which breaks across the test suite's asyncio.run()-per-test
    # pattern. Uvicorn only ever runs one loop, so this costs nothing there either.
    return Redis(host=settings.redis_host, port=settings.redis_port, decode_responses=True)


async def _check_and_increment(key: str, max_requests: int, window_seconds: int) -> None:
    """Count this request, or refuse it, or refuse because the count cannot be made.

    THE THIRD CASE WAS MISSING UNTIL 21 DEC 2026. A Redis outage let the connection error escape as an
    unhandled exception, so every throttled route answered 500 - /auth/login, /auth/refresh and the
    bridge invokes among them - and nothing said why. Measured by running the auth contract in-process
    with no Redis: six of the machine-authenticated surfaces raised ConnectionError before their own
    credential check could run, which is why the offline contract test stubs Redis rather than removing
    the limiter from the path.

    FAIL CLOSED, DELIBERATELY, AND WITH THE RIGHT STATUS. If the limiter cannot count, allowing the
    request would silently disable brute-force protection for the duration of the outage - the failure
    mode this control exists to prevent. 503 says the dependency is down, so monitoring sees an outage
    rather than a wall of 500s that look like application bugs, and the client is told to retry.
    """
    try:
        async with _get_redis() as r:
            count = await r.incr(key)
            if count == 1:
                await r.expire(key, window_seconds)
            if count > max_requests:
                # B20 requires brute force to be throttled AND logged, and until 21 Nov 2026 only the
                # first half was true: a trip raised 429 and left no trace anywhere, so an operator
                # reading the log could not tell an attack from ordinary traffic, and nothing counted
                # how often any limit fired. The trip is now recorded twice - a warning with a stable
                # event marker for the log, and a per-limit counter in Redis so the rate of trips can
                # be read without grepping, including for limits that fire rarely but matter.
                parts = key.split(":", 2)
                limit = parts[1] if len(parts) > 1 else key
                subject = parts[2] if len(parts) > 2 else "unknown"
                await r.incr(f"ratelimit_hits:{limit}")
                # The facts go in the message, not only in `extra`. gds_api/logging_config.py formats with
                # "%(message)s", so extra fields never reach the file: the first version of this wrote
                # "rate limit exceeded: login" with the subject and count invisible, which is a log line that
                # records that something happened and nothing an investigation can use.
                _log.warning(
                    "rate limit exceeded: limit=%s subject=%s count=%s max=%s window=%ss",
                    limit, subject, count, max_requests, window_seconds,
                    extra={
                        "event": "rate_limit.exceeded",
                        "limit": limit,
                        "subject": subject,
                        "count": count,
                        "max_requests": max_requests,
                        "window_seconds": window_seconds,
                    },
                )
                raise HTTPException(
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    f"Rate limit exceeded: max {max_requests} requests per {window_seconds}s",
                )
    except HTTPException:
        # A TRIP IS NOT AN OUTAGE. The first version of this handler caught everything, including the
        # 429 raised four lines above, and re-labelled it 503 "rate limiting is unavailable" - so every
        # throttled request would have reported a dependency failure instead of a throttle, and an
        # operator reading the log would have gone looking for a Redis problem that did not exist.
        # Caught by tests/test_rate_limit.py::test_requests_are_allowed_up_to_the_limit_then_refused,
        # which the deleted conftest hook would have turned into a skip because the report mentioned 429.
        raise
    except Exception as exc:  # noqa: BLE001 - the limiter must answer, not crash
        _log.error(
            "rate limit unavailable: key=%s error=%s", key, type(exc).__name__,
            extra={"event": "rate_limit.unavailable", "error": type(exc).__name__},
        )
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Rate limiting is unavailable, so the request was refused rather than allowed uncounted",
        ) from exc


def ip_rate_limit(
    key_prefix: str, *, max_requests: int, window_seconds: int
) -> Callable[[Request], Awaitable[None]]:
    async def _dependency(request: Request) -> None:
        client_host = request.client.host if request.client else "unknown"
        await _check_and_increment(
            f"ratelimit:{key_prefix}:{client_host}", max_requests, window_seconds
        )

    return _dependency


def tenant_rate_limit(
    key_prefix: str, *, max_requests: int, window_seconds: int
) -> Callable[[CurrentUser], Awaitable[None]]:
    async def _dependency(current_user: CurrentUser = Depends(get_current_user)) -> None:
        await _check_and_increment(
            f"ratelimit:{key_prefix}:{current_user.tenant_id}", max_requests, window_seconds
        )

    return _dependency
