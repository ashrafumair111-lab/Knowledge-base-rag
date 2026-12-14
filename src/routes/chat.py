"""Chat endpoints: JSON answer aur SSE stream."""

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from src.auth.session import session_id
from src.controllers import chat_controller
from src.models.chat import AskRequest

router = APIRouter()


# POST /api - sawal ka poora jawab ek saath JSON me.
# session_id dependency sid deti hai; asli kaam chat_controller karta hai.
@router.post("/api")
def ask_grok(body: AskRequest, sid: str = Depends(session_id)) -> dict:
    return chat_controller.ask_grok(body, sid)


# POST /api/stream - jawab SSE stream me token-by-token aata hai.
# Browser pehle isse try karta hai; stream na mile to /api par wapas jata hai.
@router.post("/api/stream")
def ask_stream(body: AskRequest, sid: str = Depends(session_id)) -> StreamingResponse:
    return chat_controller.ask_stream(body, sid)
