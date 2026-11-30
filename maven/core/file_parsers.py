"""
File parsing utilities for MAVEN.

Extracts text from PDF, DOCX, PPTX files for context.
No Streamlit dependencies.
"""

from pathlib import Path
from typing import Union, Optional
import pypdf
import docx
from pptx import Presentation


def extract_text_from_pdf(file_path: Union[str, Path]) -> str:
    """
    Extract text from PDF file.

    Args:
        file_path: Path to PDF file

    Returns:
        Extracted text content
    """
    # text = []
    # with open(file_path, "rb") as f:
    #     reader = pypdf.PdfReader(f)
    #     for page in reader.pages:
    #         text.append(page.extract_text())
    # return "\n".join(text)
    reader = pypdf.PdfReader(file_path)
    chunks = []
    for page in reader.pages:
        chunks.append(page.extract_text() or "")
    return "\n".join(chunks)


def extract_text_from_docx(file_path: Union[str, Path]) -> str:
    """
    Extract text from DOCX file.

    Args:
        file_path: Path to DOCX file

    Returns:
        Extracted text content
    """
    # doc = docx.Document(file_path)
    # text = [paragraph.text for paragraph in doc.paragraphs]
    # return "\n".join(text)
    doc = docx.Document(file_path)
    return "\n".join(p.text for p in doc.paragraphs if p.text.strip())


def extract_text_from_pptx(file_path: Union[str, Path]) -> str:
    """
    Extract text from PPTX file.

    Args:
        file_path: Path to PPTX file

    Returns:
        Extracted text content
    """
    # prs = Presentation(file_path)
    # text = []
    # for slide in prs.slides:
    #     for shape in slide.shapes:
    #         if hasattr(shape, "text"):
    #             text.append(shape.text)
    # return "\n".join(text)
    prs = Presentation(file_path)
    text_parts = []

    for slide_number, slide in enumerate(prs.slides, start=1):
        text_parts.append(f"--- Slide {slide_number} ---")

        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                text_parts.append(shape.text.strip())

    return "\n".join(text_parts)


def parse_context_files(file_paths: list[Union[str, Path]]) -> tuple[str, list[str]]:
    """
    Parse multiple context files and combine text.

    Args:
        file_paths: List of paths to context files

    Returns:
        Tuple of (combined_text, warnings)
    """
    combined_text = []
    warnings = []

    for file_path in file_paths:
        path = Path(file_path)

        if not path.exists():
            warnings.append(f"File not found: {file_path}")
            continue

        try:
            suffix = path.suffix.lower()

            if suffix == ".pdf":
                text = extract_text_from_pdf(path)
            elif suffix in [".docx", ".doc"]:
                text = extract_text_from_docx(path)
            elif suffix == ".pptx":
                text = extract_text_from_pptx(path)
            elif suffix in [".txt", ".md"]:
                text = path.read_text(encoding="utf-8")
            else:
                warnings.append(f"Unsupported file type: {path.name}")
                continue

            combined_text.append(f"--- Content from {path.name} ---\n{text}\n")

        except Exception as e:
            warnings.append(f"Could not parse {path.name}: {e}")

    return "\n\n".join(combined_text), warnings


def validate_context_files(file_paths: list[Union[str, Path]]) -> tuple[bool, Optional[str]]:
    """
    Validate that context files exist and are readable.

    Args:
        file_paths: List of paths to validate

    Returns:
        Tuple of (all_valid, error_message)
    """
    for file_path in file_paths:
        path = Path(file_path)

        if not path.exists():
            return False, f"File not found: {file_path}"

        if not path.is_file():
            return False, f"Not a file: {file_path}"

        suffix = path.suffix.lower()
        supported = [".pdf", ".docx", ".doc", ".pptx", ".txt", ".md"]
        if suffix not in supported:
            return False, f"Unsupported file type: {path.name} (supported: {', '.join(supported)})"

    return True, None
