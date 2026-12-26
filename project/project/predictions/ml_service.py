"""Django adapter for /ml inference & image upload validation (no ML logic here)."""

from __future__ import annotations

from pathlib import Path
from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image

from ml.predict import clear_cache, model_cache, predict_image, recommend_crops


def validate_uploaded_image(uploaded_file) -> None:
    """Validate uploaded or webcam-captured image extension, size, dimensions, and integrity."""
    if uploaded_file is None:
        raise ValidationError("No image file provided.")

    ext = Path(uploaded_file.name).suffix.lower()
    if ext not in settings.ALLOWED_IMAGE_EXTENSIONS:
        raise ValidationError(
            f"Unsupported image format '{ext}'. Allowed: {', '.join(sorted(settings.ALLOWED_IMAGE_EXTENSIONS))}."
        )

    if uploaded_file.size is not None and uploaded_file.size <= 0:
        raise ValidationError("Captured or uploaded image is empty.")

    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    if uploaded_file.size > max_bytes:
        raise ValidationError(
            f"Image exceeds maximum allowed size of {settings.MAX_UPLOAD_SIZE_MB} MB."
        )

    try:
        pos = uploaded_file.tell()
        img = Image.open(uploaded_file)
        width, height = img.size
        if width < 16 or height < 16:
            raise ValidationError("Captured or uploaded image is too small or empty (minimum 16x16 pixels).")
        img.verify()
        uploaded_file.seek(pos)
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError("Uploaded file is not a valid image.") from exc


class _DjangoModelRegistryAdapter:
    """Thin wrapper over ml.predict.model_cache loading models from media/models/."""

    def _active_dir(self, use_db: bool = True) -> Path:
        return Path(settings.MODELS_DIR)

    def ensure_loaded(self, models_dir: Path | None = None, silent: bool = False, use_db: bool = True) -> bool:
        target = Path(models_dir) if models_dir else self._active_dir(use_db=use_db)
        return model_cache.ensure_loaded(models_dir=target, silent=silent)

    def reload(self, models_dir: Path | None = None) -> bool:
        clear_cache()
        target = Path(models_dir) if models_dir else self._active_dir(use_db=True)
        return model_cache.reload(models_dir=target)

    @property
    def is_ready(self) -> bool:
        return model_cache.is_ready

    def predict_crops_from_params(self, **kwargs) -> dict:
        self.ensure_loaded(silent=True)
        return recommend_crops(**kwargs)

    def predict_soil_image(self, image_path: str | Path, overrides: dict | None = None) -> dict:
        self.ensure_loaded(silent=True)
        return predict_image(image_path, overrides=overrides)


model_registry = _DjangoModelRegistryAdapter()
