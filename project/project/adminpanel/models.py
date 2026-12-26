from django.conf import settings
from django.db import models
from django.db.models import Sum


class DatasetCollection(models.Model):
    class Source(models.TextChoices):
        FIELD = "Field photos", "Field photos"
        LAB = "Lab samples", "Lab samples"
        MIXED = "Mixed", "Mixed"

    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    source = models.CharField(max_length=32, choices=Source.choices, default=Source.FIELD)
    notes = models.TextField(blank=True, default="")
    class_counts = models.JSONField(default=dict, blank=True)
    total_files = models.PositiveIntegerField(default=0)
    total_size = models.PositiveBigIntegerField(default=0)

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_datasets",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.name} ({self.total_files} files)"

    @property
    def size_display(self) -> str:
        b = self.total_size or 0
        if b < 1024:
            return f"{b} B"
        if b < 1024 * 1024:
            return f"{b / 1024:.1f} KB"
        if b < 1024 * 1024 * 1024:
            return f"{b / (1024 * 1024):.2f} MB"
        return f"{b / (1024 * 1024 * 1024):.2f} GB"

    def recalculate_stats(self) -> None:
        qs = self.files.all()
        counts: dict[str, int] = {}
        for cls_name in qs.values_list("class_name", flat=True):
            counts[cls_name] = counts.get(cls_name, 0) + 1
        self.class_counts = dict(sorted(counts.items()))
        self.total_files = qs.count()
        self.total_size = qs.aggregate(total=Sum("file_size")).get("total") or 0
        self.save(update_fields=["class_counts", "total_files", "total_size", "updated_at"])


class DatasetFile(models.Model):
    class Kind(models.TextChoices):
        IMAGE = "IMAGE", "Image"
        PDF = "PDF", "PDF Document"
        WORD = "WORD", "Word Document"

    class DocCategory(models.TextChoices):
        SOIL_TEST = "Soil test report", "Soil test report"
        FIELD_SURVEY = "Field survey", "Field survey"
        LAB_ANALYSIS = "Lab analysis", "Lab analysis"
        CROP_DATA = "Crop data", "Crop data"
        OTHER = "Other", "Other"

    dataset = models.ForeignKey(DatasetCollection, on_delete=models.CASCADE, related_name="files")
    class_name = models.CharField(max_length=80, db_index=True)
    file_kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.IMAGE)
    doc_category = models.CharField(max_length=40, blank=True, default="")
    original_filename = models.CharField(max_length=255)
    stored_path = models.CharField(max_length=500)
    file_hash = models.CharField(max_length=64, db_index=True)
    file_size = models.PositiveBigIntegerField(default=0)
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    extracted_text = models.TextField(blank=True, default="")

    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["class_name", "original_filename", "-created_at"]

    def __str__(self) -> str:
        return f"{self.dataset.name}/{self.class_name}/{self.original_filename}"

    @property
    def size_display(self) -> str:
        b = self.file_size or 0
        if b < 1024:
            return f"{b} B"
        if b < 1024 * 1024:
            return f"{b / 1024:.1f} KB"
        return f"{b / (1024 * 1024):.2f} MB"


class AdminActivityLog(models.Model):
    class Action(models.TextChoices):
        DATASET_UPLOAD = "DATASET_UPLOAD", "Dataset Upload"
        FILE_DELETE = "FILE_DELETE", "File Delete"
        CLASS_DELETE = "CLASS_DELETE", "Class Delete"
        DATASET_DELETE = "DATASET_DELETE", "Dataset Delete"

    action = models.CharField(max_length=24, choices=Action.choices)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    dataset_name = models.CharField(max_length=120, blank=True, default="")
    target_name = models.CharField(max_length=180, blank=True, default="")
    details = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"[{self.action}] {self.dataset_name or self.target_name}"
