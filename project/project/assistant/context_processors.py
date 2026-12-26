from django.conf import settings
import logging
from predictions.models import SoilPrediction
from .llm_service import has_configured_gemini_key, get_gemini_model_status, _safe_exception_text

logger = logging.getLogger(__name__)

def latest_soil_context(request):
    try:
        gemini_configured = has_configured_gemini_key()
    except Exception as exc:
        gemini_configured = False
        logger.warning("Gemini status initialization failed: %s", _safe_exception_text(exc))
    ctx = {
        "latest_soil_prediction": None,
        "gemini_configured": gemini_configured,
        "gemini_model_status": get_gemini_model_status(),
        "debug_mode": settings.DEBUG,
    }
    if request.user.is_authenticated and getattr(request.user, "is_farmer_role", False):
        ctx["latest_soil_prediction"] = SoilPrediction.objects.filter(user=request.user).first()
    return ctx
