# Visual Soil Fingerprinting for Adaptive Crop Planning (`SoilPrint`)

An end-to-end Django + Deep Learning + ThingSpeak IoT + Gemini AI Voice Assistant web application and PWA for adaptive crop planning.

---

## Python Requirement (Important)
- **Use Python 3.11 or 3.12** (TensorFlow 2.22 does **not** support Python 3.14).
- Create your virtual environment explicitly with `py -3.11 -m venv venv`.

---

## Project Structure

```
project/
├── manage.py
├── requirements.txt
├── .env.example
├── download_datasets.py
├── train_model.py               # Offline CLI wrapper calling /ml
├── ml/                          # Modular ML package (offline training + inference)
│   ├── config.py                # SOIL_PROFILES, SOIL_CROP_PRIOR
│   ├── data_loader.py           # Image (224x224) & crop CSV loader + splits
│   ├── features.py              # HSV/RGB dominant colors, GLCM/LBP texture, radar, advisory
│   ├── train_soil_model.py      # MobileNetV2 transfer-learning classifier
│   ├── train_crop_model.py      # RandomForest crop recommender
│   ├── evaluate.py              # Accuracy, confusion matrix, classification report & plots
│   ├── predict.py               # Startup model cache, predict_image(), recommend_crops()
│   └── train_model.ipynb        # Google Colab-ready notebook
├── media/models/                # soil_model.h5, class_names.json, crop_model.pkl, encoders.pkl
├── soilprint/                   # Django settings & root URLs (.env via python-dotenv)
├── accounts/                    # Custom User (Admin/Farmer), optional unique email, DRF Token Auth
├── thingspeak/                  # ThingSpeak REST API client, Live Sensors page, Admin Sensors console
├── iot_firmware/                # ESP32 ThingSpeak Arduino sketch & sensor wiring guide
├── predictions/                 # Farmer dashboard, visual detection, manual predict, PDF reports
├── adminpanel/                  # Users management & prediction logs
├── assistant/                   # Dynamic Google Gemini AI Voice Assistant (with sensor context)
├── static/                      # Multi-color glassmorphism CSS, JS, PWA manifest & service worker
└── templates/
```

---

## Setup & Exact Run Commands (Windows PowerShell)

1. **Create and activate a Python 3.11 virtual environment**:
   ```powershell
   cd C:\Users\katak\OneDrive\Desktop\project
   py -3.11 -m venv venv
   .\venv\Scripts\Activate.ps1
   ```

2. **Install dependencies**:
   ```powershell
   pip install -r requirements.txt
   ```

3. **Configure environment variables**:
   ```powershell
   copy .env.example .env
   ```
   Edit `.env` and set:
   - `SECRET_KEY=<your-random-secret-key>`
   - `DEBUG=True`
   - `GEMINI_API_KEY=<your-primary-google-ai-studio-or-vertex-express-key>` (or `GOOGLE_API_KEY`)
   - `GEMINI_API_KEY_2=<optional-backup-gemini-api-key>` (used automatically if primary fails with auth, permission, or quota error)
   - `GEMINI_MODEL=gemini-3.5-flash-lite`
   - `THINGSPEAK_CHANNEL_ID=<optional-default-channel-id>`
   - `THINGSPEAK_READ_KEY=<optional-private-read-key>`
   - `THINGSPEAK_WRITE_KEY=<optional-write-key-for-simulator>`
   - `THINGSPEAK_OFFLINE_MINUTES=5`

4. **Pre-trained ML Models (`media/models/`)**:
   Models are trained **offline** outside the web app using `/ml` (`py train_model.py`, `py manage.py train_models --epochs 8`, or Google Colab via `ml/train_model.ipynb`), and the exported files (`soil_model.h5`, `class_names.json`, `crop_model.pkl`, `encoders.pkl`) are placed into `media/models/`.

5. **Run migrations, seed demo data, check, and start the server**:
   ```powershell
   py manage.py makemigrations
   py manage.py migrate
   py manage.py create_demo_data
   py manage.py check
   py manage.py check_gemini
   py manage.py runserver
   ```

---

## ThingSpeak Cloud Sensor Setup & Simulator

1. **Create a ThingSpeak Channel** with fields 1–8 mapped to Soil Moisture, Temperature, Humidity, Soil pH, Nitrogen (N), Phosphorus (P), Potassium (K), and Rainfall (customizable in Admin).
2. **Admin -> Sensors (`/adminpanel/sensors/`)**:
   - Add channels (with optional private Read API Key stored server-side only), assign each channel to a specific Farmer or set **Shared Default**, customize `field1–field8` mappings, and click **Test Connection** to verify live readings or troubleshoot errors.
   - Or configure `THINGSPEAK_CHANNEL_ID` and `THINGSPEAK_READ_KEY` in `.env` as the automatic fallback.
3. **Simulate Readings Without Hardware**:
   ```powershell
   py manage.py simulate_thingspeak --count 5 --interval 16
   ```
   *(Honors ThingSpeak's 15-second free-tier update interval. Farmers can also toggle **Use Demo Data** directly on the **Live Sensors** page when testing locally.)*
4. **Hardware Wiring**:
   See [iot_firmware/README.md](iot_firmware/README.md) and [iot_firmware/esp32_thingspeak.ino](iot_firmware/esp32_thingspeak.ino) for the ESP32 + DHT22 + capacitive moisture + pH + RS485 NPK wiring guide.

---

## Open in Browser

- App Home: `http://127.0.0.1:8000/`
- Farmer Login (`farmer` / `farmer123` or email): `http://127.0.0.1:8000/accounts/login/`
- Farmer Live Sensors: `http://127.0.0.1:8000/sensors/`
- Admin Login (`admin` / `admin123`, redirects to **Admin Dashboard**): `http://127.0.0.1:8000/adminpanel/login/`
- Admin Datasets Library (folder, `.zip`, PDF/Word upload for storage & viewing only): `http://127.0.0.1:8000/adminpanel/datasets/`

---

## Unit Tests

```powershell
py manage.py test
```

---

## Gemini Assistant Diagnostics

The assistant uses the `google-genai` SDK with two-key resilience and a rule-based static fallback (`assistant/static_answers.py`):

- **`GEMINI_API_KEY`** (primary; `GOOGLE_API_KEY` is also accepted) and **`GEMINI_API_KEY_2`** (optional backup) are read from `.env` at request time. If the primary key fails with an authentication, permission, or quota error, SoilPrint retries once with `GEMINI_API_KEY_2`.
- **`GEMINI_MODEL`** selects the preferred model (for example `gemini-3.5-flash-lite`). If the configured model is retired or unavailable, the assistant discovers available `generateContent` models via `models.list()`, preferring Flash models.
- AI Studio keys beginning with `AIza` use the AI Studio client, while Vertex AI express-mode keys beginning with `AQ.` try the Vertex client first and fall back to AI Studio if authentication/permission fails.
- If no key works or every API attempt fails, the assistant returns a rule-based **Offline answer** grounded in the farmer's latest `SoilPrediction` and ThingSpeak sensor readings (in English, Telugu, or Hindi, and English with a notice for other languages).
- Keep keys only in `.env`; diagnostic output shows only masked keys (first 4 and last 2 characters) and keys are never sent to the browser.

Run the live diagnostic from the directory containing `manage.py`:

```powershell
python manage.py check_gemini
```

It reports `.env` discovery, masked primary and backup key status, installed `google-genai` version, which key slot/client mode/model succeeded, and a real hello test. On failure it prints the exact exception text with secrets redacted.

## SoilPrint UI Design Notes

The shared visual system lives in `static/css/style.css` and is applied through `templates/base.html`. It uses a forest green primary, warm earth and terracotta accents, sky blue and sunrise gold highlights, and a soft cream light theme with a matching persisted dark theme. The original fingerprint-and-leaf mark is `static/icons/soilprint-mark.svg`; interface and heading type use DM Sans and Space Grotesk with system fallbacks.

Core CSS tokens:

| Token | Purpose |
| --- | --- |
| `--sp-primary`, `--sp-primary-dark` | Forest green actions and navigation |
| `--sp-earth`, `--sp-orange` | Soil brown and terracotta accents |
| `--sp-sky`, `--sp-gold`, `--sp-purple` | Charts and secondary highlights |
| `--sp-bg`, `--sp-soft` | Page and soft surface backgrounds |
| `--sp-surface`, `--sp-surface-solid`, `--sp-border` | Cards, forms, and boundaries |
| `--sp-font-body`, `--sp-font-display` | Interface and heading font stacks |

Light/dark choice is stored in `localStorage` under `soilprint_theme`. The app honors reduced-motion preferences and pauses decorative motion when its section is off-screen or the browser tab is hidden.
