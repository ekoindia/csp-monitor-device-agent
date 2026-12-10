"""The CSP Growth Platform, merged into the Device Monitor - see routes.py and GROWTH_PLATFORM.md."""
from .routes import growth_bp, start_background  # noqa: F401
from . import routes_whatsapp  # noqa: F401,E402  (adds the WhatsApp campaign pages to growth_bp)
