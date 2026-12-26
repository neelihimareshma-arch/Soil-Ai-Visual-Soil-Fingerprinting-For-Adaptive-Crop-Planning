"""Configurable validation ranges and agronomic alert rules for ThingSpeak sensor data."""

from __future__ import annotations

SENSOR_FIELDS = [
    ("soil_moisture", "Soil Moisture (%)"),
    ("temperature", "Temperature (°C)"),
    ("humidity", "Humidity (%)"),
    ("ph", "Soil pH"),
    ("N", "Nitrogen N (kg/ha)"),
    ("P", "Phosphorus P (kg/ha)"),
    ("K", "Potassium K (kg/ha)"),
    ("rainfall", "Rainfall (mm)"),
]

DEFAULT_FIELD_MAPPING = {
    "field1": "soil_moisture",
    "field2": "temperature",
    "field3": "humidity",
    "field4": "ph",
    "field5": "N",
    "field6": "P",
    "field7": "K",
    "field8": "rainfall",
}

VALID_RANGES: dict[str, tuple[float, float]] = {
    "soil_moisture": (0.0, 100.0),
    "temperature": (-20.0, 70.0),
    "humidity": (0.0, 100.0),
    "ph": (0.0, 14.0),
    "N": (0.0, 500.0),
    "P": (0.0, 500.0),
    "K": (0.0, 500.0),
    "rainfall": (0.0, 2000.0),
}

ALERT_THRESHOLDS = {
    "moisture_low": 25.0,
    "moisture_high": 85.0,
    "temp_high": 36.0,
    "temp_low": 10.0,
    "ph_min": 5.5,
    "ph_max": 7.8,
    "n_low": 35.0,
    "p_low": 20.0,
    "k_low": 20.0,
}


def evaluate_sensor_alerts(latest: dict | None) -> list[dict]:
    """Return colored alert dicts with irrigation or fertilizer advice."""
    if not latest:
        return []

    alerts: list[dict] = []
    moisture = latest.get("soil_moisture")
    temp = latest.get("temperature")
    ph = latest.get("ph")
    n_val = latest.get("N")
    p_val = latest.get("P")
    k_val = latest.get("K")

    if moisture is not None:
        if moisture < ALERT_THRESHOLDS["moisture_low"]:
            alerts.append({
                "level": "danger",
                "icon": "bi-droplet-half",
                "title": f"Low Soil Moisture ({moisture:.1f}%)",
                "advice": "Irrigate promptly via drip or furrow irrigation within 12 hours to avoid root moisture stress.",
            })
        elif moisture > ALERT_THRESHOLDS["moisture_high"]:
            alerts.append({
                "level": "warning",
                "icon": "bi-water",
                "title": f"Excess Soil Moisture ({moisture:.1f}%)",
                "advice": "Pause irrigation and inspect field drainage channels to prevent root waterlogging.",
            })

    if temp is not None:
        if temp > ALERT_THRESHOLDS["temp_high"]:
            alerts.append({
                "level": "warning",
                "icon": "bi-thermometer-sun",
                "title": f"High Ambient Temperature ({temp:.1f}°C)",
                "advice": "Schedule irrigation during early morning or evening and apply organic mulch to conserve moisture.",
            })
        elif temp < ALERT_THRESHOLDS["temp_low"]:
            alerts.append({
                "level": "info",
                "icon": "bi-thermometer-snow",
                "title": f"Low Temperature ({temp:.1f}°C)",
                "advice": "Delay cold-sensitive sowing or protect seedlings against chilly night winds.",
            })

    if ph is not None:
        if ph < ALERT_THRESHOLDS["ph_min"]:
            alerts.append({
                "level": "danger",
                "icon": "bi-exclamation-triangle-fill",
                "title": f"Acidic Soil pH ({ph:.2f})",
                "advice": "Apply agricultural lime (CaCO3) based on buffer pH and incorporate well before fertilizer application.",
            })
        elif ph > ALERT_THRESHOLDS["ph_max"]:
            alerts.append({
                "level": "warning",
                "icon": "bi-exclamation-circle-fill",
                "title": f"Alkaline Soil pH ({ph:.2f})",
                "advice": "Apply agricultural gypsum or elemental sulfur with well-decomposed compost to improve nutrient availability.",
            })

    low_npk = []
    if n_val is not None and n_val < ALERT_THRESHOLDS["n_low"]:
        low_npk.append(f"N={n_val:.0f}")
    if p_val is not None and p_val < ALERT_THRESHOLDS["p_low"]:
        low_npk.append(f"P={p_val:.0f}")
    if k_val is not None and k_val < ALERT_THRESHOLDS["k_low"]:
        low_npk.append(f"K={k_val:.0f}")
    if low_npk:
        alerts.append({
            "level": "info",
            "icon": "bi-bag-plus-fill",
            "title": f"Low Nutrient Levels ({', '.join(low_npk)} kg/ha)",
            "advice": "Supplement basal NPK (urea/DAP/MOP or organic compost) tailored to your target crop before sowing.",
        })

    if not alerts:
        alerts.append({
            "level": "success",
            "icon": "bi-check-circle-fill",
            "title": "Optimal Sensor Conditions",
            "advice": "Moisture, temperature, pH, and NPK levels are currently within favorable agronomic thresholds.",
        })
    return alerts
