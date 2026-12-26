"""Model evaluation and plot saving utilities."""

from __future__ import annotations

from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix

from .features import format_soil_display_name


def evaluate_soil_classifier(model, X_test: np.ndarray, y_test: np.ndarray, class_names: list[str], plots_dir: Path) -> dict:
    """Evaluate MobileNetV2 soil classifier and save confusion matrix + accuracy/loss plots."""
    y_probs = model.predict(X_test, verbose=0)
    y_pred = np.argmax(y_probs, axis=1)
    test_acc = float(accuracy_score(y_test, y_pred))
    cm = confusion_matrix(y_test, y_pred)
    report_str = classification_report(y_test, y_pred, target_names=class_names, zero_division=0)
    report_dict = classification_report(y_test, y_pred, target_names=class_names, output_dict=True, zero_division=0)

    print(f"Soil Test Accuracy: {test_acc:.4f}")
    print("Confusion Matrix:\n", cm)
    print("Classification Report:\n", report_str)

    return {
        "soil_test_accuracy": round(test_acc, 4),
        "confusion_matrix": cm.tolist(),
        "classification_report": report_dict,
    }


def save_training_plots(history_dict: dict, cm: np.ndarray, class_names: list[str], plots_dir: Path):
    plots_dir = Path(plots_dir)
    plots_dir.mkdir(parents=True, exist_ok=True)
    hist_path = plots_dir / "training_history.png"
    cm_path = plots_dir / "confusion_matrix.png"

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import seaborn as sns

        fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
        axes[0].plot(history_dict.get("accuracy", []), label="Train Acc", color="#2e7d32")
        axes[0].plot(history_dict.get("val_accuracy", []), label="Val Acc", color="#66bb6a")
        axes[0].set_title("Soil Classifier Accuracy")
        axes[0].set_xlabel("Epoch")
        axes[0].set_ylabel("Accuracy")
        axes[0].legend()
        axes[0].grid(alpha=0.3)

        axes[1].plot(history_dict.get("loss", []), label="Train Loss", color="#c62828")
        axes[1].plot(history_dict.get("val_loss", []), label="Val Loss", color="#ef5350")
        axes[1].set_title("Soil Classifier Loss")
        axes[1].set_xlabel("Epoch")
        axes[1].set_ylabel("Loss")
        axes[1].legend()
        axes[1].grid(alpha=0.3)
        plt.tight_layout()
        plt.savefig(hist_path, dpi=140)
        plt.close(fig)

        fig, ax = plt.subplots(figsize=(8, 6))
        sns.heatmap(
            cm, annot=True, fmt="d", cmap="Greens",
            xticklabels=[format_soil_display_name(c) for c in class_names],
            yticklabels=[format_soil_display_name(c) for c in class_names],
            ax=ax,
        )
        ax.set_title("Soil Classification Confusion Matrix")
        ax.set_xlabel("Predicted")
        ax.set_ylabel("Actual")
        plt.tight_layout()
        plt.savefig(cm_path, dpi=140)
        plt.close(fig)
        return
    except Exception:
        pass

    _render_pil_history_plot(history_dict, hist_path)
    _render_pil_cm_plot(cm, class_names, cm_path)


def _render_pil_history_plot(history_dict: dict, out_path: Path):
    w, h = 800, 360
    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([40, 40, 370, 310], outline=(180, 180, 180), width=1)
    draw.rectangle([430, 40, 760, 310], outline=(180, 180, 180), width=1)
    draw.text((130, 15), "Training Accuracy", fill=(30, 80, 40))
    draw.text((530, 15), "Training Loss", fill=(150, 30, 30))

    def plot_series(vals, x0, x1, y0, y1, color, max_v=1.0):
        if len(vals) < 2:
            return
        pts = [
            (
                x0 + (x1 - x0) * (i / max(1, len(vals) - 1)),
                y1 - (y1 - y0) * min(1.0, max(0.0, float(v) / max(1e-6, max_v))),
            )
            for i, v in enumerate(vals)
        ]
        draw.line(pts, fill=color, width=3)

    acc = history_dict.get("accuracy", [])
    val_acc = history_dict.get("val_accuracy", [])
    loss = history_dict.get("loss", [])
    val_loss = history_dict.get("val_loss", [])
    plot_series(acc, 45, 365, 45, 305, (46, 125, 50), 1.0)
    plot_series(val_acc, 45, 365, 45, 305, (102, 187, 106), 1.0)
    max_l = max(loss + val_loss + [1.0])
    plot_series(loss, 435, 755, 45, 305, (198, 40, 40), max_l)
    plot_series(val_loss, 435, 755, 45, 305, (239, 108, 0), max_l)
    img.save(out_path)


def _render_pil_cm_plot(cm: np.ndarray, class_names: list[str], out_path: Path):
    n = len(class_names)
    cell = 65
    margin_l, margin_t = 130, 60
    img = Image.new("RGB", (margin_l + n * cell + 30, margin_t + n * cell + 70), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((margin_l, 20), "Soil Confusion Matrix", fill=(20, 70, 30))
    max_val = max(1, int(cm.max()))
    for r in range(n):
        draw.text((10, margin_t + r * cell + 24), format_soil_display_name(class_names[r])[:14], fill=(40, 40, 40))
        for c in range(n):
            val = int(cm[r, c])
            intensity = int(235 - (val / max_val) * 165)
            x0, y0 = margin_l + c * cell, margin_t + r * cell
            draw.rectangle([x0, y0, x0 + cell - 2, y0 + cell - 2], fill=(intensity, 245, intensity), outline=(200, 220, 200))
            draw.text((x0 + 22, y0 + 24), str(val), fill=(10, 40, 15))
    for c in range(n):
        draw.text((margin_l + c * cell + 4, margin_t + n * cell + 12), format_soil_display_name(class_names[c])[:9], fill=(40, 40, 40))
    img.save(out_path)
