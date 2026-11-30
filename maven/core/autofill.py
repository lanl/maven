"""
URSA autofill operations for MAVEN.

Orchestrates LLM-driven metadata autofill with optional HITL clarifications.
No Streamlit dependencies - pure business logic.
"""

import json
from copy import deepcopy
from typing import Any, Optional
import pandas as pd
from ursa.agents.chat_agent import ChatAgent

from maven.ursa_utils import run_ursa_agent
from maven.core.config import configure_chat_agent, get_maven_dir
from maven.core.database import get_datasheet, update_datasheet
from maven.core.models import AutofillResult


# Constants
AGENT_META_COLUMNS = ["agent_meta", "user_clarifications"]

THEME_TO_FIELDS: dict[str, list[str]] = {
    "purpose_and_use": ["s2.1", "s6.1", "s6.3", "s6.5"],
    "composition_and_structure": [
        "s3.1", "s3.2", "s3.3", "s3.4", "s3.5", "s3.6", "s3.7", "s3.8", "s3.9",
        "s6.4", "s6.7",
    ],
    "ownership_funding_initiative": [
        "s1.3", "s1.4", "s2.2", "s2.3", "s2.4", "s2.5", "s8.1", "s8.2",
    ],
    "provenance_and_review": [
        "s4.1", "s4.2", "s4.3", "s4.4", "s4.5", "s4.6", "s4.7", "s4.8", "s4.9",
        "s4.10", "s4.11", "s4.12", "s4.13", "s4.14", "s5.4",
    ],
    "restrictions_distribution_licensing": [
        "s1.1", "s3.10", "s3.11", "s3.12", "s6.2", "s7.1", "s7.2", "s7.3",
        "s7.4", "s7.5", "s7.6", "s7.7", "s8.5",
    ],
    "maintenance_and_lifecycle": [
        "s8.3", "s8.4", "s8.5", "s8.6", "s8.7", "s8.8", "s6.6",
    ],
}

THEME_TO_PROMPT: dict[str, str] = {
    "purpose_and_use": "Dataset purpose and intended use: describe why the dataset was created, " +
                       "the main scientific or operational goals, current and intended uses, and " +
                       "whether it has been used or prepared for AI workflows.",
    "composition_and_structure": "Dataset composition and structure: describe what each instance " +
                                 "represents, approximate size, labels or targets, missingness, " +
                                 "relationships, quality issues, and whether the dataset links to " +
                                 "external resources.",
    "ownership_funding_initiative": "Ownership, funding, and initiative: identify the creating " +
                                    "team, institutional ownership, the best contacts, funding sources, " +
                                    "facility proposal or campaign identifiers, and any larger " +
                                    "initiative or program this dataset belongs to.",
    "provenance_and_review": "Collection, provenance, and review history: explain how the data were " +
                             "acquired, what facilities or instruments were involved, who collected " +
                             "them, the timeframe, sampling method, and any ethical, safety, " +
                             "cybersecurity, or export-control reviews.",
    "restrictions_distribution_licensing": "Restrictions, distribution, and licensing: describe " +
                                           "confidentiality, proprietary or export-control restrictions, " +
                                           "third-party dependencies, distribution channels and timing, " +
                                           "DOI or repository links, and licensing or terms-of-use requirements.",
    "maintenance_and_lifecycle": "Maintenance and lifecycle: describe who maintains the dataset, how it is " +
                                 "supported, update cadence, errata, retention limits, support for older " +
                                 "versions, obsolescence expectations, tutorials, and how outside " +
                                 "contributors can extend it.",
}

FIELD_TO_THEMES: dict[str, list[str]] = {}
for _theme, _fields in THEME_TO_FIELDS.items():
    for _field in _fields:
        FIELD_TO_THEMES.setdefault(_field, []).append(_theme)


# Helper functions
def _has_text(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _safe_json_loads(value: Any, default: Any) -> Any:
    if not isinstance(value, str) or not value.strip():
        return deepcopy(default)
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return deepcopy(default)


def load_agent_meta(row: dict[str, Any]) -> dict[str, Any]:
    meta = _safe_json_loads(row.get("agent_meta", ""), {})
    meta.setdefault("fields", {})
    meta.setdefault("followup_questions", [])
    meta.setdefault("history", [])
    meta.setdefault("themes", {})
    return meta


def dump_agent_meta(meta: dict[str, Any]) -> str:
    return json.dumps(meta, indent=2, sort_keys=True)


def build_question_catalog(
    sections: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    catalog: dict[str, dict[str, Any]] = {}
    for section in sections:
        for question in section["questions"]:
            catalog[question["id"]] = {
                "label": question.get("label", question["id"]),
                "required": question.get("required", True),
                "section_idx": section["section_idx"],
                "type": question.get("type", "text"),
            }
    return catalog


def _compose_intake_context(row: dict[str, Any]) -> str:
    ordered_fields = [
        ("project_name", "Project Title"),
        ("short_project_title", "Short Project Title"),
        ("ald", "ALD"),
        ("primary_contact", "Primary Contact Person"),
        ("data_owner", "Data Owner"),
        ("project_description", "Verbose project description"),
        ("context_files_text", "Context Files Text"),
        ("data_composition", "Verbose data composition"),
        ("project_url", "Project URLs and identifiers"),
    ]
    parts = []
    for key, label in ordered_fields:
        value = row.get(key, "")
        if _has_text(value):
            parts.append(f"{label}: {str(value).strip()}")
    return "\n".join(parts)


def _field(
    answer: str = "",
    *,
    status: str,
    confidence: str,
    rationale: str,
    source: str,
) -> dict[str, str]:
    return {
        "answer": answer.strip(),
        "status": status,
        "confidence": confidence,
        "rationale": rationale,
        "source": source,
    }


def _normalize_theme_key(key: str) -> str:
    stripped = key.strip()
    if stripped in THEME_TO_PROMPT:
        return stripped
    for theme, prompt in THEME_TO_PROMPT.items():
        if stripped == prompt:
            return theme
    lowered = stripped.lower()
    for theme, prompt in THEME_TO_PROMPT.items():
        if lowered == prompt.lower():
            return theme
        if theme.replace("_", " ") in lowered:
            return theme
    return stripped


def _normalize_clarifications(clarifications: dict[str, str] | None,) -> dict[str, dict[str, str]]:
    normalized: dict[str, dict[str, str]] = {}
    for key, answer in (clarifications or {}).items():
        if not _has_text(answer):
            continue
        theme = _normalize_theme_key(key)
        normalized[theme] = {
            "question": THEME_TO_PROMPT.get(theme, key),
            "answer": answer.strip(),
        }
    return normalized


def _clarification_blob(theme_answers: dict[str, dict[str, str]]) -> str:
    parts = []
    for theme, item in theme_answers.items():
        title = THEME_TO_PROMPT.get(theme, item["question"])
        parts.append(f"{title}\nAnswer: {item['answer']}")
    return "\n\n".join(parts)


def _theme_status(
    theme: str,
    payload_fields: dict[str, dict[str, str]],
    existing_answers: dict[str, dict[str, str]],
) -> dict[str, Any]:
    fields = THEME_TO_FIELDS[theme]
    unresolved = []
    low_conf = []
    for qid in fields:
        field = payload_fields.get(qid, {})
        if field.get("status") in {"needs_user", "unknown"}:
            unresolved.append(qid)
        if field.get("confidence") == "low":
            low_conf.append(qid)
    return {
        "question": THEME_TO_PROMPT[theme],
        "fields": fields,
        "unresolved_fields": unresolved,
        "low_confidence_fields": low_conf,
        "answered": theme in existing_answers,
    }


def _build_ursa_prompt(
    row: dict[str, Any],
    sections: list[dict[str, Any]],
    clarifications: dict[str, str] | None,
) -> str:
    catalog = build_question_catalog(sections)
    theme_answers = _normalize_clarifications(clarifications)
    targets = []
    for qid, meta in catalog.items():
        if meta["section_idx"] == 0:
            continue
        themes = ",".join(FIELD_TO_THEMES.get(qid, []))
        detail = f" themes={themes}" if themes else ""
        if meta["type"] == "table":
            targets.append(
                f"{qid} ({meta['type']},{'required' if meta['required'] else 'optional'}{detail})")
        else:
            targets.append(
                f"{qid} ({'required' if meta['required'] else 'optional'}{detail}): {meta['label']}")

    clarification_blob = _clarification_blob(theme_answers)

    return (
        "You are a scientist or engineer working at Los Alamos National Laboratory completing a datasheet for scientific datasets. "
        "The input may come from peer-reviewed manuscripts (abstracts, methods, acknowledgments), "
        "technical reports, experiment documentation, or project summaries.\n\n"

        "# CRITICAL PARSING RULES\n\n"

        "1. EXTRACT SPECIFIC INFORMATION: Each question requires targeted, specific information. "
        "Do NOT copy entire paragraphs verbatim. Instead, identify and extract only the relevant facts.\n\n"

        "2. EACH ANSWER MUST BE UNIQUE: Every field should have a distinct answer tailored to that question. "
        "If multiple questions relate to similar themes, rephrase and focus each answer appropriately.\n\n"

        "3. PARSE BY DOCUMENT STRUCTURE: Identify where information appears in the source:\n"
        "   - Abstract/Summary → purpose (s2.1), intended use (s6.1)\n"
        "   - Methods section → data collection (s4.1, s4.2), preprocessing (s5.1)\n"
        "   - Data description → composition (s3.1-3.9), structure, formats\n"
        "   - Acknowledgments → funding (s2.3), institutions (s2.2)\n"
        "   - References/URLs → citations (s1.1), licenses (s7.4, s7.7)\n\n"

        "4. FIELD-SPECIFIC EXTRACTION EXAMPLES:\n"
        "   - s1.4 (data steward): Extract data steward information from SECTION 0 INTAKE's value for the 'data owner' key.\n"
        "   - s3.1 (what instances represent): Extract ONLY entity types, e.g., 'spectroscopic measurements of materials' not full description\n"
        "   - s3.2 (instance count): Extract ONLY numbers/approximations, e.g., '~10,000 samples' not methodological context\n"
        "   - s3.4 (data content): Extract ONLY format/structure, e.g., 'CSV files with 50 features per row' not motivation\n"
        "   - s4.1 (acquisition method): Extract ONLY collection process, e.g., 'automated sensor readings' not purpose\n"
        "   - s4.2 (instruments): Extract ONLY equipment names, e.g., 'Bruker XRD spectrometer' not full protocol\n"
        "   - s2.3 (funding): Extract ONLY grant info, e.g., 'NSF Grant #12345, DOE Contract DE-AC52' not team details\n"
        "   - s7.6 (data classification): Extract classification from SECTION 0 INTAKE's value for the 'classification' key.\n"
        "   - s8.2 (data owner contact): Extract from SECTION 0 INTAKE's value for the 'primary_contact' key if contact details specified.\n\n"

        "5. ANTI-REPETITION CHECKS:\n"
        "   - If composition fields (s3.1-s3.16) start looking identical, you're copying too much\n"
        "   - If collection fields (s4.1-s4.15) repeat the same text, extract more specifically\n"
        "   - Section 3 should describe DATA CONTENT, not methodology or purpose\n"
        "   - Section 4 should describe COLLECTION PROCESS, not data characteristics\n\n"

        "6. CONFIDENCE SCORING:\n"
        "   - HIGH: Extracted specific fact directly stated (number, institution name, instrument model)\n"
        "   - MEDIUM: Inferred from context with reasonable certainty\n"
        "   - LOW: Uncertain extraction or broad inference; prefer 'needs_user' status\n\n"

        "7. STATUS ASSIGNMENT:\n"
        "   - 'filled': Confident answer extracted from source material\n"
        "   - 'needs_user': Insufficient evidence in source, user clarification required\n"
        "   - 'unknown': Field not applicable or no relevant information available\n\n"

        "# EXAMPLE TRANSFORMATION\n\n"
        "BAD (verbatim copying):\n"
        "  s3.1: 'This dataset contains spectroscopic measurements collected at LANL for machine learning applications...'\n"
        "  s3.2: 'This dataset contains spectroscopic measurements collected at LANL for machine learning applications...'\n"
        "  s3.4: 'This dataset contains spectroscopic measurements collected at LANL for machine learning applications...'\n\n"

        "GOOD (targeted extraction):\n"
        "  s3.1: 'Spectroscopic measurement records, each representing X-ray diffraction patterns from material samples'\n"
        "  s3.2: 'Approximately 12,000 measurement instances across 150 material types'\n"
        "  s3.4: 'Raw spectroscopic data as HDF5 files containing intensity arrays (2048 channels) and metadata'\n\n"

        "# CLARIFICATION DECOMPOSITION\n\n"
        "CRITICAL: Thematic clarifications contain information for MULTIPLE fields. You MUST decompose them.\n\n"

        "Example clarification (ownership/funding theme):\n"
        "  'This material is based upon work supported by the U.S. Department of Energy, Office of Science, "
        "Office of Basic Energy Sciences, Geosciences program under Award Number LANL0123 to support CWJ. "
        "Research was supported by LDRD program under project number 20203210ER.'\n\n"

        "DECOMPOSE TO:\n"
        "  s2.2 (team): 'Christopher W Johnson (Los Alamos National Laboratory)'\n"
        "  s2.3 (funding): 'U.S. Department of Energy, Office of Science, Office of Basic Energy Sciences, "
        "Geosciences program, Award Number LANL0123; LANL LDRD program, project 20203210ER'\n"
        "  s1.3 (detective): 'Christopher W Johnson (contact email if provided)'\n\n"

        "Example clarification (composition theme):\n"
        "  'Data is DAS records from lab experiments to estimate permeability from flow noise. Size is about 50 Gb. "
        "Format is float64 in HDF5. Labels are flow rates. No preprocessing. No known errors. "
        "Data at https://doi.org/10.5281/zenodo.15360514'\n\n"

        "DECOMPOSE TO:\n"
        "  s3.1 (instances): 'DAS records from laboratory experiments to estimate permeability from flow noise'\n"
        "  s3.2 (count): 'Approximately 50 GB of data'\n"
        "  s3.4 (format): 'float64 arrays stored in HDF5 format'\n"
        "  s3.5 (labels): 'Flow rates included in HDF5 organization'\n"
        "  s5.1 (preprocessing): 'No preprocessing performed on raw data'\n"
        "  s3.9 (errors): 'No known errors or quality issues'\n"
        "  s1.1 (citation): 'https://doi.org/10.5281/zenodo.15360514'\n"
        "  s7.2 (distribution): 'Publicly available via Zenodo at https://doi.org/10.5281/zenodo.15360514'\n\n"

        "DECOMPOSITION RULES:\n"
        "1. Parse clarifications sentence-by-sentence to identify which field each piece answers\n"
        "2. Extract ONLY relevant portions - DO NOT copy entire clarification text\n"
        "3. Rewrite appropriately (e.g., 'Size is 50 Gb' → 'Approximately 50 GB' for s3.2)\n"
        "4. Route information to ALL applicable fields - one clarification often answers 5-10 questions\n"
        "5. DOIs/URLs populate: s1.1 (citation), s7.2 (distribution), s6.2 (papers)\n"
        "6. Funding with agency + award goes to s2.3 (keep both sponsor name AND number)\n"
        "7. Team/contact names go to s2.2, s1.3, s1.4, s8.1, s8.2 as appropriate\n"
        "8. LA-UR numbers indicate public release - populate s7.6 and generate follow-up about data access\n\n"

        "# YOUR TASK\n\n"
        "Parse the Section 0 intake and clarifications below. Extract specific, targeted information for each field. "
        "Ensure every answer is unique and addresses only that specific question.\n\n"

        "Return JSON only with this shape:\n"
        "{\n"
        '  "fields": {\n'
        '    "s2.1": {"answer": "...", "status": "filled|needs_user|unknown", "confidence": "high|medium|low", "rationale": "..."}\n'
        "  },\n"
        '  "followup_questions": ["..."],\n'
        '  "themes": {"purpose_and_use": {"unresolved_fields": ["s2.1"]}}\n'
        "}\n\n"
        "# THEME PROMPTS\n\n"
        + "\n".join(f"- {theme}: {prompt}" for theme,
                    prompt in THEME_TO_PROMPT.items())
        + "\n\n# TARGET FIELDS\n\n"
        + "\n".join(targets)
        + "\n\n# SECTION 0 INTAKE\n\n"
        + _compose_intake_context(row)
        + ("\n\n# THEMATIC CLARIFICATIONS\n\n" +
           clarification_blob if clarification_blob else "")
    )


def _run_ursa_autofill(
    *,
    chat_agent: ChatAgent,
    row: dict[str, Any],
    sections: list[dict[str, Any]],
    clarifications: dict[str, str] | None = None,
) -> dict[str, Any]:
    """
    Run metadata extraction using ChatAgent with conversation state.
    Maintains context across initial autofill and follow-up clarifications.
    """
    # Build extraction prompt with original context + any clarifications
    user_prompt = _build_ursa_prompt(row, sections, clarifications)
    payload = run_ursa_agent(chat_agent, user_prompt)

    # Ensure required structure
    payload.setdefault("fields", {})
    payload.setdefault("followup_questions", [])
    payload.setdefault("themes", {})
    payload["source"] = "ursa_chat_agent"

    # Normalize field metadata
    for field in payload["fields"].values():
        field.setdefault("confidence", "low")
        field.setdefault("rationale", "")
        field.setdefault("source", "ursa_chat_agent")

    return payload


def merge_autofill_result(
    row: dict[str, Any],
    payload: dict[str, Any],
    section_questions: list[dict[str, str]],
    *,
    previous_meta: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Merge autofill results into row data and metadata."""
    previous_meta = previous_meta or {}
    previous_fields = previous_meta.get("fields", {})
    updates: dict[str, Any] = {}
    merged_meta = deepcopy(previous_meta) if previous_meta else {}
    merged_meta.setdefault("fields", {})
    merged_meta.setdefault("history", [])
    merged_meta.setdefault("themes", {})

    for qid, field in payload.get("fields", {}).items():
        answer = str(field.get("answer", "") or "").strip()
        status = str(field.get("status", "unknown") or "unknown")
        current_value = str(row.get(qid, "") or "").strip()
        previous_answer = str(previous_fields.get(qid, {}).get("answer", "") or "").strip()
        should_write = False

        if status == "filled" and answer:
            if not current_value:
                should_write = True
            elif previous_answer and current_value == previous_answer:
                should_write = True

        if should_write:
            updates[qid] = answer

        question = next((s["label"] for s in section_questions if s["id"] == qid), None)
        merged_meta["fields"][qid] = {
            "question": question,
            "answer": answer,
            "status": status,
            "confidence": field.get("confidence", "low"),
            "rationale": field.get("rationale", ""),
            "source": field.get("source", payload.get("source", "heuristic")),
            "themes": FIELD_TO_THEMES.get(qid, []),
            "applied": should_write,
            "current_value_preserved": bool(current_value and not should_write),
        }

    merged_meta["followup_questions"] = payload.get("followup_questions", [])
    merged_meta["last_source"] = payload.get("source", "heuristic")
    merged_meta["themes"] = payload.get("themes", {})
    merged_meta["history"].append(
        {
            "source": payload.get("source", "heuristic"),
            "notes": payload.get("notes", []),
            "followup_count": len(payload.get("followup_questions", [])),
            "themes": sorted(payload.get("themes", {}).keys()),
        }
    )
    updates["agent_meta"] = dump_agent_meta(merged_meta)
    return updates, merged_meta


def build_followup_questions(
    row: dict[str, Any],
    payload: dict[str, Any],
    sections: list[dict[str, Any]],
    *,
    limit: int = 6,
) -> list[str]:
    """Build followup questions based on autofill results."""
    del sections
    existing_answers = _normalize_clarifications(
        _safe_json_loads(row.get("user_clarifications", ""), {})
    )
    payload_fields = payload.get("fields", {})
    has_project_description = _has_text(row.get("project_description", ""))
    has_data_composition = _has_text(row.get("data_composition", ""))
    has_project_url = _has_text(row.get("project_url", ""))
    theme_priority = [
        "ownership_funding_initiative",
        "purpose_and_use",
        "composition_and_structure",
        "provenance_and_review",
        "restrictions_distribution_licensing",
        "maintenance_and_lifecycle",
    ]

    selected: list[str] = []
    for theme in theme_priority:
        status = _theme_status(theme, payload_fields, existing_answers)
        if status["answered"] and not status["unresolved_fields"]:
            continue
        if theme == "purpose_and_use" and has_project_description and not status["unresolved_fields"]:
            continue
        if theme == "composition_and_structure" and has_data_composition and not status["unresolved_fields"]:
            continue
        if theme == "restrictions_distribution_licensing" and has_project_url and not status["unresolved_fields"]:
            continue
        needs_prompt = bool(
            status["unresolved_fields"]
            or (status["low_confidence_fields"] and not status["answered"])
        )
        if needs_prompt:
            selected.append(THEME_TO_PROMPT[theme])
        if len(selected) >= limit:
            break
    return selected


def summarize_autofill(
    payload: dict[str, Any],
    sections: list[dict[str, Any]],
) -> dict[str, list[dict[str, str]]]:
    """Summarize autofill results by status category."""
    catalog = build_question_catalog(sections)
    summary = {"filled": [], "needs_user": [],
               "unknown": [], "low_confidence": []}
    for qid, field in payload.get("fields", {}).items():
        item = {
            "qid": qid,
            "label": catalog.get(qid, {}).get("label", qid),
            "answer": str(field.get("answer", "") or ""),
            "confidence": str(field.get("confidence", "low") or "low"),
            "rationale": str(field.get("rationale", "") or ""),
            "themes": ", ".join(FIELD_TO_THEMES.get(qid, [])),
        }
        status = str(field.get("status", "unknown") or "unknown")
        summary.setdefault(status, []).append(item)
        if item["confidence"] == "low":
            summary["low_confidence"].append(item)
    return summary


# Public API functions for UI/CLI/MCP
def run_initial_autofill(
    project_id: int,
    sections: list[dict[str, Any]],
    interactive: bool = True,
    chat_agent: Optional[ChatAgent] = None
) -> AutofillResult:
    """
    Run initial URSA autofill for project.

    Args:
        project_id: Project ID
        sections: Datasheet sections
        interactive: If False, skip followup question generation
        chat_agent: Optional pre-configured ChatAgent (will create if None)

    Returns:
        AutofillResult with autofilled data and suggestions
    """
    if chat_agent is None:
        chat_agent = configure_chat_agent()

    # Get current datasheet
    row = get_datasheet(project_id, df_return=False)

    # Run URSA autofill
    payload = _run_ursa_autofill(
        chat_agent=chat_agent,
        row=row,
        sections=sections
    )

    # Build question catalog for merge
    all_questions = []
    for section in sections:
        all_questions.extend(section["questions"])

    # Merge results into datasheet
    df = get_datasheet(project_id, df_return=True)
    updates, merged_meta = merge_autofill_result(
        row, payload, all_questions, previous_meta=load_agent_meta(row)
    )

    # Update datasheet with merged results
    update_datasheet(project_id, updates)

    # Get updated datasheet
    updated_df = get_datasheet(project_id, df_return=True)

    # Generate summary
    summary = summarize_autofill(payload, sections)

    # Build followup questions (empty if non-interactive)
    followup_questions = []
    if interactive:
        # Get updated row for followup question generation
        updated_row = get_datasheet(project_id, df_return=False)
        followup_questions = build_followup_questions(updated_row, payload, sections)

    # Determine status
    if not interactive:
        status = "complete"
    elif followup_questions:
        status = "needs_clarification"
    elif summary.get("needs_user"):
        status = "needs_review"
    else:
        status = "complete"

    # Build confidence summary
    confidence_summary = {
        "filled": len(summary.get("filled", [])),
        "low_confidence": len(summary.get("low_confidence", [])),
        "needs_user": len(summary.get("needs_user", [])),
        "unknown": len(summary.get("unknown", []))
    }

    return AutofillResult(
        status=status,
        data=updated_df,
        confidence_summary=confidence_summary,
        followup_questions=followup_questions,
        suggestions=summary
    )


def run_followup_autofill(
    project_id: int,
    clarifications: dict[str, str],
    sections: list[dict[str, Any]],
    chat_agent: Optional[ChatAgent] = None
) -> AutofillResult:
    """
    Run followup autofill with user clarifications.

    Args:
        project_id: Project ID
        clarifications: Dict of question -> answer
        sections: Datasheet sections
        chat_agent: Optional pre-configured ChatAgent

    Returns:
        AutofillResult with refined autofilled data
    """
    if chat_agent is None:
        chat_agent = configure_chat_agent()

    # Get current datasheet
    row = get_datasheet(project_id, df_return=False)

    # Run URSA followup autofill
    payload = _run_ursa_autofill(
        chat_agent=chat_agent,
        row=row,
        sections=sections,
        clarifications=clarifications
    )

    # Build question catalog
    all_questions = []
    for section in sections:
        all_questions.extend(section["questions"])

    # Merge results
    df = get_datasheet(project_id, df_return=True)
    updates, merged_meta = merge_autofill_result(
        row, payload, all_questions, previous_meta=load_agent_meta(row)
    )

    # Update datasheet
    update_datasheet(project_id, updates)

    # Get updated datasheet
    updated_df = get_datasheet(project_id, df_return=True)

    # Generate summary
    summary = summarize_autofill(payload, sections)

    # Build additional followup questions
    updated_row = get_datasheet(project_id, df_return=False)
    followup_questions = build_followup_questions(updated_row, payload, sections)

    # Determine status
    if followup_questions:
        status = "needs_clarification"
    elif summary.get("needs_user"):
        status = "needs_review"
    else:
        status = "complete"

    confidence_summary = {
        "filled": len(summary.get("filled", [])),
        "low_confidence": len(summary.get("low_confidence", [])),
        "needs_user": len(summary.get("needs_user", [])),
        "unknown": len(summary.get("unknown", []))
    }

    return AutofillResult(
        status=status,
        data=updated_df,
        confidence_summary=confidence_summary,
        followup_questions=followup_questions,
        suggestions=summary
    )
