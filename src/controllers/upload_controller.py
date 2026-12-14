"""Upload controllers: direct upload + presigned S3 upload."""

import hashlib
import re
import uuid
from contextlib import closing

from fastapi import HTTPException, UploadFile

from src import config
from src.db import s3 as s3_db
from src.models.upload import PresignRequest, UploadS3Request
from src.services import ingest_service
from src.utils.files import safe_filename


def upload_endpoint(file: UploadFile, sid: str) -> dict:
    """User ki file lekar Qdrant mein ingest karta hai (skip / ingest / overwrite)."""
    filename = safe_filename(file.filename)
    limit = config.DIRECT_UPLOAD_MAX_BYTES
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail="File exceeds the direct upload size limit")
    return ingest_service.ingest_bytes(filename, data, sid)


# Session ka S3 folder prefix (sid ka hash) - har session ki files alag rahein.
def upload_prefix(sid: str) -> str:
    return f"uploads/{hashlib.sha256(sid.encode()).hexdigest()}/"


def presign_endpoint(body: PresignRequest, sid: str) -> dict:
    """Browser ko temporary S3 PUT URL - badi files Lambda ke 6MB limit se bach jati hain."""
    s3_db.require_s3()
    filename = safe_filename(body.filename)
    if body.size > config.S3_UPLOAD_MAX_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds the S3 upload size limit")

    key = f"{upload_prefix(sid)}{uuid.uuid4().hex}-{filename}"
    url = s3_db.s3().generate_presigned_url(
        "put_object",
        Params={"Bucket": config.S3_BUCKET, "Key": key, "ContentLength": body.size},
        ExpiresIn=300,
    )
    return {"upload_url": url, "key": key}


def upload_s3_endpoint(body: UploadS3Request, sid: str) -> dict:
    """Browser S3 me file daal chuka hai - yahan S3 se padh kar ingest hota hai."""
    s3_db.require_s3()
    prefix = upload_prefix(sid)
    match = (
        re.fullmatch(r"[a-f0-9]{32}-([^/\\]+)", body.key[len(prefix):])
        if body.key.startswith(prefix) else None
    )
    if not match:
        raise HTTPException(status_code=404, detail="Upload not found")

    filename = safe_filename(match[1])
    limit = config.S3_UPLOAD_MAX_BYTES
    client = s3_db.s3()
    try:
        obj = client.get_object(Bucket=config.S3_BUCKET, Key=body.key)
    except client.exceptions.NoSuchKey as exc:
        raise HTTPException(status_code=404, detail="Upload not found") from exc
    with closing(obj["Body"]) as stream:
        if obj["ContentLength"] > limit:
            raise HTTPException(status_code=413, detail="File exceeds the S3 upload size limit")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail="File exceeds the S3 upload size limit")
    return ingest_service.ingest_bytes(filename, data, sid)
