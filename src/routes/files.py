"""Session files + passages endpoints."""

from fastapi import APIRouter, Depends

from src.auth.session import session_id
from src.controllers import files_controller

router = APIRouter()


# GET /session/files - is session ki uploaded files ki list (sidebar ke liye).
# Refresh ke baad browser isi se files aur chat history ki key wapas leta hai.
@router.get("/session/files")
def session_files(sid: str = Depends(session_id)) -> dict:
    return files_controller.session_files(sid)


# GET /session/passages - is session ki ek file ke saare passages (file viewer ke liye).
# ?source= me file ka naam; sirf isi session ki file milti hai, warna 404.
@router.get("/session/passages")
def session_passages(source: str, sid: str = Depends(session_id)) -> dict:
    return files_controller.session_passages(source, sid)
