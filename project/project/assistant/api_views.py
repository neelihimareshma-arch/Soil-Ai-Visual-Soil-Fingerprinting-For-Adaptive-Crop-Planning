from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .llm_service import generate_gemini_reply
from .models import ChatMessage


class ChatAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        message = (request.data.get("message") or "").strip()
        language = (request.data.get("language") or "en-US").strip()
        if not message:
            return Response({"error": "message is required."}, status=status.HTTP_400_BAD_REQUEST)

        reply, mode, ctx_summary, err_code = generate_gemini_reply(request.user, message, preferred_lang=language)
        ChatMessage.objects.create(
            user=request.user,
            sender=ChatMessage.Sender.USER,
            message=message,
            context_summary=ctx_summary,
        )
        ChatMessage.objects.create(
            user=request.user,
            sender=ChatMessage.Sender.ASSISTANT,
            message=reply,
            context_summary=ctx_summary,
        )
        return Response({"reply": reply, "mode": mode, "error_code": err_code, "context": ctx_summary})
