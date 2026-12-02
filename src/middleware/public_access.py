"""Invite-only HTTPS access; do not trust a browser-selected session ID."""

import base64
import binascii
import hashlib
import hmac
import re
import time
from urllib.parse import parse_qs

from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

from src import config
from src.db.rate_limits import RateLimitUnavailable, consume

IP_PER_MINUTE = 120
LOGIN_PER_MINUTE = 6
CHAT_PER_MINUTE = 12
UPLOAD_PER_MINUTE = 8
LOGIN_COOKIE = "__Host-kb_login"
LOGIN_LIFETIME = 8 * 60 * 60
CHAT_PATHS = {"/api", "/api/stream"}
UPLOAD_PATHS = {"/upload", "/presign", "/upload-s3"}


def verify_password(name: str, password: str) -> str | None:
    if not re.fullmatch(r"[a-z0-9_-]{1,32}", name) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", password):
        return None
    expected = config.PUBLIC_ACCOUNT_HASHES.get(name, "0" * 64)
    supplied = hmac.digest(config.PUBLIC_AUTH_KEY.encode(), f"{name}:{password}".encode(), "sha256").hex()
    return name if hmac.compare_digest(supplied, expected) and name in config.PUBLIC_ACCOUNT_HASHES else None


def basic_account(header: str) -> str | None:
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "basic" or not 1 <= len(value) <= 128:
        return None
    try:
        credentials = base64.b64decode(value, validate=True).decode("ascii")
    except (ValueError, binascii.Error):
        return None
    name, _, password = credentials.partition(":")
    return verify_password(name, password)


def browser_signature(name: str, expires: str) -> str:
    # Tying the cookie to the current password hash revokes it on rotation.
    message = f"login:{name}:{expires}:{config.PUBLIC_ACCOUNT_HASHES[name]}"
    return hmac.digest(config.PUBLIC_AUTH_KEY.encode(), message.encode(), "sha256").hex()


def browser_account(cookie: str) -> str | None:
    if len(cookie) > 120:
        return None
    name, _, rest = cookie.partition(".")
    expires, _, signature = rest.partition(".")
    if (
        name in config.PUBLIC_ACCOUNT_HASHES and re.fullmatch(r"[0-9]{10,11}", expires)
        and int(expires) > time.time() and re.fullmatch(r"[0-9a-f]{64}", signature)
        and hmac.compare_digest(signature, browser_signature(name, expires))
    ):
        return name
    return None


def login_page(invalid=False):
    message = "<p role=\"alert\">Incorrect username or password.</p>" if invalid else ""
    return HTMLResponse(
        f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Sign in — Knowledge Base</title></head><body><main>
        <h1>Sign in to Knowledge Base</h1>{message}
        <form method="post" action="/login">
        <label>Username <input name="username" autocomplete="username" maxlength="32" required></label>
        <label>Password <input name="password" type="password" autocomplete="current-password" maxlength="43" required></label>
        <button type="submit">Sign in</button></form></main></body></html>""",
        status_code=401, headers={"Cache-Control": "no-store"},
    )


async def sign_in(request):
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
        return error(415, "Expected a sign-in form")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 1024:
            return error(413, "Sign-in form is too large")
        body.extend(chunk)
    try:
        form = parse_qs(body.decode("ascii"), errors="strict", max_num_fields=2, strict_parsing=True)
        (name,), (password,) = form["username"], form["password"]
    except (KeyError, ValueError):
        return login_page(invalid=True)
    name = verify_password(name, password)
    if name is None:
        return login_page(invalid=True)
    expires = str(int(time.time()) + LOGIN_LIFETIME)
    response = RedirectResponse("/", status_code=303, headers={"Cache-Control": "no-store"})
    response.set_cookie(LOGIN_COOKIE, f"{name}.{expires}.{browser_signature(name, expires)}",
                        max_age=LOGIN_LIFETIME, secure=True, httponly=True, samesite="strict", path="/")
    return response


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

    ip = request.client.host if request.client else "unknown"
    rejection = await check_limit("ip", ip, IP_PER_MINUTE)
    if rejection is not None:
        return rejection

    path = request.url.path
    writes = request.method not in {"GET", "HEAD", "OPTIONS"}
    from_app = request.headers.get("origin") == config.PUBLIC_APP_ORIGIN
    if request.method == "POST" and path == "/login":
        if not from_app:
            return error(403, "Invalid request origin")
        rejection = await check_limit("login", ip, LOGIN_PER_MINUTE)
        return rejection if rejection is not None else await sign_in(request)

    account = browser_account(request.cookies.get(LOGIN_COOKIE, "")) or basic_account(
        request.headers.get("authorization", "")
    )
    if not account:
        if request.method == "GET" and path == "/":
            return login_page()
        return error(401, "Sign in to Knowledge Base", {"WWW-Authenticate": 'Basic realm="Knowledge Base"'})
    sid = "account-" + hashlib.sha256(account.encode()).hexdigest()
    request.state.account_sid = sid

    if writes:
        if not from_app:
            return error(403, "Invalid request origin")
        if request.method == "POST" and path == "/logout":
            response = RedirectResponse("/", status_code=303, headers={"Cache-Control": "no-store"})
            response.delete_cookie(LOGIN_COOKIE, path="/", secure=True, httponly=True, samesite="strict")
            return response
        if path in CHAT_PATHS:
            rejection = await check_limit("chat", sid, CHAT_PER_MINUTE)
        elif path in UPLOAD_PATHS:
            rejection = await check_limit("upload", sid, UPLOAD_PER_MINUTE)
        if rejection is not None:
            return rejection
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    return response
