"""Lambda browser accounts; do not trust a client-selected session ID."""

import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.request
from urllib.parse import parse_qs, urlencode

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
ACCOUNT_ID = re.compile(r"(?:[a-z0-9_-]{1,32}|[eg]:[0-9a-f]{64})")
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}
GOOGLE_TIMEOUT_SECONDS = 10
GOOGLE_PATHS = {"/auth/google", "/auth/google/callback"}
LEGAL_PATHS = {"/privacy", "/terms"}
# Google accounts have no password, so password sign-in can never open one.
GOOGLE_RECORD = "google"
OAUTH_COOKIE = "__Host-kb_oauth"
OAUTH_LIFETIME = 10 * 60


class GoogleSignInFailed(RuntimeError):
    pass


# Email ko trim/lowercase karke format check karo; ghalat ho to None.
# Local aur domain hisson ki lambai aur allowed characters regex se check hote hain.
# Lowercase isliye ke ek hi email ke alag likhne se do account na banein.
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


# Email se account id banao ("e:" + sha256 hash).
# Asli email id me nahi dikhta; 'e:' prefix purane username se takrao rokta hai.
def email_account(email: str) -> str:
    # Separate namespace so an email signup cannot take over a legacy username.
    return "e:" + hashlib.sha256(email.encode()).hexdigest()


# Google user id (sub) se account id banao ("g:" + hash).
# Email nahi, sub use hota hai jo Google par user ke liye hamesha same rehta hai.
def google_account(subject: str) -> str:
    # Keyed by Google's stable user ID, not the email: an unverified email signup
    # for the same address must not share this account.
    return "g:" + hashlib.sha256(subject.encode()).hexdigest()


# Invite wale account ka naam/password HMAC hash se check karo; sahi ho to naam do.
# Shakal galat ho to foran None; anjaan naam bhi '0'*64 se compare hota hai,
# taake compare_digest ke timing se pata na chale ke account hai ya nahi.
def verify_password(name: str, password: str) -> str | None:
    if not re.fullmatch(r"[a-z0-9_-]{1,32}", name) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", password):
        return None
    expected = config.PUBLIC_ACCOUNT_HASHES.get(name, "0" * 64)
    supplied = hmac.digest(config.PUBLIC_AUTH_KEY.encode(), f"{name}:{password}".encode(), "sha256").hex()
    return name if hmac.compare_digest(supplied, expected) and name in config.PUBLIC_ACCOUNT_HASHES else None


# HTTP Basic auth header se naam/password nikaal kar verify karo.
# API clients (curl) ke liye; 'Basic' na ho, bahut lamba ho ya base64 galat ho to None.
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


# Login cookie ke liye HMAC signature banao (naam + expiry se).
# Invite account ke message me uska password hash bhi hai - password badle to purani cookies band.
# Registered (DynamoDB) accounts ka alag 'registered-login' message hota hai.
def browser_signature(name: str, expires: str) -> str:
    if name in config.PUBLIC_ACCOUNT_HASHES:
        # Keep existing invite credentials and their sessions compatible.
        message = f"login:{name}:{expires}:{config.PUBLIC_ACCOUNT_HASHES[name]}"
    else:
        message = f"registered-login:{name}:{expires}"
    return hmac.digest(config.PUBLIC_AUTH_KEY.encode(), message.encode(), "sha256").hex()


# Login cookie check karo (format, expiry, signature); valid ho aur account
# maujood ho to account naam do, warna None.
# Registered account DynamoDB me dobara dekha jata hai, taake mitaya hua account login na rahe.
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


# Sign-in ya signup HTML page banao (zaroorat ho to error message ke saath).
# Status na diya ho to signup 200, sign-in 401; no-store taake page cache na ho.
# Signup link aur Google button sirf tab dikhte hain jab un ki config set ho.
def login_page(invalid=False, *, signup=False, status=None, message=""):
    return HTMLResponse(
        templates.get_template("auth.html").render(
            signup=signup, signup_enabled=bool(config.PUBLIC_USERS_TABLE),
            google_enabled=bool(config.GOOGLE_CLIENT_ID),
            message="Incorrect email, username or password." if invalid else message,
        ),
        status_code=status if status is not None else (200 if signup else 401),
        headers={"Cache-Control": "no-store"},
    )


# Naam/password check karo - invite accounts HMAC se, baaki DynamoDB hash se.
# Users table na ho ya naam/password ki shakal galat ho to False; threadpool me chalta hai.
def authenticate(name, password):
    if name in config.PUBLIC_ACCOUNT_HASHES:
        return verify_password(name, password) is not None
    if not config.PUBLIC_USERS_TABLE or not ACCOUNT_ID.fullmatch(name):
        return False
    if not accounts.valid_password(password):
        return False
    return accounts.matches(accounts.get(name), password)


# Login/signup form padho (2 KB tak), account check ya create karo, phir login cookie do.
# Login me '@' ho to email account, warna username; ghalat form par wahi page error ke saath.
# Kamyabi par '/' par 303 redirect; account service down ho to 503.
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
    return set_login(RedirectResponse("/", status_code=303, headers={"Cache-Control": "no-store"}), name)


# Response par signed login cookie lagao (LOGIN_LIFETIME tak valid).
# Cookie 'naam.expiry.signature' hoti hai: Secure, HttpOnly aur SameSite=Strict.
def set_login(response, name):
    expires = str(int(time.time()) + LOGIN_LIFETIME)
    response.set_cookie(LOGIN_COOKIE, f"{name}.{expires}.{browser_signature(name, expires)}",
                        max_age=LOGIN_LIFETIME, secure=True, httponly=True, samesite="strict", path="/")
    return response


# Google sign-in ke baad wapas aane wala callback URL.
# Ye Google Cloud Console me diye gaye redirect URL se bilkul match hona chahiye.
def google_redirect_uri():
    return config.PUBLIC_APP_ORIGIN + "/auth/google/callback"


# Google sign-in shuru karo: state + PKCE verifier cookie me rakho, phir Google par bhejo.
# state CSRF se bachata hai, verifier churaye gaye code ko bekar karta hai; cookie 10 minute ki.
def google_start():
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = urlencode({
        "client_id": config.GOOGLE_CLIENT_ID, "redirect_uri": google_redirect_uri(), "response_type": "code",
        "scope": "openid email profile", "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256", "prompt": "select_account",
    })
    response = RedirectResponse(f"{GOOGLE_AUTH_URL}?{query}", status_code=303, headers={"Cache-Control": "no-store"})
    # Lax, because Google sends the browser back with a cross-site navigation.
    response.set_cookie(OAUTH_COOKIE, f"{state}.{verifier}", max_age=OAUTH_LIFETIME,
                        secure=True, httponly=True, samesite="lax", path="/")
    return response


# Google ko code de kar id_token lo aur uske claims (user info) nikaalo.
# Code ek hi baar chalta hai, isliye retry nahi; network/JSON ki galti GoogleSignInFailed banti hai.
def exchange_google_code(code: str, verifier: str) -> dict:
    data = urlencode({
        "code": code, "code_verifier": verifier, "client_id": config.GOOGLE_CLIENT_ID,
        "client_secret": config.GOOGLE_CLIENT_SECRET, "redirect_uri": google_redirect_uri(),
        "grant_type": "authorization_code",
    }).encode()
    request = urllib.request.Request(GOOGLE_TOKEN_URL, data=data,
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
    # No retry: an authorization code is single-use.
    try:
        with urllib.request.urlopen(request, timeout=GOOGLE_TIMEOUT_SECONDS) as response:
            payload = json.load(response)["id_token"].split(".")[1]
        # Received straight from Google's token endpoint over TLS, so the signature
        # check can be skipped (OpenID Connect Core 3.1.3.7); the claims are still checked.
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (OSError, ValueError, KeyError, IndexError, AttributeError) as exc:
        raise GoogleSignInFailed from exc


# Google claims (issuer, audience, expiry) check karo; sahi ho to user id (sub) do.
# aud hamara client id na ho to token kisi aur app ka hai - tab None.
def google_subject(claims: dict) -> str | None:
    subject = claims.get("sub")
    if (
        claims.get("iss") in GOOGLE_ISSUERS and claims.get("aud") == config.GOOGLE_CLIENT_ID
        and isinstance(claims.get("exp"), int) and claims["exp"] > time.time()
        and isinstance(subject, str) and 1 <= len(subject) <= 255
    ):
        return subject
    return None


# Google se wapas aane par state check karo, account banao aur login cookie do.
# Account pehle se ho to create False deta hai, login phir bhi hota hai; OAuth cookie hamesha mitti hai.
# Chhota HTML refresh page jata hai, taake Strict login cookie '/' ke saath bheji jaye.
async def google_callback(request):
    state, _, verifier = request.cookies.get(OAUTH_COOKIE, "").partition(".")
    returned, code = request.query_params.get("state", ""), request.query_params.get("code", "")
    if not (state and verifier and code and hmac.compare_digest(returned.encode(), state.encode())):
        response = login_page(status=400, message="Google sign-in did not finish. Please try again.")
    else:
        try:
            claims = await run_in_threadpool(exchange_google_code, code, verifier)
        except GoogleSignInFailed:
            claims = None
        subject = google_subject(claims) if isinstance(claims, dict) else None
        if subject is None:
            response = login_page(status=502, message="Google sign-in failed. Please try again.")
        else:
            name = google_account(subject)
            email, display_name = claims.get("email"), claims.get("name")
            try:
                await run_in_threadpool(
                    accounts.create, name, GOOGLE_RECORD,
                    display_name=display_name if isinstance(display_name, str) else None,
                    email=email if isinstance(email, str) else None,
                )
            except accounts.AccountsUnavailable:
                return error(503, "Account service is temporarily unavailable")
            # A same-site page hop, so the SameSite=Strict login cookie is sent with "/".
            response = set_login(HTMLResponse(
                '<!doctype html><meta http-equiv="refresh" content="0;url=/"><a href="/">Continue</a>',
                headers={"Cache-Control": "no-store"},
            ), name)
    response.delete_cookie(OAUTH_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return response


# no-store header ke saath JSON error response banao.
# Extra headers (jaise Retry-After ya WWW-Authenticate) bhi saath jod sakte hain.
def error(status, detail, headers=None):
    return JSONResponse(
        {"detail": detail}, status_code=status, headers={"Cache-Control": "no-store", **(headers or {})},
    )


# Rate limit check karo; limit cross ho to 429, service down ho to 503 response do.
# Sab theek ho to None - caller tab request aage badhata hai; 429 ke saath Retry-After.
# DynamoDB call threadpool me chalti hai taake event loop na ruke.
async def check_limit(bucket, identity, maximum):
    try:
        allowed, retry = await run_in_threadpool(consume, bucket, identity, maximum)
    except RateLimitUnavailable:
        return error(503, "Sign-in or request limits are temporarily unavailable")
    if not allowed:
        return error(429, "Too many requests", {"Retry-After": str(retry)})
    return None


# Public app ka darwaza: har IP ki rate limit, phir login/signup/Google aur legal routes.
# Bina login request ko sign-in page ya 401; logged-in user ka sid account ke hash se banta hai.
# Writes par Origin check + chat/upload limits; PUBLIC_APP_ORIGIN na ho (local) to kuch nahi.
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

    # Google's consent screen links here and Search Console fetches the verification file,
    # so these must open without signing in.
    if request.method == "GET" and (path in LEGAL_PATHS or path == "/google3799ee74b1c9f905.html"):
        return await call_next(request)

    if request.method == "GET" and path in GOOGLE_PATHS:
        if not config.GOOGLE_CLIENT_ID:
            return error(404, "Not found")
        if path == "/auth/google":
            return google_start()
        rejection = await check_limit("login", ip, LOGIN_PER_MINUTE)
        return rejection if rejection is not None else await google_callback(request)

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
