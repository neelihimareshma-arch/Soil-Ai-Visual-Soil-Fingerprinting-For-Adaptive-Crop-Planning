from django.core.management.base import BaseCommand, CommandError
from assistant.llm_service import check_gemini_health


class Command(BaseCommand):
    help = "Verify .env loading, GEMINI_API_KEY, auth mode (AI Studio vs Vertex AI), and live Gemini test reply."

    def handle(self, *args, **options):
        res = check_gemini_health()
        self.stdout.write(f".env path      : {res['env_path']}")
        self.stdout.write(f".env found     : {res['env_found']}")
        self.stdout.write(f"Key loaded     : {res['key_loaded']} ({res['masked_key']})")
        self.stdout.write(f"Backup key     : {res.get('backup_key_loaded', False)} ({res.get('backup_masked_key', '(not set)')})")
        self.stdout.write(f"Config model   : {res['configured_model']}")
        self.stdout.write(f"google-genai   : {res['google_genai_version']}")

        if res["error"]:
            self.stdout.write(f"Chosen model   : {res['working_model']}")
            self.stderr.write(self.style.ERROR(f"Status         : FAILED - {res['error']}"))
            raise CommandError("Gemini connection check failed.")

        self.stdout.write(self.style.SUCCESS(f"Key used       : {res.get('key_used') or 'primary'}"))
        self.stdout.write(self.style.SUCCESS(f"Client mode    : {res['working_mode']}"))
        self.stdout.write(self.style.SUCCESS(f"Working model  : {res['working_model']}"))
        self.stdout.write(self.style.SUCCESS(f"Test reply     : {res['test_reply']}"))
