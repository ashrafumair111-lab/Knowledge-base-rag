"""File validation + hashing helpers."""

import hashlib
from pathlib import Path

from fastapi import HTTPException

from src.config import ALLOWED_EXTENSIONS


# Bytes ka sha256 hash (hex) - same file dobara aaye to pehchaan sakein.
# Registry isi hash se dekhti hai ke file wahi hai (skip) ya badli hai (overwrite).
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Path ka sirf aakhri hissa lo, taake '../' wale naam kisi aur folder me na likh saken.
# Extension ALLOWED_EXTENSIONS me na ho to 400; har upload raste ka naam isi se guzarta hai.
def safe_filename(name: str) -> str:
    """Base filename + extension check (ek saath path-traversal aur type validation)."""
    filename = Path(name or "").name
    if Path(filename).suffix.lower() not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400, detail="Only PDF, TXT and MD files are supported"
        )
    return filename
