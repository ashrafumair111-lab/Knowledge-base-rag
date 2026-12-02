"""Lambda browser accounts; do not trust a client-selected session ID."""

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
from src.db import accounts
from src.db.rate_limits import RateLimitUnavailable, consume
from src.templating import templates

IP_PER_MINUTE = 120
LOGIN_PER_MINUTE = 6
SIGNUP_PER_IP_PER_MINUTE = 3
SIGNUP_TOTAL_PER_MINUTE = 20
CHAT_PER_MINUTE = 12
UPLOAD_PER_MINUTE = 8
CHAT_TOTAL_PER_MINUTE = 60
UPLOAD_TOTAL_PER_MINUTE = 30
LOGIN_COOKIE = "__Host-kb_login"
LOGIN_LIFETIME = 8 * 60 * 60
CHAT_PATHS = {"/api", "/api/stream"}
UPLOAD_PATHS = {"/upload", "/presign", "/upload-s3"}
ACCOUNT_ID = re.compile(r"(?:[a-z0-9_-]{1,32}|e:[0-9a-f]{64})")


def normalize_email(value: str) -> str | None:
    email = value.strip().lower()
    local, _, domain = email.partition("@")
    if (
        len(email) > 254 or not 1 <= len(local) <= 64 or not re.fullmatch(r"[a-z0-9_+.%'-]+", local)
        or local.startswith(".") or local.endswith(".") or ".." in local
        or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", domain)
    ):
        return None
    return email


def email_account(email: str) -> str:
    # Separate namespace so an email signup cannot take over a legacy username.
    return "e:" + hashlib.sha256(email.encode()).hexdigest()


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
    if name in config.PUBLIC_ACCOUNT_HASHES:
        # Keep existing invite credentials and their sessions compatible.
        message = f"login:{name}:{expires}:{config.PUBLIC_ACCOUNT_HASHES[name]}"
    else:
        message = f"registered-login:{name}:{expires}"
    return hmac.digest(config.PUBLIC_AUTH_KEY.encode(), message.encode(), "sha256").hex()


async def browser_account(cookie: str) -> str | None:
    if len(cookie) > 160:
        return None
    name, _, rest = cookie.partition(".")
    expires, _, signature = rest.partition(".")
    if (
        ACCOUNT_ID.fullmatch(name) and re.fullmatch(r"[0-9]{10,11}", expires)
        and int(expires) > time.time() and re.fullmatch(r"[0-9a-f]{64}", signature)
        and hmac.compare_digest(signature, browser_signature(name, expires))
    ):
        if name in config.PUBLIC_ACCOUNT_HASHES:
            return name
        if config.PUBLIC_USERS_TABLE and await run_in_threadpool(accounts.get, name):
            return name
    return None


def login_page(invalid=False, *, signup=False, status=None, message=""):
    return HTMLResponse(
        templates.get_template("auth.html").render(
            signup=signup, signup_enabled=bool(config.PUBLIC_USERS_TABLE),
            message="Incorrect email, username or password." if invalid else message,
        ),
        status_code=status if status is not None else (200 if signup else 401),
        headers={"Cache-Control": "no-store"},
    )


def authenticate(name, password):
    if name in config.PUBLIC_ACCOUNT_HASHES:
        return verify_password(name, password) is not None
    if not config.PUBLIC_USERS_TABLE or not ACCOUNT_ID.fullmatch(name):
        return False
    if not accounts.valid_password(password):
        return False
    return accounts.matches(accounts.get(name), password)


async def sign_in(request, *, signup=False):
    if request.headers.get("content-type", "").split(";", 1)[0] != "application/x-www-form-urlencoded":
        return error(415, "Expected a sign-in form")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 2048:
            return error(413, "Sign-in form is too large")
        body.extend(chunk)
    try:
        form = parse_qs(body.decode("ascii"), errors="strict", max_num_fields=3, strict_parsing=True)
        (password,) = form["password"]
        if signup:
            (display_name,), (email_input,) = form["name"], form["email"]
            display_name, email = display_name.strip(), normalize_email(email_input)
        else:
            (login,) = form["username"]
            login = login.strip().lower()
            if "@" in login:
                email = normalize_email(login)
                name = email_account(email) if email else ""
            else:
                # Internal account identifiers cannot be entered as usernames.
                name = login if re.fullmatch(r"[a-z0-9_-]{1,32}", login) else ""
    except (KeyError, ValueError):
        if signup:
            return login_page(signup=True, status=400, message="Check your name, email and password.")
        return login_page(invalid=True)
    try:
        if signup:
            if not email or not 1 <= len(display_name) <= 80 or not display_name.isprintable() or not accounts.valid_password(password):
                return login_page(signup=True, status=400, message="Enter a valid name and email, and a password of at least 12 characters.")
            name = email_account(email)
            password_hash = await run_in_threadpool(accounts.hash_password, password)
            if not await run_in_threadpool(accounts.create, name, password_hash, display_name=display_name, email=email):
                return login_page(signup=True, status=409, message="An account with that email already exists.")
        elif not await run_in_threadpool(authenticate, name, password):
            return login_page(invalid=True)
    except accounts.AccountsUnavailable:
        return error(503, "Account service is temporarily unavailable")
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
    if path == "/signup" and request.method in {"GET", "POST"}:
        if not config.PUBLIC_USERS_TABLE:
            return error(404, "Not found")
        if request.method == "GET":
            return login_page(signup=True)

    if request.method == "POST" and path in {"/login", "/signup"}:
        if not from_app:
            return error(403, "Invalid request origin")
        if path == "/signup":
            rejection = await check_limit("signup-ip", ip, SIGNUP_PER_IP_PER_MINUTE)
            if rejection is None:
                rejection = await check_limit("signup-total", "all", SIGNUP_TOTAL_PER_MINUTE)
        else:
            rejection = await check_limit("login", ip, LOGIN_PER_MINUTE)
        return rejection if rejection is not None else await sign_in(request, signup=path == "/signup")

    try:
        account = await browser_account(request.cookies.get(LOGIN_COOKIE, "")) or basic_account(
            request.headers.get("authorization", "")
        )
    except accounts.AccountsUnavailable:
        return error(503, "Account service is temporarily unavailable")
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
            if rejection is None and config.PUBLIC_USERS_TABLE:
                rejection = await check_limit("chat-total", "all", CHAT_TOTAL_PER_MINUTE)
        elif path in UPLOAD_PATHS:
            rejection = await check_limit("upload", sid, UPLOAD_PER_MINUTE)
            if rejection is None and config.PUBLIC_USERS_TABLE:
                rejection = await check_limit("upload-total", "all", UPLOAD_TOTAL_PER_MINUTE)
        if rejection is not None:
            return rejection
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    return response
