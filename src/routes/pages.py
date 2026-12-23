"""GET / - chat page."""

from fastapi import APIRouter
from fastapi.responses import HTMLResponse
from starlette.requests import Request

from src.controllers import pages_controller

router = APIRouter()


# GET / - chat page dikhao.
# Public mode me bina login yahan sign-in page aata hai (public_access middleware se).
@router.get("/")
def home(request: Request):
    return pages_controller.home(request)


# GET /privacy - privacy policy page dikhao.
# Ye bina login khulta hai, kyunke Google ki consent screen isse link karti hai.
@router.get("/privacy")
def privacy(request: Request):
    return pages_controller.legal(request, "privacy")


# GET /terms - terms of service page dikhao.
# Ye bhi bina login khulta hai (Google consent screen ka link).
@router.get("/terms")
def terms(request: Request):
    return pages_controller.legal(request, "terms")


# Google Search Console ki HTML verification file - is URL ki ownership prove karti hai.
# Google ise bina login padhta hai, aur text bilkul isi shakal me hona chahiye.
@router.get("/google3799ee74b1c9f905.html", response_class=HTMLResponse)
def google_site_verification():
    return "google-site-verification: google3799ee74b1c9f905.html"
