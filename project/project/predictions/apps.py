import sys
from django.apps import AppConfig


class PredictionsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "predictions"

    def ready(self):
        # Load ML models once at server startup (skip management commands that don't serve)
        skip_cmds = {"makemigrations", "migrate", "collectstatic", "shell", "check"}
        if len(sys.argv) > 1 and sys.argv[1] in skip_cmds:
            return
        from .ml_service import model_registry
        model_registry.ensure_loaded(silent=True, use_db=False)
