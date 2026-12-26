import random
import time
import requests
from django.core.management.base import BaseCommand, CommandError

from thingspeak.service import get_env_thingspeak_config

THINGSPEAK_UPDATE_URL = "https://api.thingspeak.com/update"


class Command(BaseCommand):
    help = "Post realistic simulated soil & weather readings to ThingSpeak (respecting 15s free-tier rate limit)."

    def add_arguments(self, parser):
        parser.add_argument("--write-key", type=str, default="", help="Override THINGSPEAK_WRITE_KEY from .env")
        parser.add_argument("--count", type=int, default=3, help="Number of updates to push (default: 3)")
        parser.add_argument("--interval", type=int, default=16, help="Seconds between updates (minimum 15s for ThingSpeak)")
        parser.add_argument("--dry-run", action="store_true", help="Print payload without sending HTTP POST")

    def handle(self, *args, **options):
        cfg = get_env_thingspeak_config()
        write_key = (options["write_key"] or cfg["write_api_key"]).strip()
        if not write_key and not options["dry_run"]:
            raise CommandError("THINGSPEAK_WRITE_KEY is not set in .env (pass --write-key or --dry-run).")

        count = max(1, options["count"])
        interval = options["interval"]
        if interval < 15:
            self.stdout.write(self.style.WARNING("Enforcing ThingSpeak free-tier 15-second minimum interval."))
            interval = 15

        for idx in range(1, count + 1):
            payload = {
                "api_key": write_key or "DRY_RUN_KEY",
                "field1": round(random.uniform(32.0, 62.0), 1),  # Soil Moisture %
                "field2": round(random.uniform(23.0, 33.5), 1),  # Temperature C
                "field3": round(random.uniform(48.0, 78.0), 1),  # Humidity %
                "field4": round(random.uniform(6.0, 7.4), 2),    # pH
                "field5": round(random.uniform(45.0, 110.0), 1), # N
                "field6": round(random.uniform(28.0, 65.0), 1),  # P
                "field7": round(random.uniform(32.0, 72.0), 1),  # K
                "field8": round(random.uniform(60.0, 160.0), 1), # Rainfall mm
            }
            if options["dry_run"]:
                safe_log = {k: v for k, v in payload.items() if k != "api_key"}
                self.stdout.write(f"[Dry-Run {idx}/{count}] Would post: {safe_log}")
            else:
                try:
                    resp = requests.post(THINGSPEAK_UPDATE_URL, data=payload, timeout=10)
                    entry_id = resp.text.strip()
                    if resp.status_code == 200 and entry_id.isdigit() and int(entry_id) > 0:
                        self.stdout.write(
                            self.style.SUCCESS(
                                f"[{idx}/{count}] ThingSpeak entry #{entry_id} saved "
                                f"(Moisture={payload['field1']}%, Temp={payload['field2']}°C, pH={payload['field4']})"
                            )
                        )
                    else:
                        self.stdout.write(
                            self.style.ERROR(f"[{idx}/{count}] ThingSpeak rejected update (HTTP {resp.status_code}, body={entry_id})")
                        )
                except requests.RequestException as exc:
                    self.stdout.write(self.style.ERROR(f"[{idx}/{count}] Network error: {exc}"))

            if idx < count:
                time.sleep(interval)
