"""Bound request bodies before FastAPI hands them to its parsers."""

from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from src import config


class UploadLimits:
    # Agla ASGI app save karo (middleware chain ke liye).
    # Ye middleware khud jawab nahi banata, sirf body check karke request isi app ko deta hai.
    def __init__(self, app):
        self.app = app

    # Upload/chat POST requests ki body size check karo; limit se badi ho to 413 do.
    # Pehle Content-Length dekho, phir body ke tukde gin kar padho (header jhoot bole tab bhi).
    # Baaki requests seedha aage jati hain; padhi hui body replay() se app ko milti hai.
    async def __call__(self, scope, receive, send):
        path = scope.get("path")
        if (
            scope["type"] != "http" or scope["method"] != "POST"
            or path not in {"/upload", "/presign", "/upload-s3", "/api", "/api/stream"}
        ):
            return await self.app(scope, receive, send)

        # A normal browser file needs a little room for multipart headers.
        if path == "/upload":
            limit = config.DIRECT_UPLOAD_MAX_BYTES + 64 * 1024
        else:
            limit = 64 * 1024 if path in {"/api", "/api/stream"} else 4096
        detail = "Request body exceeds the size limit"
        length = Headers(scope=scope).get("content-length")
        if length is not None:
            if not length.isascii() or not length.isdecimal() or len(length) > 20:
                return await JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)(scope, receive, send)
            if int(length) > limit:
                return await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send)

        # Check the stream before parsing. Otherwise a multipart parser can
        # turn a receive-side limit exception into a generic HTTP 400.
        chunks = []
        total = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            total += len(chunk)
            if total > limit:
                return await JSONResponse({"detail": detail}, status_code=413)(scope, receive, send)
            chunks.append(chunk)
            if not message.get("more_body", False):
                break

        body = b"".join(chunks)
        chunks.clear()

        # Pehle se padhi hui body ek baar app ko do, uske baad asli receive() chalao.
        # Body upar ek dafa padh li gayi thi, isliye app ko wahi bytes dobara dene padte hain.
        async def replay():
            nonlocal body
            if body is not None:
                payload, body = body, None
                return {"type": "http.request", "body": payload, "more_body": False}
            return await receive()

        await self.app(scope, replay, send)
