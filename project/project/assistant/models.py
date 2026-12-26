from django.conf import settings
from django.db import models


class ChatMessage(models.Model):
    class Sender(models.TextChoices):
        USER = "user", "Farmer"
        ASSISTANT = "assistant", "AI Agronomist"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="chat_messages",
    )
    sender = models.CharField(max_length=16, choices=Sender.choices)
    message = models.TextField()
    context_summary = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"[{self.sender}] {self.user.username}: {self.message[:40]}"
