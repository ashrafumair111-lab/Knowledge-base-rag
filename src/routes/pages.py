"""GET / - chat page."""

from fastapi import APIRouter
from starlette.requests import Request

from src.controllers import pages_controller

router = APIRouter()


@router.get("/")
def home(request: Request):
    return pages_controller.home(request)


@router.get("/privacy")
def privacy(request: Request):
    return pages_controller.legal(request, "privacy")


@router.get("/terms")
def terms(request: Request):
    return pages_controller.legal(request, "terms")
