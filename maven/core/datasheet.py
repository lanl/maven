"""
Datasheet section definitions.

Load Genesis datasheet structure from YAML with no UI dependencies.
"""

from typing import Any
import yaml
import pandas as pd
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
import html

from maven.core.config import DATASHEET_SECTIONS_FILE


def load_sections() -> list[dict[str, Any]]:
    """
    Load datasheet sections from YAML template.

    Returns:
        List of section dictionaries with questions, types, options, etc.
    """
    return yaml.safe_load(DATASHEET_SECTIONS_FILE.read_text(encoding="utf-8"))


# Cached sections for import
_SECTIONS_CACHE = None

def get_sections() -> list[dict[str, Any]]:
    """
    Get cached datasheet sections (loads once per process).

    Returns:
        List of section dictionaries
    """
    global _SECTIONS_CACHE
    if _SECTIONS_CACHE is None:
        _SECTIONS_CACHE = load_sections()
    return _SECTIONS_CACHE


def get_all_questions_dict() -> dict[str, str]:
    """
    Build dictionary mapping question IDs to full question text.

    Uses full_text field if available, falls back to label.
    Excludes section 0 (Project Description).

    Returns:
        Dict mapping question ID to question text
    """
    sections = get_sections()
    questions_dict = {}

    for section in sections:
        # Exclude section 0 per v2.0 requirements
        if section["section_idx"] == 0:
            continue

        for question in section["questions"]:
            q_id = question["id"]
            # Prefer full_text, fallback to label, then to id
            q_text = question.get("full_text", question.get("label", q_id))
            questions_dict[q_id] = q_text

    return questions_dict


def generate_datasheet_pdf(df: pd.DataFrame, output_pdf: str):
    row = df.iloc[0]

    doc = SimpleDocTemplate(output_pdf, pagesize=letter)
    styles = getSampleStyleSheet()
    elements = []

    for section in get_sections():
        if section["section_idx"] != 0:
            elements.append(Paragraph(str(section["section_idx"]) + ". " + section["title"], styles["Heading1"]))
            elements.append(Spacer(1, 12))

        for q in section["questions"]:
            qid = q["id"]

            if qid not in row.index:
                continue
            if section["section_idx"] == 0 and qid not in ["project_name", "ald", "primary_contact", "data_owner", "classification"]:
                continue

            answer = row[qid]

            if pd.isna(answer) or str(answer).strip() == "":
                answer = "Not provided"

            question_label = html.escape(str(q["label"]))
            question_style = ParagraphStyle("QuestionStyle", parent=styles["BodyText"], fontSize=12, leading=15)
            answer_text = html.escape(str(answer))

            if section["section_idx"] != 0:
                elements.append(Paragraph(f"<b>{qid[1:]}. {question_label}</b>", question_style))
                elements.append(Paragraph(answer_text, styles["BodyText"]))
            else:
                if qid == "classification" and pd.notna(row["ROSY_ID"]) and pd.notna(row["ROSY_Z_NUMBER"]):
                    elements.append(Paragraph(f"<b>{question_label}</b>: {answer_text}", question_style))
                    elements.append(Spacer(1, 12))
                    elements.append(Paragraph(f"<b>ROSY ID</b>: {html.escape(str(row["ROSY_ID"]))}", question_style))
                    elements.append(Paragraph(f"<b>Z# for ROSY ID</b>: {html.escape(str(row["ROSY_Z_NUMBER"]))}", question_style))
                else:
                    elements.append(Paragraph(f"<b>{question_label}</b>: {answer_text}", question_style))

            elements.append(Spacer(1, 12))

        elements.append(Spacer(1, 18))

    doc.build(elements)