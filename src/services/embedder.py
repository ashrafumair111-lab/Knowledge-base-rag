"""Embedding pacing - Cohere ke tokens/minute budget ke andar rehne ke liye."""

import time

from src.config import CHARS_PER_TOKEN, EMBED_TOKENS_PER_MINUTE


# Batch ke chars ko tokens me badlo aur utni der ruko jitna minute ka budget maangta hai.
# Ingest har batch ke baad isse bulata hai, warna Cohere 429 de kar upload fail kar deta.
def _pace(batch_chars: int) -> None:
    """Batch ke tokens ke hisaab se wait karo (tokens/minute budget ke andar rehne ke liye)."""
    tokens = batch_chars / CHARS_PER_TOKEN
    time.sleep(tokens / EMBED_TOKENS_PER_MINUTE * 60)
