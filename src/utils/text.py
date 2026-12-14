"""Text chunking + deterministic chunk ids."""

import uuid

from langchain_text_splitters import RecursiveCharacterTextSplitter

from src.config import PDF_NAMESPACE

splitter = RecursiveCharacterTextSplitter(
    chunk_size=1000,
    chunk_overlap=200,
)


# 'sid::source::text' ko uuid5 (fixed PDF_NAMESPACE) se hash karo - same chunk, same id.
# Namespace kabhi na badlo, warna purane chunks ki ids mel nahi khayengi aur duplicate banenge.
def chunk_id(sid: str, source: str, text: str) -> str:
    """Deterministic point id -> re-upload upsert ban jata hai.

    session_id id me hai, warna do tabs ki same file ek hi point par collide karegi.
    """
    return str(uuid.uuid5(PDF_NAMESPACE, f"{sid}::{source}::{text}"))
