"""ReportLab PDF report generator for SoilPrint detection and prediction records."""

import io
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image as RLImage
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .advisory_service import AI_ADVICE_DISCLAIMER, AI_ADVICE_LABEL, get_stored_ai_advisory


def _resolve_pdf_font() -> str:
    """Register Nirmala UI if available on Windows so English, Telugu, and Hindi render cleanly."""
    font_name = "SoilPrintUnicode"
    if font_name in pdfmetrics.getRegisteredFontNames():
        return font_name
    for candidate, kwargs in (
        (Path(r"C:\Windows\Fonts\Nirmala.ttc"), {"subfontIndex": 0}),
        (Path(r"C:\Windows\Fonts\arial.ttf"), {}),
    ):
        if candidate.exists():
            try:
                pdfmetrics.registerFont(TTFont(font_name, str(candidate), **kwargs))
                return font_name
            except Exception:
                continue
    return "Helvetica"


def generate_prediction_pdf(prediction) -> io.BytesIO:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=1.5 * cm,
        leftMargin=1.5 * cm,
        topMargin=1.5 * cm,
        bottomMargin=1.5 * cm,
    )

    base_font = _resolve_pdf_font()
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "SoilTitle",
        parent=styles["Heading1"],
        fontName=base_font,
        fontSize=18,
        textColor=colors.HexColor("#1b5e20"),
        spaceAfter=6,
    )
    h2_style = ParagraphStyle(
        "SoilH2",
        parent=styles["Heading2"],
        fontName=base_font,
        fontSize=13,
        textColor=colors.HexColor("#2e7d32"),
        spaceBefore=12,
        spaceAfter=6,
    )
    body = ParagraphStyle(
        "SoilBody",
        parent=styles["BodyText"],
        fontName=base_font,
        leading=14,
    )

    elements = []
    elements.append(Paragraph("SoilPrint - Adaptive Crop Planning Report", title_style))
    farmer_label = prediction.user.username if prediction.user else "Admin / Physical Lab Sample"
    extra_meta = f" ({prediction.collection_method})" if prediction.collection_method else ""
    elements.append(
        Paragraph(
            f"<b>Report ID:</b> #{prediction.id} &nbsp;|&nbsp; "
            f"<b>Farmer:</b> {farmer_label}{extra_meta} &nbsp;|&nbsp; "
            f"<b>Date:</b> {prediction.created_at.strftime('%Y-%m-%d %H:%M')}",
            body,
        )
    )
    elements.append(Spacer(1, 0.3 * cm))

    # Summary Table
    summary_data = [
        ["Analysis Mode", prediction.get_mode_display(), "Classified Soil", f"{prediction.soil_type} ({prediction.confidence:.1f}%)"],
        ["Crop Soil Group", prediction.crop_soil_type, "Primary Crop", prediction.recommended_crop],
    ]
    summary_table = Table(summary_data, colWidths=[3.5 * cm, 5.2 * cm, 3.5 * cm, 5.2 * cm])
    summary_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#e8f5e9")),
                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#e8f5e9")),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
                ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#c8e6c9")),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(summary_table)

    # Embedded Soil Image (if image detection)
    if prediction.image and Path(prediction.image.path).exists():
        elements.append(Paragraph("Captured Soil Sample", h2_style))
        elements.append(RLImage(prediction.image.path, width=6.5 * cm, height=5.0 * cm))

    # Soil Chemistry & Climate Parameters
    elements.append(Paragraph("Soil Nutrients & Climate Parameters", h2_style))
    param_data = [
        ["Nitrogen (N)", "Phosphorus (P)", "Potassium (K)", "Soil pH", "Rainfall (mm)", "Temp (C)"],
        [
            f"{prediction.nitrogen:.1f}",
            f"{prediction.phosphorus:.1f}",
            f"{prediction.potassium:.1f}",
            f"{prediction.ph:.2f}",
            f"{prediction.rainfall:.1f}",
            f"{prediction.temperature:.1f}",
        ],
    ]
    param_table = Table(param_data, colWidths=[2.9 * cm] * 6)
    param_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2e7d32")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#a5d6a7")),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(param_table)

    # Visual Fingerprint Details (if present)
    fp = prediction.fingerprint or {}
    if fp.get("dominant_colors"):
        elements.append(Paragraph("Visual Soil Fingerprint", h2_style))
        color_rows = [["Swatch", "Hex", "Tone Label", "Coverage %"]]
        style_cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8f5e9")),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#c8e6c9")),
            ("PADDING", (0, 0), (-1, -1), 5),
        ]
        for idx, c in enumerate(fp["dominant_colors"][:5], start=1):
            color_rows.append(["", c.get("hex", ""), c.get("label", ""), f"{c.get('percentage', 0)}%"])
            style_cmds.append(("BACKGROUND", (0, idx), (0, idx), colors.HexColor(c.get("hex", "#777777"))))
        c_table = Table(color_rows, colWidths=[2.2 * cm, 3.2 * cm, 8.5 * cm, 3.5 * cm])
        c_table.setStyle(TableStyle(style_cmds))
        elements.append(c_table)

        glcm = fp.get("glcm", {})
        if glcm:
            elements.append(Spacer(1, 0.25 * cm))
            elements.append(
                Paragraph(
                    f"<b>Texture (GLCM):</b> Contrast={glcm.get('contrast')} | "
                    f"Homogeneity={glcm.get('homogeneity')} | Energy={glcm.get('energy')} | "
                    f"Correlation={glcm.get('correlation')}",
                    body,
                )
            )

    # Top 3 Recommended Crops
    elements.append(Paragraph("Top 3 Recommended Crops", h2_style))
    crop_rows = [["Rank", "Crop", "Suitability Score", "Sowing Season"]]
    for rank, item in enumerate(prediction.top_crops or [], start=1):
        crop_rows.append([
            f"#{rank}",
            item.get("crop", ""),
            f"{item.get('score', 0)}%",
            item.get("season", ""),
        ])
    crop_table = Table(crop_rows, colWidths=[2.0 * cm, 5.0 * cm, 4.0 * cm, 6.4 * cm])
    crop_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1b5e20")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#a5d6a7")),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(crop_table)

    # Agronomic Action Plan (AI-generated advice if stored, else static fallback)
    adv = prediction.advisory or {}
    ai_adv = get_stored_ai_advisory(prediction)
    if ai_adv:
        lang_lbl = xml_escape(str(ai_adv.get("language_name") or ai_adv.get("language") or "English"))
        model_lbl = xml_escape(str(ai_adv.get("model") or "Gemini"))
        elements.append(Paragraph(f"Adaptive Crop &amp; Soil Action Plan - {AI_ADVICE_LABEL}", h2_style))
        elements.append(Paragraph(f"<b>Source:</b> {AI_ADVICE_LABEL} ({lang_lbl}, model: {model_lbl})", body))
        elements.append(Spacer(1, 0.15 * cm))
        for field_key, field_title in (
            ("fertilizer_plan", "Fertilizer Plan"),
            ("irrigation_schedule", "Irrigation Schedule"),
            ("sowing_window", "Sowing Window &amp; Season"),
            ("pest_and_disease", "Top Pest &amp; Disease Watch Points"),
            ("soil_improvement_tip", "Soil-Improvement Tip"),
            ("safety_note", "Safety Note"),
        ):
            val = ai_adv.get(field_key)
            if val:
                elements.append(Paragraph(f"<b>{field_title}:</b> {xml_escape(str(val))}", body))
                elements.append(Spacer(1, 0.12 * cm))

        crop_notes = ai_adv.get("crop_notes") or []
        if crop_notes:
            note_rows = [["Crop", "Fertilizer", "Irrigation", "Season", "Pest Watch"]]
            for cn in crop_notes[:3]:
                note_rows.append([
                    Paragraph(xml_escape(str(cn.get("crop", ""))), body),
                    Paragraph(xml_escape(str(cn.get("fertilizer", ""))), body),
                    Paragraph(xml_escape(str(cn.get("irrigation", ""))), body),
                    Paragraph(xml_escape(str(cn.get("season", ""))), body),
                    Paragraph(xml_escape(str(cn.get("pest_watch", ""))), body),
                ])
            note_table = Table(note_rows, colWidths=[2.3 * cm, 4.3 * cm, 3.8 * cm, 3.2 * cm, 3.8 * cm])
            note_table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8f5e9")),
                        ("FONTNAME", (0, 0), (-1, -1), base_font),
                        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#c8e6c9")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("PADDING", (0, 0), (-1, -1), 5),
                    ]
                )
            )
            elements.append(Spacer(1, 0.15 * cm))
            elements.append(note_table)
    else:
        elements.append(Paragraph("Adaptive Crop &amp; Soil Action Plan", h2_style))
        elements.append(Paragraph(f"<b>Fertilizer Schedule:</b> {xml_escape(str(adv.get('fertilizer', 'N/A')))}", body))
        elements.append(Spacer(1, 0.15 * cm))
        elements.append(Paragraph(f"<b>Irrigation Plan:</b> {xml_escape(str(adv.get('irrigation', 'N/A')))}", body))
        elements.append(Spacer(1, 0.15 * cm))
        elements.append(Paragraph(f"<b>Sowing Window:</b> {xml_escape(str(adv.get('season', 'N/A')))}", body))
        if adv.get("soil_notes"):
            elements.append(Spacer(1, 0.15 * cm))
            elements.append(Paragraph(f"<b>Soil Characteristics:</b> {xml_escape(str(adv.get('soil_notes')))}", body))

    elements.append(Spacer(1, 0.25 * cm))
    elements.append(Paragraph(f"<i>{AI_ADVICE_DISCLAIMER}</i>", body))

    doc.build(elements)
    buffer.seek(0)
    return buffer
