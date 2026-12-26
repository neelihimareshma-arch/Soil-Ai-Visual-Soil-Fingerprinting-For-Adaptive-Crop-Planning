"""
Admin Dataset Library & Folder/Zip/Document Upload views.
Strictly storage & viewing only: NEVER calls /ml or triggers model training.
"""

from __future__ import annotations

import json
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_POST

from accounts.decorators import admin_required
from .dataset_lib_utils import (
    build_unique_dataset_slug,
    delete_dataset_folder_tree,
    delete_stored_file,
    get_dataset_file_preview,
    guess_mime_type,
    process_uploaded_file_bytes,
    process_zip_archive,
)
from .models import AdminActivityLog, DatasetCollection, DatasetFile


def _format_bytes(b: int) -> str:
    if b < 1024:
        return f"{b} B"
    if b < 1024 * 1024:
        return f"{b / 1024:.1f} KB"
    return f"{b / (1024 * 1024):.2f} MB"


@admin_required
def datasets_list_view(request):
    upload_report = request.session.pop("dataset_upload_report", None)

    if request.method == "POST":
        name = (request.POST.get("dataset_name") or "").strip() or f"Dataset_{timezone.now():%Y%m%d_%H%M}"
        source = request.POST.get("source") or DatasetCollection.Source.FIELD
        notes = (request.POST.get("notes") or "").strip()
        doc_category = (request.POST.get("doc_category") or "").strip()

        zip_file = request.FILES.get("dataset_zip")
        uploaded_files = request.FILES.getlist("files")
        rel_paths = request.POST.getlist("rel_paths")

        if not zip_file and not uploaded_files:
            messages.error(request, "Please select a folder, .zip archive, or PDF/Word files to upload.")
            return redirect("adminpanel:datasets")

        ds = DatasetCollection.objects.create(
            name=name[:120],
            slug=build_unique_dataset_slug(name),
            source=source,
            notes=notes,
            uploaded_by=request.user,
        )

        added: list[dict] = []
        skipped: list[dict] = []
        try:
            if zip_file:
                res = process_zip_archive(zip_file, ds, request.user, default_doc_category=doc_category)
                added.extend(res["added"])
                skipped.extend(res["skipped"])
            else:
                for idx, up in enumerate(uploaded_files):
                    rel = rel_paths[idx] if idx < len(rel_paths) and rel_paths[idx] else up.name
                    status, info = process_uploaded_file_bytes(
                        up.read(), rel, ds, request.user, default_doc_category=doc_category
                    )
                    if status == "added":
                        added.append(info)
                    else:
                        skipped.append(info)
                ds.recalculate_stats()
        except Exception as exc:
            delete_dataset_folder_tree(ds.slug)
            ds.delete()
            messages.error(request, f"Dataset upload failed: {exc}")
            return redirect("adminpanel:datasets")

        if ds.total_files == 0:
            delete_dataset_folder_tree(ds.slug)
            ds.delete()
            report = {
                "dataset_name": name,
                "added_count": 0,
                "skipped_count": len(skipped),
                "skipped": skipped[:50],
            }
            request.session["dataset_upload_report"] = report
            messages.error(request, "No valid files were accepted. Review the skipped file report below.")
            return redirect("adminpanel:datasets")

        AdminActivityLog.objects.create(
            action=AdminActivityLog.Action.DATASET_UPLOAD,
            user=request.user,
            dataset_name=ds.name,
            target_name=f"{ds.total_files} files",
            details=f"Source={ds.source}, Classes={ds.class_counts}, Added={len(added)}, Skipped={len(skipped)}",
        )
        request.session["dataset_upload_report"] = {
            "dataset_id": ds.id,
            "dataset_name": ds.name,
            "added_count": len(added),
            "skipped_count": len(skipped),
            "class_counts": ds.class_counts,
            "skipped": skipped[:50],
        }
        messages.success(request, f"Saved dataset '{ds.name}' ({len(added)} accepted, {len(skipped)} skipped).")
        return redirect("adminpanel:datasets")

    q = (request.GET.get("q") or "").strip()
    source_filter = (request.GET.get("source") or "").strip()
    qs = DatasetCollection.objects.select_related("uploaded_by").all()
    if q:
        qs = qs.filter(
            Q(name__icontains=q)
            | Q(notes__icontains=q)
            | Q(files__class_name__icontains=q)
            | Q(files__original_filename__icontains=q)
            | Q(files__extracted_text__icontains=q)
        ).distinct()
    if source_filter:
        qs = qs.filter(source=source_filter)

    activity_logs = AdminActivityLog.objects.select_related("user").all()[:15]

    return render(
        request,
        "adminpanel/datasets_library.html",
        {
            "datasets": qs,
            "source_choices": DatasetCollection.Source.choices,
            "doc_categories": DatasetFile.DocCategory.choices,
            "q": q,
            "source_filter": source_filter,
            "upload_report": upload_report,
            "activity_logs": activity_logs,
        },
    )


@admin_required
@require_POST
def dataset_upload_init_api(request):
    name = (request.POST.get("dataset_name") or "").strip() or f"Dataset_{timezone.now():%Y%m%d_%H%M}"
    source = request.POST.get("source") or DatasetCollection.Source.FIELD
    notes = (request.POST.get("notes") or "").strip()
    ds = DatasetCollection.objects.create(
        name=name[:120],
        slug=build_unique_dataset_slug(name),
        source=source,
        notes=notes,
        uploaded_by=request.user,
    )
    return JsonResponse({"ok": True, "dataset_id": ds.id, "dataset_name": ds.name})


@admin_required
@require_POST
def dataset_upload_chunk_api(request, pk: int):
    ds = get_object_or_404(DatasetCollection, pk=pk)
    doc_category = (request.POST.get("doc_category") or "").strip()
    files = request.FILES.getlist("files")
    rel_paths = request.POST.getlist("rel_paths")

    added = []
    skipped = []
    for idx, up in enumerate(files):
        rel = rel_paths[idx] if idx < len(rel_paths) and rel_paths[idx] else up.name
        status, info = process_uploaded_file_bytes(
            up.read(), rel, ds, request.user, default_doc_category=doc_category
        )
        if status == "added":
            added.append(info)
        else:
            skipped.append(info)

    ds.recalculate_stats()
    return JsonResponse({
        "ok": True,
        "added_count": len(added),
        "skipped_count": len(skipped),
        "skipped": skipped,
        "total_files": ds.total_files,
    })


@admin_required
@require_POST
def dataset_upload_finish_api(request, pk: int):
    ds = get_object_or_404(DatasetCollection, pk=pk)
    ds.recalculate_stats()
    cancelled = request.POST.get("cancelled") == "1"

    if cancelled or ds.total_files == 0:
        dname = ds.name
        delete_dataset_folder_tree(ds.slug)
        ds.delete()
        return JsonResponse({
            "ok": False,
            "cancelled": cancelled,
            "message": "Upload cancelled and empty dataset removed." if cancelled else "No valid files were added.",
            "redirect_url": reverse("adminpanel:datasets"),
        })

    skipped_count = int(request.POST.get("skipped_count") or 0)
    AdminActivityLog.objects.create(
        action=AdminActivityLog.Action.DATASET_UPLOAD,
        user=request.user,
        dataset_name=ds.name,
        target_name=f"{ds.total_files} files",
        details=f"Chunked upload complete. Source={ds.source}, Classes={ds.class_counts}, Skipped={skipped_count}",
    )
    return JsonResponse({
        "ok": True,
        "dataset_id": ds.id,
        "total_files": ds.total_files,
        "class_counts": ds.class_counts,
        "detail_url": reverse("adminpanel:dataset_detail", args=[ds.id]),
    })


@admin_required
def dataset_detail_view(request, pk: int):
    ds = get_object_or_404(DatasetCollection.objects.select_related("uploaded_by"), pk=pk)
    selected_class = (request.GET.get("class") or "").strip()
    kind_filter = (request.GET.get("kind") or "").strip()
    q = (request.GET.get("q") or "").strip()

    all_files = ds.files.all()
    counts_map: dict[str, int] = {}
    for c in all_files.values_list("class_name", flat=True):
        counts_map[c] = counts_map.get(c, 0) + 1
    classes = [{"name": k, "count": v} for k, v in sorted(counts_map.items())]

    class_chart = {"labels": [c["name"] for c in classes], "values": [c["count"] for c in classes]}
    imbalance_warning = ""
    if len(classes) >= 2:
        vals = [c["count"] for c in classes]
        mn, mx = min(vals), max(vals)
        if mn > 0 and (mx / mn) >= 3.0:
            imbalance_warning = f"Class imbalance: largest class has {mx} files vs smallest {mn} files ({mx / mn:.1f}x ratio)."
        elif mn < 10:
            imbalance_warning = f"Smallest class has only {mn} file(s); consider adding more samples."

    qs = all_files
    if selected_class:
        qs = qs.filter(class_name=selected_class)
    if kind_filter in (DatasetFile.Kind.IMAGE, DatasetFile.Kind.PDF, DatasetFile.Kind.WORD):
        qs = qs.filter(file_kind=kind_filter)
    if q:
        qs = qs.filter(
            Q(original_filename__icontains=q)
            | Q(class_name__icontains=q)
            | Q(doc_category__icontains=q)
            | Q(extracted_text__icontains=q)
        )

    paginator = Paginator(qs, 24)
    page_obj = paginator.get_page(request.GET.get("page", 1))

    return render(
        request,
        "adminpanel/dataset_detail.html",
        {
            "dataset": ds,
            "classes": classes,
            "selected_class": selected_class,
            "kind_filter": kind_filter,
            "q": q,
            "page_obj": page_obj,
            "class_chart_json": json.dumps(class_chart),
            "imbalance_warning": imbalance_warning,
        },
    )


@admin_required
def dataset_file_preview_view(request, file_id: int):
    ds_file = get_object_or_404(DatasetFile.objects.select_related("dataset", "uploaded_by"), pk=file_id)
    preview = get_dataset_file_preview(ds_file)
    return render(
        request,
        "adminpanel/dataset_file_preview.html",
        {"ds_file": ds_file, "dataset": ds_file.dataset, "preview": preview},
    )


@admin_required
@xframe_options_sameorigin
def dataset_file_serve_view(request, file_id: int):
    ds_file = get_object_or_404(DatasetFile, pk=file_id)
    media_root = Path(settings.MEDIA_ROOT).resolve()
    target = (media_root / ds_file.stored_path).resolve()
    if not str(target).startswith(str(media_root)) or not target.is_file():
        raise Http404("Dataset file not found on disk.")

    as_attachment = request.GET.get("download") == "1"
    response = FileResponse(
        open(target, "rb"),
        content_type=guess_mime_type(ds_file.original_filename),
        as_attachment=as_attachment,
        filename=ds_file.original_filename,
    )
    if not as_attachment:
        response["Content-Disposition"] = f'inline; filename="{ds_file.original_filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


@admin_required
@require_POST
def dataset_delete_file_view(request, file_id: int):
    ds_file = get_object_or_404(DatasetFile, pk=file_id)
    ds = ds_file.dataset
    fname = ds_file.original_filename
    cls_name = ds_file.class_name
    delete_stored_file(ds_file.stored_path)
    ds_file.delete()
    ds.recalculate_stats()
    AdminActivityLog.objects.create(
        action=AdminActivityLog.Action.FILE_DELETE,
        user=request.user,
        dataset_name=ds.name,
        target_name=f"{cls_name}/{fname}",
        details=f"Deleted file {fname} from class {cls_name}",
    )
    messages.success(request, f"Deleted file '{fname}'.")
    return redirect("adminpanel:dataset_detail", pk=ds.id)


@admin_required
@require_POST
def dataset_delete_class_view(request, pk: int, class_name: str):
    ds = get_object_or_404(DatasetCollection, pk=pk)
    files = list(ds.files.filter(class_name=class_name))
    removed = 0
    for f in files:
        delete_stored_file(f.stored_path)
        f.delete()
        removed += 1
    ds.recalculate_stats()
    AdminActivityLog.objects.create(
        action=AdminActivityLog.Action.CLASS_DELETE,
        user=request.user,
        dataset_name=ds.name,
        target_name=class_name,
        details=f"Deleted class folder '{class_name}' ({removed} files removed)",
    )
    messages.success(request, f"Deleted class '{class_name}' ({removed} files).")
    return redirect("adminpanel:dataset_detail", pk=ds.id)


@admin_required
@require_POST
def dataset_delete_view(request, pk: int):
    ds = get_object_or_404(DatasetCollection, pk=pk)
    dname = ds.name
    cnt = ds.total_files
    delete_dataset_folder_tree(ds.slug)
    ds.delete()
    AdminActivityLog.objects.create(
        action=AdminActivityLog.Action.DATASET_DELETE,
        user=request.user,
        dataset_name=dname,
        target_name=f"{cnt} files",
        details=f"Deleted entire dataset '{dname}'",
    )
    messages.success(request, f"Deleted dataset '{dname}'.")
    return redirect("adminpanel:datasets")
