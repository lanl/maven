"""
Pydantic models for MAVEN core library.

Type-safe data structures for all MAVEN operations.
"""

from dataclasses import dataclass, field
from typing import Any, Optional
import pandas as pd


@dataclass
class AutofillResult:
    """Result from URSA autofill operation."""

    status: str  # "complete", "needs_review", "needs_clarification"
    data: pd.DataFrame  # Autofilled datasheet
    confidence_summary: dict[str, int]  # {filled: 45, low_confidence: 3, needs_user: 2}
    followup_questions: list[str] = field(default_factory=list)  # Empty if interactive=False
    suggestions: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # Low-confidence field explanations

    @property
    def is_complete(self) -> bool:
        """Check if autofill is complete (no followup questions)."""
        return self.status == "complete" or not self.followup_questions


@dataclass
class ProjectInfo:
    """Project metadata."""

    project_id: int
    short_title: str
    long_title: str
    description: str
    created_at: str
    has_moved: str  # "no" or path to data
    tier1_complete: bool = False
    tier2_complete: bool = False


@dataclass
class DatasheetSection:
    """Datasheet section data."""

    section_idx: int
    title: str
    questions: list[dict[str, Any]]
    is_complete: bool = False
    missing_required: list[str] = field(default_factory=list)


@dataclass
class Tier1Result:
    """Result from Tier 1 Genesis DC extraction."""

    yaml_output: dict[str, Any]
    markdown_output: str
    tables: dict[str, pd.DataFrame]  # Genesis DC tables


@dataclass
class HPCConfig:
    """HPC configuration for data movement."""

    hpc_system: str  # Must match ~/.ssh/config Host
    username: str
    hpc_staging: str
    hpc_campaign: str
    diana_endpoint: str
    local_data_path: str
    user_group: Optional[str] = None
    access_permissions: Optional[str] = None
    contact_email: Optional[str] = None
    using_ssh: str = "openssh"  # "openssh" or "putty"


@dataclass
class HPCMoveResult:
    """Result from HPC data movement."""

    success: bool
    campaign_path: str
    error_message: Optional[str] = None
    staging_moved: bool = False
    campaign_moved: bool = False
    diana_registered: bool = False


@dataclass
class ProjectStatus:
    """Complete project status."""

    project_info: ProjectInfo
    datasheet_complete: bool
    tier1_complete: bool
    tier2_complete: bool
    has_moved: bool
    campaign_path: Optional[str] = None
