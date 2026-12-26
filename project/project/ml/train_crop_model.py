"""RandomForest crop recommendation training pipeline."""

from __future__ import annotations

from pathlib import Path
import joblib
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, classification_report
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import LabelEncoder

from .data_loader import load_crop_dataset


def train_crop_recommender(crop_csv: Path, models_dir: Path) -> dict:
    """Train RandomForest crop recommender on (soil_type, N, P, K, pH, rainfall, temperature)."""
    models_dir = Path(models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)

    df = load_crop_dataset(crop_csv)
    soil_encoder = LabelEncoder()
    crop_encoder = LabelEncoder()

    df["soil_encoded"] = soil_encoder.fit_transform(df["soil_type"].astype(str).str.strip())
    y = crop_encoder.fit_transform(df["crop"].astype(str).str.strip())

    feature_cols = ["soil_encoded", "N", "P", "K", "pH", "rainfall", "temperature"]
    X = df[feature_cols].astype(float).values

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.20, random_state=42, stratify=y
    )

    rf = RandomForestClassifier(
        n_estimators=200,
        max_depth=16,
        min_samples_split=3,
        random_state=42,
        n_jobs=-1,
    )
    rf.fit(X_train, y_train)
    y_pred = rf.predict(X_test)
    crop_acc = float(accuracy_score(y_test, y_pred))
    crop_report = classification_report(
        y_test,
        y_pred,
        target_names=list(crop_encoder.classes_),
        output_dict=True,
        zero_division=0,
    )

    print(f"Crop Recommender Test Accuracy: {crop_acc:.4f}")
    print(classification_report(y_test, y_pred, target_names=list(crop_encoder.classes_), zero_division=0))

    joblib.dump(rf, models_dir / "crop_model.pkl")
    feature_names = ["soil_type", "N", "P", "K", "pH", "rainfall", "temperature"]
    encoders_bundle = {
        "soil_encoder": soil_encoder,
        "crop_encoder": crop_encoder,
        "feature_cols": feature_names,
        "soil_classes": list(soil_encoder.classes_),
        "crop_classes": list(crop_encoder.classes_),
    }
    joblib.dump(encoders_bundle, models_dir / "encoders.pkl")

    return {
        "crop_test_accuracy": round(crop_acc, 4),
        "num_rows": int(len(df)),
        "soil_classes": list(soil_encoder.classes_),
        "crop_classes": list(crop_encoder.classes_),
        "crop_classification_report": crop_report,
        "feature_importances": {
            name: round(float(imp), 4)
            for name, imp in zip(feature_names, rf.feature_importances_)
        },
    }
