import json
import logging
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, StreamingHttpResponse
from django.views.decorators.http import require_GET, require_POST

from .llm_service import (
    _format_exception,
    generate_gemini_reply,
    stream_gemini_reply,
    transcribe_audio_with_gemini,
)
from .models import ChatMessage

logger = logging.getLogger(__name__)


def _extract_payload(request):
    msg = (request.POST.get("message") or "").strip()
    lang = (request.POST.get("language") or "en-US").strip()
    if not msg and request.body:
        try:
            data = json.loads(request.body.decode("utf-8"))
            msg = (data.get("message") or "").strip()
            lang = (data.get("language") or "en-US").strip()
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.warning("Invalid JSON payload in chat request: %s", exc)
    return msg, lang


@login_required
@require_POST
def chat_view(request):
    msg, lang = _extract_payload(request)
    if not msg:
        return JsonResponse({"error": "Message cannot be empty."}, status=400)

    reply, mode, ctx_summary, err_code = generate_gemini_reply(request.user, msg, preferred_lang=lang)
    ChatMessage.objects.create(
        user=request.user,
        sender=ChatMessage.Sender.USER,
        message=msg,
        context_summary=ctx_summary,
    )
    ChatMessage.objects.create(
        user=request.user,
        sender=ChatMessage.Sender.ASSISTANT,
        message=reply,
        context_summary=ctx_summary,
    )
    return JsonResponse({"reply": reply, "mode": mode, "error_code": err_code, "context": ctx_summary})


@login_required
@require_POST
def chat_stream_view(request):
    msg, lang = _extract_payload(request)
    if not msg:
        return JsonResponse({"error": "Message cannot be empty."}, status=400)

    chunk_iter, ctx_summary, err_code = stream_gemini_reply(request.user, msg, preferred_lang=lang)

    ChatMessage.objects.create(
        user=request.user,
        sender=ChatMessage.Sender.USER,
        message=msg,
        context_summary=ctx_summary,
    )

    def event_stream():
        full_parts = []
        try:
            for chunk in chunk_iter:
                full_parts.append(chunk)
                yield chunk
        except Exception as exc:
            logger.exception("Unexpected error in chat stream: %s", _format_exception(exc))
            err_msg = "An unexpected server error occurred while generating the AI response."
            full_parts.append(err_msg)
            yield err_msg
        full_reply = "".join(full_parts).strip()
        if full_reply:
            ChatMessage.objects.create(
                user=request.user,
                sender=ChatMessage.Sender.ASSISTANT,
                message=full_reply,
                context_summary=ctx_summary,
            )

    resp = StreamingHttpResponse(event_stream(), content_type="text/plain; charset=utf-8")
    resp["X-AI-Mode"] = "offline" if err_code else "live"
    if err_code:
        resp["X-AI-Error"] = err_code
    return resp


@login_required
@require_POST
def transcribe_audio_view(request):
    """Fallback speech-to-text endpoint when browser SpeechRecognition is unavailable."""
    audio_file = request.FILES.get("audio")
    lang = (request.POST.get("language") or "en-US").strip()
    if not audio_file:
        return JsonResponse({"error": "No audio recording uploaded.", "error_code": "no_audio"}, status=400)

    audio_bytes = audio_file.read()
    if len(audio_bytes) > 8 * 1024 * 1024:
        return JsonResponse({"error": "Audio recording too large (max 8 MB).", "error_code": "too_large"}, status=400)

    mime_type = getattr(audio_file, "content_type", None) or "audio/webm"
    transcript, err_code = transcribe_audio_with_gemini(audio_bytes, mime_type=mime_type, preferred_lang=lang)
    if err_code:
        err_map = {
            "missing_key": "Browser speech recognition is unavailable and GEMINI_API_KEY is missing for server audio transcription.",
            "invalid_key": "Gemini API key was rejected during audio transcription. Check GEMINI_API_KEY in .env.",
            "permission_denied": "Gemini or Vertex AI API is not enabled or permission was denied during audio transcription.",
            "quota": "Gemini quota exceeded during audio transcription. Please wait a moment and try again.",
            "model_not_found": "Requested Gemini model was not found during audio transcription.",
            "busy": "Gemini model is temporarily busy (500/503) during audio transcription. Please try again.",
            "blocked": "Audio transcription was blocked by Gemini safety filters.",
            "network": "Network or timeout error while transcribing audio with Gemini.",
        }
        return JsonResponse(
            {"error": err_map.get(err_code, "Audio transcription failed."), "error_code": err_code},
            status=400 if err_code == "missing_key" else 502,
        )
    if not transcript:
        return JsonResponse({"error": "No speech detected in recording.", "error_code": "no_speech"}, status=400)
    return JsonResponse({"transcript": transcript})


@login_required
@require_GET
def history_view(request):
    msgs = ChatMessage.objects.filter(user=request.user).order_by("-created_at")[:20]
    items = [
        {"sender": m.sender, "message": m.message, "created_at": m.created_at.strftime("%H:%M")}
        for m in reversed(list(msgs))
    ]
    return JsonResponse({"messages": items})


@login_required
@require_POST
def clear_view(request):
    ChatMessage.objects.filter(user=request.user).delete()
    return JsonResponse({"cleared": True})
