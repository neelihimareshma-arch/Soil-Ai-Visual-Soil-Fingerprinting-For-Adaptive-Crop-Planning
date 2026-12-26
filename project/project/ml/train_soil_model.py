"""MobileNetV2 transfer-learning soil classifier training pipeline."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable, Optional

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
os.environ.setdefault("TF_ENABLE_ONEDNN_OPTS", "0")

import numpy as np
from tensorflow import keras
from tensorflow.keras import layers

from .data_loader import load_soil_dataset, split_soil_dataset
from .evaluate import evaluate_soil_classifier, save_training_plots


def build_mobilenet_classifier(num_classes: int) -> tuple[keras.Model, str]:
    """Build MobileNetV2 transfer-learning classifier with augmentation and CNN embedding layer."""
    inputs = keras.Input(shape=(224, 224, 3), name="soil_image")
    x = layers.RandomFlip("horizontal_and_vertical")(inputs)
    x = layers.RandomRotation(0.15)(x)
    x = layers.RandomContrast(0.15)(x)
    x = layers.Rescaling(1.0 / 127.5, offset=-1.0)(x)

    weights_source = "imagenet"
    try:
        base_model = keras.applications.MobileNetV2(
            input_shape=(224, 224, 3),
            include_top=False,
            weights="imagenet",
        )
        base_model.trainable = False
    except Exception as exc:
        print(f"[WARN] Could not load ImageNet weights ({exc}); initializing MobileNetV2 from scratch.")
        weights_source = "scratch"
        base_model = keras.applications.MobileNetV2(
            input_shape=(224, 224, 3),
            include_top=False,
            weights=None,
        )
        base_model.trainable = True

    x = base_model(x, training=(weights_source == "scratch"))
    embeddings = layers.GlobalAveragePooling2D(name="cnn_embedding")(x)
    x = layers.Dropout(0.3)(embeddings)
    x = layers.Dense(128, activation="relu", name="fingerprint_dense")(x)
    x = layers.Dropout(0.2)(x)
    outputs = layers.Dense(num_classes, activation="softmax", name="soil_class")(x)

    model = keras.Model(inputs=inputs, outputs=outputs)
    lr = 1e-3 if weights_source == "imagenet" else 5e-4
    model.compile(
        optimizer=keras.optimizers.Adam(learning_rate=lr),
        loss="sparse_categorical_crossentropy",
        metrics=["accuracy"],
    )
    return model, weights_source


class _EpochProgressCallback(keras.callbacks.Callback):
    def __init__(self, total_epochs: int, progress_cb: Optional[Callable[[dict], None]]):
        super().__init__()
        self.total_epochs = total_epochs
        self.progress_cb = progress_cb
        self.history_log = {"accuracy": [], "val_accuracy": [], "loss": [], "val_loss": []}

    def on_epoch_end(self, epoch, logs=None):
        logs = logs or {}
        acc = round(float(logs.get("accuracy", 0.0)), 4)
        val_acc = round(float(logs.get("val_accuracy", 0.0)), 4)
        loss = round(float(logs.get("loss", 0.0)), 4)
        val_loss = round(float(logs.get("val_loss", 0.0)), 4)
        self.history_log["accuracy"].append(acc)
        self.history_log["val_accuracy"].append(val_acc)
        self.history_log["loss"].append(loss)
        self.history_log["val_loss"].append(val_loss)
        if self.progress_cb:
            self.progress_cb({
                "stage": "training_soil_cnn",
                "epoch": epoch + 1,
                "total_epochs": self.total_epochs,
                "accuracy": acc,
                "val_accuracy": val_acc,
                "loss": loss,
                "val_loss": val_loss,
                "history": self.history_log,
            })


def train_soil_classifier(
    soil_dir: Path,
    models_dir: Path,
    epochs: int = 8,
    batch_size: int = 32,
    progress_cb: Optional[Callable[[dict], None]] = None,
) -> dict:
    """Train MobileNetV2 soil classifier, evaluate on test split, and save model + plots."""
    soil_dir = Path(soil_dir)
    models_dir = Path(models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)
    plots_dir = models_dir / "plots"

    X, y, class_names = load_soil_dataset(soil_dir)
    X_train, X_val, X_test, y_train, y_val, y_test = split_soil_dataset(X, y)

    model, weights_source = build_mobilenet_classifier(len(class_names))
    soil_model_path = models_dir / "soil_model.h5"

    callbacks = [
        keras.callbacks.ModelCheckpoint(
            filepath=str(soil_model_path),
            monitor="val_accuracy",
            save_best_only=True,
            verbose=1,
        ),
        keras.callbacks.EarlyStopping(
            monitor="val_accuracy",
            patience=3,
            restore_best_weights=True,
        ),
        _EpochProgressCallback(epochs, progress_cb),
    ]

    history = model.fit(
        X_train,
        y_train,
        validation_data=(X_val, y_val),
        epochs=epochs,
        batch_size=batch_size,
        callbacks=callbacks,
        verbose=1,
    )
    model.save(str(soil_model_path))

    with open(models_dir / "class_names.json", "w", encoding="utf-8") as f:
        json.dump(class_names, f, indent=2)

    eval_res = evaluate_soil_classifier(model, X_test, y_test, class_names, plots_dir)
    history_dict = {k: [round(float(v), 4) for v in vals] for k, vals in history.history.items()}
    save_training_plots(history_dict, np.array(eval_res["confusion_matrix"]), class_names, plots_dir)

    return {
        **eval_res,
        "weights_source": weights_source,
        "num_images": int(len(X)),
        "class_names": class_names,
        "history": history_dict,
    }


def train(
    soil_dir: Path | None = None,
    models_dir: Path | None = None,
    epochs: int = 8,
    batch_size: int = 32,
    progress_cb: Optional[Callable[[dict], None]] = None,
) -> dict:
    """Public entrypoint `ml.train_soil_model.train()` for background & CLI retraining."""
    root = Path(__file__).resolve().parent.parent
    return train_soil_classifier(
        soil_dir=Path(soil_dir) if soil_dir else (root / "dataset" / "soil"),
        models_dir=Path(models_dir) if models_dir else (root / "media" / "models"),
        epochs=epochs,
        batch_size=batch_size,
        progress_cb=progress_cb,
    )
