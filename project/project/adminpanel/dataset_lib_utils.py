"""
Safe file/folder/zip/document validation and storage under media/datasets/<dataset>/<Class>/.
Strictly storage & viewing only: NEVER imports /ml or triggers any model training.
"""

from __future__ import annotations

import hashlib
import io
import mimetypes
import re
import shutil
import uuid
import zipfile
from pathlib import Path

from django.conf import settings
from django.utils.text import slugify
from PIL import Image

from .models import DatasetCollection, DatasetFile

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
DOC_EXTS = {".pdf", ".doc", ".docx"}
ALLOWED_EXTS = IMAGE_EXTS | DOC_EXTS

MIN_IMAGE_DIM = 64
MAX_DOC_BYTES = 25 * 1024 * 1024          # 25 MB per file
MAX_ZIP_UNCOMPRESSED = 1500 * 1024 * 1024 # 1.5 GB zip-bomb guard
MAX_ZIP_ENTRIES = 25000
MAX_EXTRACTED_CHARS = 200_000


def sanitize_class_name(raw_name: str) -> str:
    """Clean soil class folder name (e.g. 'Black Soil' -> 'Black', strip unsafe chars)."""
    s = (raw_name or "").replace("\\", "/").strip().split("/")[-1]
    s = re.sub(r"[^A-Za-z0-9 _-]+", " ", s).strip()
    s = re.sub(r"[_-]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    # Remove trailing 'soil' word if paired with another word ("Black Soil" -> "Black")
    cleaned = re.sub(r"(?i)\s+soil$", "", s).strip()
    if cleaned:
        s = cleaned
    if not s or s in (".", ".."):
        return "General"
    # Title-case single words cleanly while preserving custom casing
    parts = [p[:1].upper() + p[1:] if p else "" for p in s.split(" ")]
    return "_".join(parts)[:80] or "General"


def build_unique_dataset_slug(name: str) -> str:
    base = slugify(name)[:100] or "dataset"
    candidate = base
    counter = 2
    while DatasetCollection.objects.filter(slug=candidate).exists():
        candidate = f"{base}-{counter}"
        counter += 1
    return candidate


def _is_unsafe_rel_path(rel_path: str) -> bool:
    if not rel_path:
        return True
    if rel_path.startswith(("/", "\\")) or ":" in rel_path:
        return True
    parts = Path(rel_path.replace("\\", "/")).parts
    return ".." in parts


def _sanitize_stored_filename(orig_name: str, ext: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(orig_name).stem).strip("._")[:60] or "item"
    return f"{uuid.uuid4().hex[:8]}_{stem}{ext.lower()}"


def _verify_image_bytes(raw_bytes: bytes) -> tuple[bool, str, int, int]:
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            im.verify()
        with Image.open(io.BytesIO(raw_bytes)) as im2:
            w, h = im2.size
        if w < MIN_IMAGE_DIM or h < MIN_IMAGE_DIM:
            return False, f"Image too small ({w}x{h}px; min {MIN_IMAGE_DIM}x{MIN_IMAGE_DIM}px)", 0, 0
        return True, "", w, h
    except Exception:
        return False, "Corrupted or invalid image file", 0, 0


def _validate_and_extract_pdf(raw_bytes: bytes) -> tuple[bool, str, str]:
    if not raw_bytes[:32].lstrip().startswith(b"%PDF-"):
        return False, "Invalid PDF header", ""
    try:
        import pdfplumber

        chunks = []
        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            for page in pdf.pages:
                t = (page.extract_text() or "").strip()
                if t:
                    chunks.append(t)
        return True, "", "\n\n".join(chunks)[:MAX_EXTRACTED_CHARS]
    except Exception:
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw_bytes))
            chunks = [(p.extract_text() or "").strip() for p in reader.pages]
            return True, "", "\n\n".join(c for c in chunks if c)[:MAX_EXTRACTED_CHARS]
        except Exception:
            return False, "Corrupted or unreadable PDF document", ""


def _validate_and_extract_docx(raw_bytes: bytes) -> tuple[bool, str, str]:
    if not raw_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return False, "Invalid .docx zip signature", ""
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            names = set()
            for info in zf.infolist():
                if _is_unsafe_rel_path(info.filename):
                    return False, "Unsafe path inside .docx archive", ""
                names.add(info.filename)
            if "word/document.xml" not in names:
                return False, "Missing word/document.xml inside .docx", ""
        from docx import Document

        doc = Document(io.BytesIO(raw_bytes))
        parts: list[str] = []
        for p in doc.paragraphs:
            if p.text and p.text.strip():
                parts.append(p.text.strip())
        for tbl in doc.tables:
            for row in tbl.rows:
                vals = [c.text.strip().replace("\n", " ") for c in row.cells]
                if any(vals):
                    parts.append(" | ".join(vals))
        return True, "", "\n".join(parts)[:MAX_EXTRACTED_CHARS]
    except Exception:
        return False, "Corrupted or invalid .docx document", ""


def _validate_and_extract_doc(raw_bytes: bytes) -> tuple[bool, str, str]:
    ole_magic = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    if not (raw_bytes.startswith(ole_magic) or raw_bytes.lstrip().startswith(b"{\\rtf")):
        return False, "Invalid legacy .doc signature", ""
    ascii_runs = re.findall(rb"[ -~]{4,}", raw_bytes)
    text = "\n".join(chunk.decode("ascii", errors="ignore") for chunk in ascii_runs)
    return True, "", text[:MAX_EXTRACTED_CHARS]


def _resolve_class_from_rel_path(rel_path: str, is_doc: bool, default_doc_category: str) -> str:
    norm = [p for p in Path(rel_path.replace("\\", "/")).parts if p not in ("", ".")]
    if len(norm) >= 2:
        return sanitize_class_name(norm[-2])
    if is_doc and default_doc_category:
        return sanitize_class_name(default_doc_category)
    return "Documents" if is_doc else "General"


def process_uploaded_file_bytes(
    raw_bytes: bytes,
    rel_path: str,
    dataset: DatasetCollection,
    user,
    default_doc_category: str = "",
) -> tuple[str, dict]:
    """
    Validate, deduplicate, extract text (for PDF/Word), and store one file in
    media/datasets/<dataset.slug>/<Class>/.
    Returns ("added", info_dict) or ("skipped", {"file": rel_path, "reason": ...}).
    """
    clean_rel = (rel_path or "").replace("\\", "/")
    if _is_unsafe_rel_path(clean_rel):
        return "skipped", {"file": clean_rel or "unknown", "reason": "Blocked unsafe path traversal"}

    parts = [p for p in Path(clean_rel).parts if p not in ("", ".")]
    if not parts:
        return "skipped", {"file": clean_rel, "reason": "Empty filename"}
    if any(p == "__MACOSX" or p.startswith(".") for p in parts):
        return "skipped", {"file": clean_rel, "reason": "Hidden or system metadata file"}

    orig_name = parts[-1][:255]
    ext = Path(orig_name).suffix.lower()
    if ext not in ALLOWED_EXTS:
        return "skipped", {"file": clean_rel, "reason": f"Unsupported format ({ext or 'none'})"}

    if not raw_bytes:
        return "skipped", {"file": clean_rel, "reason": "Empty file (0 bytes)"}
    if len(raw_bytes) > MAX_DOC_BYTES:
        return "skipped", {"file": clean_rel, "reason": "Exceeds 25 MB per-file limit"}

    is_doc = ext in DOC_EXTS
    cls_name = _resolve_class_from_rel_path(clean_rel, is_doc=is_doc, default_doc_category=default_doc_category)

    digest = hashlib.sha256(raw_bytes).hexdigest()
    if DatasetFile.objects.filter(dataset=dataset, class_name=cls_name, file_hash=digest).exists():
        return "skipped", {"file": clean_rel, "reason": f"Duplicate file in '{cls_name}' (hash match)"}

    width = height = 0
    extracted_text = ""
    doc_category = ""
    if ext in IMAGE_EXTS:
        ok, reason, width, height = _verify_image_bytes(raw_bytes)
        if not ok:
            return "skipped", {"file": clean_rel, "reason": reason}
        kind = DatasetFile.Kind.IMAGE
    elif ext == ".pdf":
        ok, reason, extracted_text = _validate_and_extract_pdf(raw_bytes)
        if not ok:
            return "skipped", {"file": clean_rel, "reason": reason}
        kind = DatasetFile.Kind.PDF
        doc_category = default_doc_category or DatasetFile.DocCategory.SOIL_TEST
    elif ext == ".docx":
        ok, reason, extracted_text = _validate_and_extract_docx(raw_bytes)
        if not ok:
            return "skipped", {"file": clean_rel, "reason": reason}
        kind = DatasetFile.Kind.WORD
        doc_category = default_doc_category or DatasetFile.DocCategory.SOIL_TEST
    else:
        ok, reason, extracted_text = _validate_and_extract_doc(raw_bytes)
        if not ok:
            return "skipped", {"file": clean_rel, "reason": reason}
        kind = DatasetFile.Kind.WORD
        doc_category = default_doc_category or DatasetFile.DocCategory.SOIL_TEST

    stored_name = _sanitize_stored_filename(orig_name, ext)
    datasets_root = Path(settings.MEDIA_ROOT).resolve() / "datasets"
    target_dir = (datasets_root / dataset.slug / cls_name).resolve()
    if not str(target_dir).startswith(str(datasets_root)):
        return "skipped", {"file": clean_rel, "reason": "Unsafe target path"}

    target_dir.mkdir(parents=True, exist_ok=True)
    target_file = target_dir / stored_name
    target_file.write_bytes(raw_bytes)

    rel_stored = f"datasets/{dataset.slug}/{cls_name}/{stored_name}"
    obj = DatasetFile.objects.create(
        dataset=dataset,
        class_name=cls_name,
        file_kind=kind,
        doc_category=doc_category,
        original_filename=orig_name,
        stored_path=rel_stored,
        file_hash=digest,
        file_size=len(raw_bytes),
        width=width,
        height=height,
        extracted_text=extracted_text,
        uploaded_by=user,
    )
    return "added", {"id": obj.id, "file": clean_rel, "class_name": cls_name, "kind": kind}


def process_zip_archive(uploaded_zip, dataset: DatasetCollection, user, default_doc_category: str = "") -> dict:
    """Validate and extract a .zip dataset safely (zip-slip & zip-bomb guarded)."""
    added: list[dict] = []
    skipped: list[dict] = []

    raw_zip_bytes = uploaded_zip.read()
    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(raw_zip_bytes), "r")
    except Exception:
        raise ValueError("Uploaded file is not a valid .zip archive.")

    cumulative = 0
    with zf_ctx as zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError(f"Zip archive contains too many entries ({len(infos)} > {MAX_ZIP_ENTRIES}).")
        if sum(max(0, i.file_size) for i in infos) > MAX_ZIP_UNCOMPRESSED:
            raise ValueError("Zip uncompressed size exceeds safety limit.")

        for info in infos:
            if _is_unsafe_rel_path(info.filename):
                skipped.append({"file": info.filename, "reason": "Blocked unsafe path traversal / zip-slip"})
                continue
            if info.is_dir():
                continue

            with zf.open(info, "r") as member:
                data = member.read(MAX_DOC_BYTES + 1)
            cumulative += len(data)
            if cumulative > MAX_ZIP_UNCOMPRESSED:
                raise ValueError("Zip exceeded maximum extracted size safety limit.")
            if len(data) > MAX_DOC_BYTES:
                skipped.append({"file": info.filename, "reason": "Exceeds 25 MB per-file limit"})
                continue

            status, info_dict = process_uploaded_file_bytes(
                data, info.filename, dataset, user, default_doc_category=default_doc_category
            )
            if status == "added":
                added.append(info_dict)
            else:
                skipped.append(info_dict)

    dataset.recalculate_stats()
    return {"added": added, "skipped": skipped[:200], "added_count": len(added), "skipped_count": len(skipped)}


def delete_stored_file(rel_path: str) -> None:
    if not rel_path:
        return
    media_root = Path(settings.MEDIA_ROOT).resolve()
    target = (media_root / rel_path).resolve()
    if str(target).startswith(str(media_root)) and target.is_file():
        target.unlink()


def delete_dataset_folder_tree(dataset_slug: str) -> None:
    datasets_root = (Path(settings.MEDIA_ROOT).resolve() / "datasets").resolve()
    target = (datasets_root / dataset_slug).resolve()
    if str(target).startswith(str(datasets_root)) and target.is_dir():
        shutil.rmtree(target, ignore_errors=True)


def get_dataset_file_preview(ds_file: DatasetFile) -> dict:
    """Return structured preview data for images, PDFs, or Word documents."""
    if ds_file.file_kind == DatasetFile.Kind.IMAGE:
        return {"kind": "image", "paragraphs": [], "tables": []}
    if ds_file.file_kind == DatasetFile.Kind.PDF:
        return {"kind": "pdf", "paragraphs": [], "tables": []}

    abs_path = (Path(settings.MEDIA_ROOT) / ds_file.stored_path).resolve()
    if ds_file.original_filename.lower().endswith(".docx") and abs_path.is_file():
        try:
            from docx import Document

            doc = Document(str(abs_path))
            paragraphs = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
            tables = [[[c.text.strip() for c in r.cells] for r in tbl.rows] for tbl in doc.tables if tbl.rows]
            return {"kind": "word", "paragraphs": paragraphs, "tables": tables}
        except Exception:
            pass

    paragraphs = [line for line in (ds_file.extracted_text or "").splitlines() if line.strip()]
    return {"kind": "word", "paragraphs": paragraphs, "tables": []}


def guess_mime_type(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    mapping = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".pdf": "application/pdf",
        ".doc": "application/msword",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    }
    if ext in mapping:
        return mapping[ext]
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"
