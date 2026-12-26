"""
Rule-based offline/static agronomic answer generator for SoilPrint AI.
Used only when no Gemini API key works or all live AI attempts fail.
Supports English (en-US), Telugu (te-IN), and Hindi (hi-IN), and falls back to
English with a clear notice for other languages.
"""

from __future__ import annotations

import logging

from predictions.models import SoilPrediction

logger = logging.getLogger(__name__)

SUPPORTED_OFFLINE_LANGS = {"en", "te", "hi"}

LANGUAGE_LABELS = {
    "ta-IN": "Tamil",
    "kn-IN": "Kannada",
    "ml-IN": "Malayalam",
    "mr-IN": "Marathi",
    "bn-IN": "Bengali",
}


def _lang_bucket(preferred_lang: str | None) -> tuple[str, str | None]:
    raw = (preferred_lang or "en-US").strip()
    short = raw.split("-")[0].lower()
    if short in SUPPORTED_OFFLINE_LANGS:
        return short, None
    return "en", LANGUAGE_LABELS.get(raw, raw or "the selected language")


def _detect_topic(message: str) -> str:
    msg = (message or "").lower().strip()
    if not msg:
        return "default"

    keyword_groups = [
        ("how_to_use", (
            "how to use", "how do i", "help", "guide", "tutorial", "use the app",
            "upload", "webcam", "camera", "pdf", "report",
            "ఎలా వాడాలి", "సహాయం", "कैसे उपयोग", "कैसे इस्तेमाल", "मदद", "सहायता",
        )),
        ("ph", (
            "ph", "acid", "acidic", "alkaline", "lime", "gypsum",
            "పిహెచ్", "ఆమ్ల", "క్షార", "पीएच", "अम्लीय", "क्षारीय",
        )),
        ("sensors", (
            "sensor", "thingspeak", "iot", "live reading", "readings", "moisture",
            "temperature", "humidity", "rainfall", "weather",
            "సెన్సార్", "సెన్సర్", "ఉష్ణోగ్రత", "వర్షం", "सेंसर", "तापमान", "बारिश",
        )),
        ("fertilizer", (
            "fertilizer", "fertiliser", "nutrient", "npk", "nitrogen", "phosphorus",
            "potassium", "urea", "dap", "manure", "compost",
            "ఎరువు", "ఎరువులు", "నత్రజని", "భాస్వరం", "పొటాష్",
            "खाद", "उर्वरक", "पोषक", "नाइट्रोजन", "फॉस्फोरस", "पोटाश",
        )),
        ("irrigation", (
            "irrigation", "irrigate", "water", "watering", "drip", "sprinkler",
            "నీరు", "నీటి", "తడి", "తడులు", "సాగునీరు",
            "सिंचाई", "पानी",
        )),
        ("crop", (
            "which crop", "what crop", "crop", "grow", "plant", "sow", "recommend",
            "suitable", "best crop", "yield", "harvest",
            "పంట", "పంటలు", "వేయాలి", "सागु", "సాగు",
            "फसल", "उगा", "बुवाई", "बोना",
        )),
        ("soil_type", (
            "soil type", "what soil", "my soil", "explain soil", "about soil",
            "fingerprint", "texture", "alluvial", "black", "red", "clay",
            "sandy", "loamy", "laterite", "arid", "mountain", "yellow",
            "నేల", "మట్టి", "నేల రకం", "मिट्टी", "मृदा",
        )),
    ]

    for topic, words in keyword_groups:
        if any(w in msg for w in words):
            return topic
    return "default"


def _fetch_latest_sensor(user) -> dict | None:
    try:
        from thingspeak.service import get_farmer_sensor_payload

        payload = get_farmer_sensor_payload(user, results=5)
        if payload.get("ok") and payload.get("latest"):
            return {
                "channel_name": payload.get("channel_name") or "ThingSpeak",
                "status_label": payload.get("status_label") or "",
                "last_updated": payload.get("last_updated_display") or "",
                **payload["latest"],
            }
    except Exception as exc:
        logger.debug("Static answer skipping ThingSpeak fetch: %s", exc)
    return None


def _format_top_crops(pred: SoilPrediction | None) -> str:
    if not pred:
        return ""
    items = pred.top_crops or []
    parts = [f"{c.get('crop')} ({c.get('score')}%)" for c in items[:3] if c.get("crop")]
    return ", ".join(parts) or pred.recommended_crop


def _ph_advice(ph_val: float | None, lang: str) -> str:
    if ph_val is None:
        if lang == "te":
            return "ప్రస్తుతం మీ నేల pH విలువ నమోదు కాలేదు. నేల పరీక్ష లేదా మాన్యువల్ అంచనా ద్వారా pH నమోదు చేయండి."
        if lang == "hi":
            return "अभी आपकी मिट्टी का pH मान दर्ज नहीं है। कृपया मिट्टी जांच या मैनुअल प्रेडिक्शन में pH जोड़ें।"
        return "No soil pH value is recorded yet. Run a soil detection or manual NPK prediction to record pH."

    if ph_val < 5.8:
        if lang == "te":
            return f"మీ నేల pH {ph_val:.2f} (ఆమ్ల గుణం). పోషకాలు సరిగ్గా అందడానికి విత్తడానికి ముందు ఎకరాకు సుమారు 80–120 కిలోల వ్యవసాయ సున్నం (lime) మరియు సేంద్రియ ఎరువు కలపండి."
        if lang == "hi":
            return f"आपकी मिट्टी का pH {ph_val:.2f} (अम्लीय) है। बेहतर पोषक तत्व उपलब्धता के लिए बुवाई से पहले कृषि चूना (200–300 किग्रा/हेक्टेयर) और कम्पोस्ट मिलाएं।"
        return f"Your soil pH is {ph_val:.2f} (acidic). Apply agricultural lime (200-300 kg/ha) and organic compost before sowing to improve nutrient uptake."
    if ph_val > 7.8:
        if lang == "te":
            return f"మీ నేల pH {ph_val:.2f} (క్షార గుణం). నేల సమతుల్యత కోసం జిప్సం మరియు బాగా కుళ్లిన పశువుల ఎరువు/కంపోస్ట్ వాడండి."
        if lang == "hi":
            return f"आपकी मिट्टी का pH {ph_val:.2f} (क्षारीय) है। संतुलन सुधारने के लिए जिप्सम और अच्छी तरह सड़ी गोबर की खाद या कम्पोस्ट मिलाएं।"
        return f"Your soil pH is {ph_val:.2f} (alkaline). Incorporate gypsum and well-rotted organic compost to improve micronutrient availability."

    if lang == "te":
        return f"మీ నేల pH {ph_val:.2f} చాలా పంటలకు అనుకూలమైన సమతుల్య స్థాయిలో (6.0–7.5 మధ్య) ఉంది."
    if lang == "hi":
        return f"आपकी मिट्टी का pH {ph_val:.2f} अधिकतर फसलों के लिए उपयुक्त संतुलित सीमा में है।"
    return f"Your soil pH is {ph_val:.2f}, which is within the optimal nutrient uptake range for most crops."


def _sensor_summary(sensor: dict | None, lang: str) -> str:
    if not sensor:
        if lang == "te":
            return "ప్రస్తుతం లైవ్ ThingSpeak సెన్సార్ రీడింగ్స్ అందుబాటులో లేవు. Live Sensors పేజీలో Demo Data ఆన్ చేయవచ్చు లేదా ఛానల్‌ను కనెక్ట్ చేయండి."
        if lang == "hi":
            return "अभी लाइव ThingSpeak सेंसर डेटा उपलब्ध नहीं है। आप Live Sensors पेज पर Demo Data चालू कर सकते हैं या चैनल जोड़ सकते हैं।"
        return "No live ThingSpeak sensor readings are available right now. You can enable Demo Data on the Live Sensors page or configure a ThingSpeak channel."

    m = sensor.get("soil_moisture")
    t = sensor.get("temperature")
    h = sensor.get("humidity")
    ph = sensor.get("ph")
    n, p, k = sensor.get("N"), sensor.get("P"), sensor.get("K")
    rain = sensor.get("rainfall")
    ch = sensor.get("channel_name")

    if lang == "te":
        return (
            f"లైవ్ సెన్సార్ ({ch} - {sensor.get('status_label')}): "
            f"నేల తేమ {m}%, ఉష్ణోగ్రత {t}°C, గాలి తేమ {h}%, pH {ph}, "
            f"NPK: {n}/{p}/{k} kg/ha, వర్షపాతం {rain} mm."
        )
    if lang == "hi":
        return (
            f"लाइव सेंसर ({ch} - {sensor.get('status_label')}): "
            f"मिट्टी की नमी {m}%, तापमान {t}°C, आर्द्रता {h}%, pH {ph}, "
            f"NPK: {n}/{p}/{k} kg/ha, वर्षा {rain} mm."
        )
    return (
        f"Live sensors ({ch} - {sensor.get('status_label')}): "
        f"Soil Moisture {m}%, Temperature {t} C, Humidity {h}%, pH {ph}, "
        f"N/P/K {n}/{p}/{k} kg/ha, Rainfall {rain} mm."
    )


def generate_static_answer(user, message: str, preferred_lang: str = "en-US") -> str:
    """
    Generate a rule-based offline answer using the user's latest SoilPrediction
    and latest ThingSpeak sensor readings.
    """
    lang, unsupported_label = _lang_bucket(preferred_lang)
    topic = _detect_topic(message)

    pred = SoilPrediction.objects.filter(user=user).first() if user and getattr(user, "is_authenticated", False) else None
    sensor = _fetch_latest_sensor(user) if user and getattr(user, "is_authenticated", False) else None

    adv = (pred.advisory or {}) if pred else {}
    top_crops_str = _format_top_crops(pred)
    ph_val = pred.ph if pred else (sensor.get("ph") if sensor else None)
    try:
        ph_val = float(ph_val) if ph_val is not None else None
    except (TypeError, ValueError):
        ph_val = None

    if lang == "te":
        body = _render_telugu(topic, pred, sensor, adv, top_crops_str, ph_val)
    elif lang == "hi":
        body = _render_hindi(topic, pred, sensor, adv, top_crops_str, ph_val)
    else:
        body = _render_english(topic, pred, sensor, adv, top_crops_str, ph_val)

    if unsupported_label:
        notice = (
            f"Offline answers are currently available in English, Telugu, and Hindi "
            f"(not yet in {unsupported_label}), so here is your answer in English:\n\n"
        )
        return notice + body
    return body


def _render_english(topic, pred, sensor, adv, top_crops_str, ph_val) -> str:
    sensor_note = f" {_sensor_summary(sensor, 'en')}" if sensor else ""

    if topic == "crop":
        if pred:
            return (
                f"Based on your latest {pred.soil_type} scan ({pred.confidence:.1f}% confidence), "
                f"the best crop is {pred.recommended_crop}. Top suitable crops: {top_crops_str}. "
                f"Recommended sowing window: {adv.get('season') or 'Check local Kharif/Rabi schedule.'}"
                f"{sensor_note}"
            )
        if sensor:
            return (
                f"You do not have a soil prediction saved yet. {_sensor_summary(sensor, 'en')} "
                "Open Live Sensors and click 'Predict crop from sensors' or upload a soil photo in Detect Soil."
            )
        return (
            "No soil prediction is recorded yet. Upload a soil photo in Detect Soil or enter NPK values in Manual Predict "
            "to get personalized top 3 crop recommendations."
        )

    if topic == "fertilizer":
        if pred:
            fert = adv.get("fertilizer") or "Apply balanced NPK and organic compost based on soil testing."
            return (
                f"For your {pred.soil_type} ({pred.confidence:.1f}% confidence) and recommended crop {pred.recommended_crop} "
                f"(current N={pred.nitrogen:.1f}, P={pred.phosphorus:.1f}, K={pred.potassium:.1f} kg/ha): {fert}"
                f"{sensor_note}"
            )
        return (
            "General fertilizer guidance: apply balanced NPK in split doses with 5-10 t/ha well-rotted compost/FYM. "
            "Run a soil scan or manual NPK prediction for crop-specific fertilizer doses."
            f"{sensor_note}"
        )

    if topic == "irrigation":
        if pred:
            irr = adv.get("irrigation") or "Irrigate at critical growth stages and avoid waterlogging."
            return (
                f"Irrigation plan for {pred.recommended_crop} on {pred.soil_type} ({pred.confidence:.1f}% confidence): {irr}"
                f"{sensor_note}"
            )
        return (
            "General irrigation advice: irrigate during vegetative, flowering, and grain-filling stages; avoid standing water "
            "unless growing rice. Run a soil detection for crop-specific irrigation scheduling."
            f"{sensor_note}"
        )

    if topic == "soil_type":
        if pred:
            notes = adv.get("soil_notes") or f"{pred.crop_soil_type} soil group."
            return (
                f"Your latest detected soil is {pred.soil_type} ({pred.confidence:.1f}% confidence, crop soil group: {pred.crop_soil_type}). "
                f"{notes} Top crop fit: {top_crops_str}."
                f"{sensor_note}"
            )
        return (
            "SoilPrint classifies soil photos into Alluvial, Black, Clay, Red, Laterite, Loamy, Sandy, Arid, Mountain, or Yellow soils. "
            "Upload a daylight topsoil photo on the Detect Soil page to view your soil type and visual fingerprint."
        )

    if topic == "ph":
        return _ph_advice(ph_val, "en")

    if topic == "sensors":
        return _sensor_summary(sensor, "en")

    if topic == "how_to_use":
        return (
            "How to use SoilPrint: 1) Go to Detect Soil to upload a topsoil photo or capture via webcam/IP camera. "
            "2) Review your soil type, confidence, visual fingerprint, top 3 crops, and fertilizer/irrigation advice, or download the PDF report. "
            "3) Use Manual Predict to test custom NPK values or Live Sensors to predict directly from ThingSpeak readings."
        )

    # Default friendly answer with suggested questions
    ctx = ""
    if pred:
        ctx = f"Your latest result is {pred.soil_type} ({pred.confidence:.1f}% confidence) with top crop {pred.recommended_crop}. "
    elif sensor:
        ctx = _sensor_summary(sensor, "en") + " "
    return (
        f"{ctx}You can ask me: "
        "1) Which crop should I grow? "
        "2) What fertilizer schedule should I follow? "
        "3) How should I plan irrigation? "
        "4) Explain my soil type and pH, or check live sensor values."
    )


def _render_telugu(topic, pred, sensor, adv, top_crops_str, ph_val) -> str:
    sensor_note = f" {_sensor_summary(sensor, 'te')}" if sensor else ""

    if topic == "crop":
        if pred:
            return (
                f"మీ తాజా {pred.soil_type} పరీక్ష ({pred.confidence:.1f}% నమ్మకం) ప్రకారం "
                f"ఉత్తమమైన పంట {pred.recommended_crop}. అనుకూలమైన పంటలు: {top_crops_str}. "
                f"విత్తే కాలం: {adv.get('season') or 'స్థానిక ఖరీఫ్/రబీ కాలాన్ని అనుసరించండి.'}"
                f"{sensor_note}"
            )
        return (
            "ఇంకా నేల పరీక్ష ఫలితం నమోదు కాలేదు. Detect Soil పేజీలో నేల ఫోటో అప్‌లోడ్ చేయండి లేదా Manual Predict లో NPK వివరాలు నమోదు చేయండి."
            f"{sensor_note}"
        )

    if topic == "fertilizer":
        if pred:
            fert = adv.get("fertilizer") or "నేల పరీక్ష ప్రకారం సమతుల్య NPK ఎరువులు మరియు సేంద్రియ ఎరువు వేయండి."
            return (
                f"మీ {pred.soil_type} ({pred.confidence:.1f}% నమ్మకం) మరియు {pred.recommended_crop} పంటకు "
                f"(N={pred.nitrogen:.1f}, P={pred.phosphorus:.1f}, K={pred.potassium:.1f} kg/ha): {fert}"
                f"{sensor_note}"
            )
        return (
            "సాధారణ ఎరువుల సూచన: సమతుల్య NPK ఎరువులను విడతల వారీగా ఎకరాకు సేంద్రియ కంపోస్ట్‌తో కలిపి వేయండి. "
            "ఖచ్చితమైన మోతాదు కోసం ముందుగా నేల పరీక్ష చేయండి."
            f"{sensor_note}"
        )

    if topic == "irrigation":
        if pred:
            irr = adv.get("irrigation") or "పంట కీలక దశల్లో తగినంత నీరు అందించి నీరు నిలవకుండా చూడండి."
            return (
                f"{pred.soil_type} నేలలో {pred.recommended_crop} పంటకు సాగునీటి సూచన: {irr}"
                f"{sensor_note}"
            )
        return (
            "సాగునీటి సూచన: మొలక, పూత మరియు గింజ పట్టే దశల్లో సమయానికి నీరు పెట్టండి; అధిక నీరు నిలవకుండా జాగ్రత్త వహించండి."
            f"{sensor_note}"
        )

    if topic == "soil_type":
        if pred:
            notes = adv.get("soil_notes") or f"{pred.crop_soil_type} నేల వర్గం."
            return (
                f"మీ తాజాగా గుర్తించిన నేల రకం {pred.soil_type} ({pred.confidence:.1f}% నమ్మకం, వర్గం: {pred.crop_soil_type}). "
                f"{notes} అనుకూలమైన పంటలు: {top_crops_str}."
                f"{sensor_note}"
            )
        return (
            "పగటి వెలుతురులో తీసిన నేల ఫోటోను Detect Soil పేజీలో అప్‌లోడ్ చేసి మీ నేల రకం మరియు విజువల్ ఫింగర్‌ప్రింట్ చూడండి."
        )

    if topic == "ph":
        return _ph_advice(ph_val, "te")

    if topic == "sensors":
        return _sensor_summary(sensor, "te")

    if topic == "how_to_use":
        return (
            "SoilPrint ఎలా వాడాలి: 1) Detect Soil లో నేల ఫోటో అప్‌లోడ్ చేయండి లేదా కెమెరాతో తీయండి. "
            "2) నేల రకం, నమ్మకం శాతం, టాప్ 3 పంటలు, ఎరువులు మరియు సాగునీటి ప్రణాళిక చూసి PDF డౌన్‌లోడ్ చేసుకోండి. "
            "3) Manual Predict లేదా Live Sensors ద్వారా కూడా పంట సలహా పొందవచ్చు."
        )

    ctx = ""
    if pred:
        ctx = f"మీ తాజా ఫలితం: {pred.soil_type} ({pred.confidence:.1f}%), ఉత్తమ పంట: {pred.recommended_crop}. "
    elif sensor:
        ctx = _sensor_summary(sensor, "te") + " "
    return (
        f"{ctx}మీరు నన్ను ఈ ప్రశ్నలు అడగవచ్చు: "
        "1) నా నేలకు ఏ పంట వేయాలి? "
        "2) ఏ ఎరువులు వేయాలి? "
        "3) సాగునీరు ఎలా పెట్టాలి? "
        "4) నా నేల రకం, pH లేదా లైవ్ సెన్సార్ విలువలు చెప్పండి."
    )


def _render_hindi(topic, pred, sensor, adv, top_crops_str, ph_val) -> str:
    sensor_note = f" {_sensor_summary(sensor, 'hi')}" if sensor else ""

    if topic == "crop":
        if pred:
            return (
                f"आपकी नवीनतम {pred.soil_type} जांच ({pred.confidence:.1f}% विश्वास) के अनुसार "
                f"सबसे उपयुक्त फसल {pred.recommended_crop} है। शीर्ष उपयुक्त फसलें: {top_crops_str}। "
                f"बुवाई का समय: {adv.get('season') or 'स्थानीय खरीफ/रबी कैलेंडर के अनुसार बुवाई करें।'}"
                f"{sensor_note}"
            )
        return (
            "अभी कोई मिट्टी जांच परिणाम सहेजा नहीं गया है। Detect Soil पेज पर मिट्टी की फोटो अपलोड करें या Manual Predict में NPK मान दर्ज करें।"
            f"{sensor_note}"
        )

    if topic == "fertilizer":
        if pred:
            fert = adv.get("fertilizer") or "मिट्टी परीक्षण के अनुसार संतुलित NPK और जैविक खाद डालें।"
            return (
                f"आपकी {pred.soil_type} ({pred.confidence:.1f}% विश्वास) और फसल {pred.recommended_crop} के लिए "
                f"(N={pred.nitrogen:.1f}, P={pred.phosphorus:.1f}, K={pred.potassium:.1f} kg/ha): {fert}"
                f"{sensor_note}"
            )
        return (
            "सामान्य उर्वरक सलाह: संतुलित NPK को किश्तों में और 5–10 टन/हेक्टेयर सड़ी गोबर खाद/कम्पोस्ट के साथ दें। "
            "सटीक मात्रा के लिए Detect Soil या Manual Predict चलाएं।"
            f"{sensor_note}"
        )

    if topic == "irrigation":
        if pred:
            irr = adv.get("irrigation") or "फसल की मुख्य अवस्थाओं पर सिंचाई करें और जलभराव से बचें।"
            return (
                f"{pred.soil_type} में {pred.recommended_crop} के लिए सिंचाई योजना: {irr}"
                f"{sensor_note}"
            )
        return (
            "सामान्य सिंचाई सलाह: वानस्पतिक बढ़वार, फूल आने और दाना भरने की अवस्था में हल्की सिंचाई करें और खेत में पानी न रुकने दें।"
            f"{sensor_note}"
        )

    if topic == "soil_type":
        if pred:
            notes = adv.get("soil_notes") or f"{pred.crop_soil_type} मिट्टी वर्ग।"
            return (
                f"आपकी पहचानी गई मिट्टी {pred.soil_type} है ({pred.confidence:.1f}% विश्वास, वर्ग: {pred.crop_soil_type})। "
                f"{notes} उपयुक्त फसलें: {top_crops_str}।"
                f"{sensor_note}"
            )
        return (
            "दिन की रोशनी में मिट्टी की फोटो Detect Soil पेज पर अपलोड करें ताकि मिट्टी का प्रकार और विजुअल फिंगरप्रिंट देखा जा सके।"
        )

    if topic == "ph":
        return _ph_advice(ph_val, "hi")

    if topic == "sensors":
        return _sensor_summary(sensor, "hi")

    if topic == "how_to_use":
        return (
            "SoilPrint उपयोग करने का तरीका: 1) Detect Soil में मिट्टी की फोटो अपलोड करें या कैमरे से लें। "
            "2) मिट्टी का प्रकार, विश्वास प्रतिशत, शीर्ष 3 फसलें, खाद और सिंचाई सलाह देखें या PDF रिपोर्ट डाउनलोड करें। "
            "3) कस्टम NPK के लिए Manual Predict और सेंसर डेटा के लिए Live Sensors का उपयोग करें।"
        )

    ctx = ""
    if pred:
        ctx = f"आपका नवीनतम परिणाम {pred.soil_type} ({pred.confidence:.1f}%) और मुख्य फसल {pred.recommended_crop} है। "
    elif sensor:
        ctx = _sensor_summary(sensor, "hi") + " "
    return (
        f"{ctx}आप मुझसे यह प्रश्न पूछ सकते हैं: "
        "1) मुझे कौन सी फसल उगानी चाहिए? "
        "2) कौन सा उर्वरक/खाद डालें? "
        "3) सिंचाई की योजना क्या हो? "
        "4) मेरी मिट्टी का प्रकार, pH या लाइव सेंसर मान बताएं।"
    )
