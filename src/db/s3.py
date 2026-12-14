"""S3 access - sirf deployed app par available (local dev par 400)."""

from fastapi import HTTPException

from src.config import USE_S3


# Har call par naya boto3 S3 client banao; import andar hai taake startup par AWS load na ho.
# SigV4 signing presigned PUT URLs ke liye zaroori hai.
def s3():
    """S3 client - Lambda runtime me boto3 pre-installed hota hai."""
    import boto3
    from botocore.config import Config

    # Presigned uploads must use SigV4 instead of the legacy S3 signing default.
    return boto3.client("s3", config=Config(signature_version="s3v4"))


# Presign aur upload-s3 endpoints sabse pehle isse bulate hain.
# USE_S3 band ho (local dev) to 400; browser phir seedha /upload try karta hai.
def require_s3() -> None:
    """S3 sirf deployed app par hai - local dev par 400 do."""
    if not USE_S3:
        raise HTTPException(
            status_code=400, detail="S3 upload is only available on the deployed app"
        )
