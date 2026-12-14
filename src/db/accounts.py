"""DynamoDB accounts: store only salted password hashes, never passwords."""

import hashlib
import hmac
import secrets

from src import config
from src.db.rate_limits import dynamo_client

PASSWORD_MIN_CHARS = 12
PASSWORD_MAX_BYTES = 128
_SCRYPT_N = 2**16
_SCRYPT_R = 8
_SCRYPT_P = 2
_MAX_MEMORY = 96 * 1024 * 1024


class AccountsUnavailable(RuntimeError):
    pass


# Password ki lambai check karo (min chars aur max bytes ke andar ho).
# Max bytes ki hadd isliye ke bahut lamba password hash karne me zyada waqt na le.
def valid_password(password: str) -> bool:
    return PASSWORD_MIN_CHARS <= len(password) and len(password.encode()) <= PASSWORD_MAX_BYTES


# Password + salt se scrypt key banao (slow hash, taake brute force mushkil ho).
# N/r/p constants hash ki mehnat tay karte hain, maxmem memory ki hadd; output 32 bytes.
def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R,
                          p=_SCRYPT_P, maxmem=_MAX_MEMORY, dklen=32)


# Naya random salt lekar password ka scrypt hash banao ("scrypt$salt$key" format).
# Har password ka salt alag (16 bytes), isliye do same passwords ka hash bhi alag banta hai.
# Yahi string DynamoDB me jati hai, asli password kabhi save nahi hota.
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${salt.hex()}${_derive(password, salt).hex()}"


# Password stored hash se match karta hai ya nahi; account na ho tab bhi utna hi kaam
# karo taake timing se pata na chale ke account hai ya nahi.
# Record ki shakal kharab ho to AccountsUnavailable; aakhir me compare_digest se milao.
def matches(record: str | None, password: str) -> bool:
    if not valid_password(password):
        return False
    # Do the same key derivation for unknown accounts as for a wrong password.
    if record is None:
        _derive(password, bytes(16))
        return False
    try:
        algorithm, salt_hex, key_hex = record.split("$")
        salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(key_hex)
    except ValueError:
        raise AccountsUnavailable from None
    if algorithm != "scrypt" or len(salt) != 16 or len(expected) != 32:
        raise AccountsUnavailable
    return hmac.compare_digest(_derive(password, salt), expected)


# DynamoDB se user ka password hash lao; user na ho to None.
# ConsistentRead taake abhi bana account foran mile; AWS error ya kharab item par AccountsUnavailable.
def get(username: str) -> str | None:
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        item = dynamo_client().get_item(
            TableName=config.PUBLIC_USERS_TABLE, Key={"username": {"S": username}},
            ConsistentRead=True,
        ).get("Item")
    except (BotoCoreError, ClientError) as exc:
        raise AccountsUnavailable from exc
    if item is None:
        return None
    try:
        return item["password_hash"]["S"]
    except KeyError:
        raise AccountsUnavailable from None


# DynamoDB me naya account banao; username pehle se ho to False.
# attribute_not_exists condition purane account ko overwrite hone se rokti hai.
# Email aur naam dono hon tabhi save hote hain; baaki AWS errors par AccountsUnavailable.
def create(username: str, record: str, *, display_name: str | None = None, email: str | None = None) -> bool:
    from botocore.exceptions import BotoCoreError, ClientError

    item = {"username": {"S": username}, "password_hash": {"S": record}}
    if email is not None and display_name is not None:
        item.update({"email": {"S": email}, "display_name": {"S": display_name}})
    try:
        dynamo_client().put_item(
            TableName=config.PUBLIC_USERS_TABLE,
            Item=item,
            ConditionExpression="attribute_not_exists(username)",
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise AccountsUnavailable from exc
    except BotoCoreError as exc:
        raise AccountsUnavailable from exc
    return True
