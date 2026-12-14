"""GET / - chat page."""

from fastapi import APIRouter
from starlette.requests import Request

from src.controllers import pages_controller

router = APIRouter()


# GET / - chat page dikhao.
@router.get("/")
def home(request: Request):
    return pages_controller.home(request)


# GET /privacy - privacy policy page dikhao.
@router.get("/privacy")
def privacy(request: Request):
    return pages_controller.legal(request, "privacy")


# GET /terms - terms of service page dikhao.
@router.get("/terms")
def terms(request: Request):
    return pages_controller.legal(request, "terms")
