"""Chat page controller."""

from starlette.requests import Request

from src.templating import templates


# Main chat page (index.html) render karke browser ko bhejo.
# Template ko request ke ilawa koi extra data nahi diya jata.
def home(request: Request):
    """Simple chat UI (Jinja2 template)."""
    return templates.TemplateResponse(request, "index.html")


# Privacy ya terms page render karo - page ka naam template ko pass hota hai.
# Dono pages ek hi legal.html use karte hain; 'page' se template sahi text chunta hai.
def legal(request: Request, page: str):
    """Privacy policy or terms of service."""
    return templates.TemplateResponse(request, "legal.html", {"page": page})
