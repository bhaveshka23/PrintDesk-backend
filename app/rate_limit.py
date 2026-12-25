import time
from collections import defaultdict, deque
from fastapi import HTTPException, Request, status

_requests: dict[str, deque[float]] = defaultdict(deque)


def rate_limit(max_requests: int = 30, window_seconds: int = 60):
    def dependency(request: Request) -> None:
        client_ip = request.client.host if request.client else "unknown"
        key = f"{request.url.path}:{client_ip}"
        now = time.monotonic()
        bucket = _requests[key]

        while bucket and bucket[0] <= now - window_seconds:
            bucket.popleft()

        if len(bucket) >= max_requests:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please try again shortly.",
            )
        bucket.append(now)

    return dependency
