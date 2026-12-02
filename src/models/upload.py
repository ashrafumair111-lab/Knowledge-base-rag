"""Upload request schemas (direct + presigned S3)."""

from pydantic import BaseModel, Field


class PresignRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0)


class UploadS3Request(BaseModel):
    key: str = Field(min_length=1, max_length=512)
