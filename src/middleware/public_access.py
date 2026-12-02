"""Invite-only HTTPS access; do not trust a browser-selected session ID."""

import base64
import binascii
import hashlib
import hmac
import re

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from src import config
from src.db.rate_limits import RateLimitUnavailable, consume

IP_PER_MINUTE = 120
CHAT_PER_MINUTE = 12
UPLOAD_PER_MINUTE = 8
CHAT_PATHS = {"/api", "/api/stream"}
UPLOAD_PATHS = {"/upload", "/presign", "/upload-s3"}


def signed_in_account(header: str) -> str | None:
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic" or not 1 <= len(value) <= 128:
        return None
    try:
        credentials = base64.b64decode(value, validate=True).decode("ascii")
    except (ValueError, binascii.Error):
        return None
    name, _, password = credentials.partition(":")
    if not re.fullmatch(r"[a-z0-9_-]{1,32}", name) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", password):
        return None
    expected = config.PUBLIC_ACCOUNT_HASHES.get(name, "0" * 64)
    supplied = hmac.digest(config.PUBLIC_AUTH_KEY.encode(), credentials.encode(), "sha256").hex()
    if hmac.compare_digest(supplied, expected) and name in config.PUBLIC_ACCOUNT_HASHES:
        return "account-" + hashlib.sha256(name.encode()).hexdigest()
    return None


def error(status, detail, headers=None):
    return JSONResponse(
        {"detail": detail}, status_code=status, headers={"Cache-Control": "no-store", **(headers or {})},
    )


async def check_limit(bucket, identity, maximum):
    try:
        allowed, retry = await run_in_threadpool(consume, bucket, identity, maximum)
    except RateLimitUnavailable:
        return error(503, "Sign-in or request limits are temporarily unavailable")
    if not allowed:
        return error(429, "Too many requests", {"Retry-After": str(retry)})
    return None


async def public_access(request, call_next):
    if not config.PUBLIC_APP_ORIGIN:
        return await call_next(request)

    rejection = await check_limit("ip", request.client.host if request.client else "unknown", IP_PER_MINUTE)
    if rejection is not None:
        return rejection
    sid = signed_in_account(request.headers.get("authorization", ""))
    if not sid:
        return error(401, "Sign in to Knowledge Base", {"WWW-Authenticate": 'Basic realm="Knowledge Base"'})
    request.state.account_sid = sid

    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        # Browsers cache Basic credentials; don't allow cross-origin form submissions.
        if request.headers.get("origin") != config.PUBLIC_APP_ORIGIN:
            return error(403, "Invalid request origin")
        if request.url.path in CHAT_PATHS:
            rejection = await check_limit("chat", sid, CHAT_PER_MINUTE)
        elif request.url.path in UPLOAD_PATHS:
            rejection = await check_limit("upload", sid, UPLOAD_PER_MINUTE)
        if rejection is not None:
            return rejection
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    return response
