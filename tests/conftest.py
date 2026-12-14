import os

# Dummy env set BEFORE the app is imported, so tests never reach real services
# (load_dotenv does not override variables that are already set).
for key, value in {
    "COHERE_API_KEY": "test",
    "GROQ_API_KEY": "test",
    "LLM_TIMEOUT_SECONDS": "5",
    "QDRANT_URL": "http://localhost:6333",
    "QDRANT_API_KEY": "test",
    "SESSION_SECRET": "test-secret",
}.items():
    os.environ[key] = value

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk
from fastapi.testclient import TestClient

import src.clients as clients
import src.config as config
import src.db.qdrant as qdrant_db
import src.services.answer_service as answer_service
import src.utils.files as files
from src.app import app


class FakeLLM:
    """Stands in for Groq: records the prompt and answers with plain text."""

    # Fake LLM ka setup: calls list khali se shuru hoti hai.
    # Har invoke/stream call ke messages yahan save hote hain taa ke test prompt check kar sake.
    def __init__(self):
        self.calls = []

    # Fake invoke: messages calls me save karo aur hamesha AIMessage "fake answer" wapas do.
    # Asli Groq call nahi hota; /api wale tests isi jawab ko check karte hain.
    def invoke(self, messages):
        self.calls.append(messages)
        return AIMessage(content="fake answer")

    # Fake stream: messages save karo aur jawab do chunks ("fake ", "answer") me yield karo.
    # Streaming tests isse token-by-token jawab ka order check karte hain.
    def stream(self, messages):
        self.calls.append(messages)
        yield AIMessageChunk(content="fake ")
        yield AIMessageChunk(content="answer")


# Fixture: Qdrant, vector store, Cohere aur LLM sab fake (MagicMock/FakeLLM), data temp folder me.
# (handle, TestClient) wapas deta hai; handle se tests mocks set karte aur calls check karte hain.
# Is tarah koi test asli service ya production collection ko nahi chhoota.
@pytest.fixture
def app_env(monkeypatch, tmp_path):
    """App with every external service faked and data dirs in a temp folder."""
    qdrant = MagicMock()
    qdrant.count.return_value.count = 0
    qdrant.scroll.return_value = ([], None)  # no files in the session
    vector_store = MagicMock()
    cohere_client = MagicMock()
    llm = FakeLLM()

    # Patch where the name is USED (module globals), not the import site:
    # every consumer reads them through `src.db.qdrant` / `src.clients`.
    monkeypatch.setattr(qdrant_db, "qdrant", qdrant)
    monkeypatch.setattr(qdrant_db, "vector_store", vector_store)
    monkeypatch.setattr(qdrant_db, "_collection_ready", True)
    monkeypatch.setattr(clients, "cohere_client", cohere_client)
    monkeypatch.setattr(clients, "llm", llm)
    monkeypatch.setattr(config, "UPLOAD_DIR", tmp_path / "uploads")
    monkeypatch.setattr(config, "REGISTRY_PATH", tmp_path / "ingested.json")

    # Handy handle for tests: m.vector_store, m.llm, m.qdrant, ...
    handle = SimpleNamespace(
        app=app,
        qdrant=qdrant,
        vector_store=vector_store,
        cohere_client=cohere_client,
        llm=llm,
        UPLOAD_DIR=config.UPLOAD_DIR,
        REGISTRY_PATH=config.REGISTRY_PATH,
        with_heal=qdrant_db.with_heal,
        safe_filename=files.safe_filename,
        history_note=answer_service.history_note,
        EMBED_BATCH_SIZE=config.EMBED_BATCH_SIZE,
    )
    return handle, TestClient(app)


# Fixture: asli app ko uvicorn par free port pe background thread me chalao (app_env wale fakes).
# Browser (Playwright) tests ko URL deta hai; test ke baad server band kar deta hai.
@pytest.fixture
def live_url(app_env):
    """The real app served by uvicorn on a free port (same fakes as app_env) for browser tests."""
    import socket
    import threading
    import time

    import uvicorn

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)
