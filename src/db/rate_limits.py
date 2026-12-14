"""Shared, atomic fixed-window rate limits for public Lambda traffic."""

import hashlib
import time
from functools import lru_cache

from src import config

WINDOW_SECONDS = 60
TTL_GRACE_SECONDS = 3600


class RateLimitUnavailable(RuntimeError):
    pass


# DynamoDB client sirf ek baar banao (cache) - chhote timeouts aur 2 attempts ke saath.
# boto3 function ke andar import hota hai, taake app import par AWS load na ho.
# accounts module bhi yahi client use karta hai.
@lru_cache(maxsize=1)
def dynamo_client():
    import boto3
    from botocore.config import Config

    return boto3.client("dynamodb", config=Config(
        connect_timeout=2, read_timeout=2, retries={"mode": "standard", "total_max_attempts": 2},
    ))


# Is minute ki window me ek hit gino; limit poori ho to (False, kitne second ruko) do.
# Key me identity ka hash hota hai; atomic update se sab containers ki ginti ek jagah rehti hai.
# TTL se purani windows khud mit jati hain; DynamoDB error par RateLimitUnavailable.
def consume(bucket: str, identity: str, maximum: int) -> tuple[bool, int]:
    from botocore.exceptions import BotoCoreError, ClientError

    window_start = int(time.time()) // WINDOW_SECONDS * WINDOW_SECONDS
    window_end = window_start + WINDOW_SECONDS
    identifier = hashlib.sha256(identity.encode()).hexdigest()
    try:
        dynamo_client().update_item(
            TableName=config.PUBLIC_RATE_TABLE,
            Key={"key": {"S": f"{bucket}:{identifier}:{window_start}"}},
            UpdateExpression="SET expires_at = :expiry ADD hits :one",
            ConditionExpression="attribute_not_exists(hits) OR hits < :maximum",
            ExpressionAttributeValues={
                ":expiry": {"N": str(window_end + TTL_GRACE_SECONDS)},
                ":one": {"N": "1"},
                ":maximum": {"N": str(maximum)},
            },
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False, max(1, window_end - int(time.time()))
        raise RateLimitUnavailable from exc
    except BotoCoreError as exc:
        raise RateLimitUnavailable from exc
    return True, 0
