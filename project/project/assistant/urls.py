from django.urls import path
from . import views

app_name = "assistant"

urlpatterns = [
    path("chat/", views.chat_view, name="chat"),
    path("chat/stream/", views.chat_stream_view, name="chat_stream"),
    path("transcribe/", views.transcribe_audio_view, name="transcribe"),
    path("history/", views.history_view, name="history"),
    path("clear/", views.clear_view, name="clear"),
]
