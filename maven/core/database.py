"""
Database operations for MAVEN.

All DSI database operations with no UI dependencies.
"""

import os
from pathlib import Path
from typing import Any, Optional
import pandas as pd
import re
import yaml
from dsi.dsi import DSI

from maven.core.config import get_maven_dir
from maven.core.models import ProjectInfo

# Import AGENT_META_COLUMNS from autofill module
# Lazy import to avoid circular dependency
AGENT_META_COLUMNS = ["agent_meta", "user_clarifications"]

curr_dir = Path(__file__).parent
files_dir = curr_dir / "metadata_template"

# Table names
MASTER_DB_PATH = "maven.db"
PROJECTS_TABLE = "projects"
DATASHEET_TABLE = "datasheet"
FILE_POINTERS_TABLE = "metadata_file_paths"
TIER1_YAML_TABLE = "datacard_yaml"
TIER1_MARKDOWN_TABLE = "datacard_markdown"
TIER_2_TABLE = "data_and_hpc_info"
TIER_2_FILES_TABLE = "tier2_files"
DATASHEET_SUFFIX = "_datasheet.pdf"
DATACARD_SUFFIX = "_genesis_datacard_v2.0.yaml"
OLD_DATACARD_SUFFIX = "_genesis_datacard_v1.2.md"
GENESIS_DATACARD_BREAKDOWN_V2 = files_dir / "genesis_v2.0_breakdown.yaml"
GENESIS_DATACARD_REFERENCE_V2 = files_dir / "genesis_v2.0_reference_guide.md"
GENESIS_DATACARD_SCHEMA_V2 = files_dir / "genesis_v2.0.yaml"
# Legacy v1.2 references (archived)
GENESIS_MISSION_DATA_CARD_BREAKDOWN = files_dir / "genesis_v1.2_old" / "genesis_dc_v1.2_breakdown.yaml"
GENESIS_MISSION_DATA_CARD_MD = files_dir / "genesis_v1.2_old" / "genesis_dc_v1.2_MD.md"
GENESIS_MISSION_DATA_CARD_REFERENCE = files_dir / "genesis_v1.2_old" / "genesis_dc_v1.2_reference_guide.md"


def get_db(db_path: str) -> DSI:
    """Get DSI instance for database."""
    return DSI(db_path, check_same_thread=False, silence_messages=True)


def all_question_columns(sections: list[dict[str, Any]]) -> list[str]:
    """
    Get all question column names from datasheet sections.

    Args:
        sections: List of datasheet sections

    Returns:
        List of column names
    """
    cols: list[str] = []
    for section in sections:
        for q in section["questions"]:
            if q["id"] != "short_project_title":
                cols.append(q["id"])
    cols.extend(AGENT_META_COLUMNS)
    cols.append("context_files_text")
    cols.append("ROSY_ID")
    cols.append("ROSY_Z_NUMBER")
    return cols


def make_tier1_db_name(short_title: str, only_name: bool = False) -> str:
    """Generate Tier 1 database filename."""
    cleaned = short_title.strip().lower().replace(" ", "_").replace("/", "_")
    if only_name:
        return f"{cleaned}_tier1.db"
    maven_dir = get_maven_dir()
    if maven_dir is None:
        raise ValueError("MAVEN directory not configured")
    return str(maven_dir / f"{cleaned}_tier1.db")


def make_tier2_db_name(short_title: str, only_name: bool = False) -> str:
    """Generate Tier 2 database filename."""
    cleaned = short_title.strip().lower().replace(" ", "_").replace("/", "_")
    if only_name:
        return f"{cleaned}_tier2.db"
    maven_dir = get_maven_dir()
    if maven_dir is None:
        raise ValueError("MAVEN directory not configured")
    return str(maven_dir / f"{cleaned}_tier2.db")


def get_master_db_name() -> str:
    """Get master database path."""
    maven_dir = get_maven_dir()
    if maven_dir is None:
        raise ValueError("MAVEN directory not configured")
    return str(maven_dir / MASTER_DB_PATH)


def create_master_db() -> None:
    """Create master projects database if it doesn't exist."""
    store = get_db(get_master_db_name())
    master_dict = {
        "project_id": "",
        "project_name": "",
        "tier1_db_path": "",
        "tier2_db_path": "",
        "has_moved": ""
    }
    store.read(master_dict, "Collection", table_name=PROJECTS_TABLE)
    store.close()


def create_tier1_db(db_path: str, sections: list[dict[str, Any]]) -> None:
    """
    Create Tier 1 datasheet database.

    Args:
        db_path: Path to database file
        sections: Datasheet sections
    """
    question_cols = all_question_columns(sections)
    project_dict = {x: [""] for x in question_cols}

    store = get_db(db_path)
    store.read(project_dict, "Collection", DATASHEET_TABLE)
    store.close()


def create_tier2_db(db_path: str) -> None:
    """Create Tier 2 metadata database."""
    store = get_db(db_path)
    tier2_data_dict = {
        "local_data_path": "",
        "username": "",
        "hpc_system": "",
        "hpc_staging_space": "",
        "hpc_campaign_space": "",
        "user_group": "",
        "access_permissions": "",
        "diana_endpoint": "",
        "contact_email": "",
        "using_ssh": ""
    }
    store.read(tier2_data_dict, "Collection", table_name=TIER_2_TABLE)
    tier2_files_dict = {"filepaths": ""}
    store.read(tier2_files_dict, "Collection", table_name=TIER_2_FILES_TABLE)
    store.close()


def list_projects() -> pd.DataFrame:
    """List all projects."""
    store = get_db(get_master_db_name())
    project_df = store.query(
        f"SELECT project_id, project_name FROM {PROJECTS_TABLE} ORDER BY project_id ASC",
        True
    )
    store.close()
    return project_df


def get_tier1_db_path(project_id: int, only_name: bool = False) -> str:
    """Get Tier 1 database path for project."""
    store = get_db(get_master_db_name())
    df = store.query(
        f"SELECT tier1_db_path FROM {PROJECTS_TABLE} WHERE project_id = {project_id}",
        True
    )
    store.close()
    if only_name:
        return df.iloc[0, 0]
    maven_dir = get_maven_dir()
    if maven_dir is None:
        raise ValueError("MAVEN directory not configured")
    return str(maven_dir / df.iloc[0, 0])


def get_tier1_fields():
    tier1_cards = {}

    datacard_dict = yaml.safe_load(GENESIS_MISSION_DATA_CARD_BREAKDOWN.read_text(encoding="utf-8"))

    # creates a dict of all flattened fields whose value is if it is required or not (true/false)
    flattened_fields = flattened_tier1_fields(datacard_dict)

    # MD str
    tier1_cards["markdown_template"] = GENESIS_MISSION_DATA_CARD_MD.read_text(encoding="utf-8")

    # Reference guide str
    tier1_cards["card_reference"] = GENESIS_MISSION_DATA_CARD_REFERENCE.read_text(encoding="utf-8")

    return flattened_fields, tier1_cards, datacard_dict


def flattened_tier1_fields(yaml_dict: dict):
    def get_children(field):
        value = field.get("value")

        if isinstance(value, dict):
            return value
        if isinstance(value, list):
            children = {}
            for item in value:
                if isinstance(item, dict):
                    children.update(item)
            return children

        return {}

    def walk(field, path, result, in_conditional_block=False):
        children = get_children(field)

        # This is an actual field.
        if not children:
            # If inside a conditional block, mark as not required at UI level

            result[path] = field.get("required", False)
            return
            # if in_conditional_block:
            #     result[path] = False  # ← Don't validate conditionally required fields at UI level
            # else:
            #     result[path] = field.get("required", False)
            # return

        # Check if this field is a conditional alternative
        is_conditional = field.get("conditional_context") == "one_of_alternatives" 
        
        for key, child in children.items():
            child_path = f"{path}.{key}"
            if isinstance(child, dict):
                walk(child, child_path, result, is_conditional or in_conditional_block)
            else:
                result[child_path] = False

    result = {}
    for key, field_data in yaml_dict.items():
        walk(field_data, key, result)
    return result


def get_tier2_db_path(project_id: int, only_name: bool = False) -> str:
    """Get Tier 2 database path for project."""
    store = get_db(get_master_db_name())
    df = store.query(
        f"SELECT tier2_db_path FROM {PROJECTS_TABLE} WHERE project_id = {project_id}",
        True
    )
    store.close()
    if only_name:
        return df.iloc[0, 0]
    maven_dir = get_maven_dir()
    if maven_dir is None:
        raise ValueError("MAVEN directory not configured")
    return str(maven_dir / df.iloc[0, 0])


def get_datasheet(project_id: int, df_return: bool = False) -> pd.DataFrame | dict[str, Any]:
    """
    Get datasheet for project.

    Args:
        project_id: Project ID
        df_return: If True, return DataFrame; if False, return dict

    Returns:
        Datasheet data as DataFrame or dict
    """
    tier1_db = get_tier1_db_path(project_id)

    store = get_db(tier1_db)
    df = store.get_table(DATASHEET_TABLE, True)
    store.close()

    if df_return:
        return df
    return df.iloc[0].to_dict()


def update_datasheet(project_id: int, updates: dict[str, Any]) -> None:
    """
    Update datasheet fields.

    Args:
        project_id: Project ID
        updates: Dict of field_name -> value
    """
    if not updates:
        return

    tier1_db = get_tier1_db_path(project_id)
    store = get_db(tier1_db)

    query = f'UPDATE {DATASHEET_TABLE} SET ' + ", ".join(f'"{k}" = ?' for k in updates)
    store.query(query, params=list(updates.values()))
    store.close()


def get_tier1_table(project_id: int, update: bool = False, check_exists: bool = False) -> dict[str, pd.DataFrame] | bool:
    """
    Get Tier 1 tables (Genesis DC).

    Args:
        project_id: Project ID
        update: If True, return updateable tables
        check_exists: If True, just check if tables exist

    Returns:
        Dict of table_name -> DataFrame or bool if check_exists
    """
    tier1_db = get_tier1_db_path(project_id)
    store = get_db(tier1_db)

    curr_tables = store.list(True)
    curr_tables = [t for t in curr_tables if t not in [DATASHEET_TABLE, FILE_POINTERS_TABLE, "filesystem", "federated"]]

    if check_exists:
        store.close()
        return bool(curr_tables)

    all_tbls = {}
    for tbl in curr_tables:
        df = store.get_table(tbl, collection=True, update=update)
        all_tbls[tbl] = df
    store.close()
    return all_tbls


def update_tier1_table(project_id: int, update_tier1_df: pd.DataFrame) -> None:
    """Update Tier 1 table."""
    tier1_db = get_tier1_db_path(project_id)
    store = get_db(tier1_db)
    store.update(update_tier1_df)
    store.close()


def delete_project(qid: int) -> None:
    tier1_path = get_tier1_db_path(qid)
    if os.path.exists(tier1_path):
        os.remove(tier1_path)

    tier2_path = get_tier2_db_path(qid)
    if os.path.exists(tier2_path):
        os.remove(tier2_path)

    store = get_db(get_master_db_name())
    projects_df = store.get_table(PROJECTS_TABLE, True, True)

    matching_name = projects_df.loc[projects_df["project_id"] == str(qid), "project_name"]
    if not matching_name.empty:
        matching_name = matching_name.iloc[0]
    else:
        matching_name = projects_df.loc[projects_df["project_id"] == int(qid), "project_name"].iloc[0]
    full_proj_name = to_snake_case(matching_name)
    datasheet_path = get_maven_dir() / (full_proj_name + DATASHEET_SUFFIX)
    datasheet_path.unlink(missing_ok=True)
    datacard_path = get_maven_dir() / (full_proj_name + DATACARD_SUFFIX)
    datacard_path.unlink(missing_ok=True)

    if len(projects_df) == 1:
        store.close()
        os.remove(get_master_db_name())
    else:
        projects_df["project_id"] = projects_df["project_id"].astype(int)
        projects_df = projects_df[projects_df["project_id"] != qid]
        store.update(projects_df)
        store.close()

# def delete_project(project_id: int) -> None:
#     """Delete project and all associated databases."""
#     tier1_path = get_tier1_db_path(project_id)
#     if os.path.exists(tier1_path):
#         os.remove(tier1_path)

#     tier2_path = get_tier2_db_path(project_id)
#     if os.path.exists(tier2_path):
#         os.remove(tier2_path)

#     # Remove from master DB
#     store = get_db(get_master_db_name())
#     store.query(f"DELETE FROM {PROJECTS_TABLE} WHERE project_id = {project_id}")
#     store.close()


def get_project_info(project_id: int) -> ProjectInfo:
    """
    Get project information.

    Args:
        project_id: Project ID

    Returns:
        ProjectInfo object
    """
    store = get_db(get_master_db_name())
    df = store.query(
        f"SELECT * FROM {PROJECTS_TABLE} WHERE project_id = {project_id}",
        True
    )
    store.close()

    if df.empty:
        raise ValueError(f"Project {project_id} not found")

    row = df.iloc[0]
    return ProjectInfo(
        project_id=int(row["project_id"]),
        short_title=row["tier1_db_path"].replace("_tier1.db", ""),
        long_title=row["project_name"],
        description="",  # Not stored in master DB
        created_at="",  # Not tracked currently
        has_moved=row["has_moved"],
        tier1_complete=get_tier1_table(project_id, check_exists=True),
        tier2_complete=False  # TODO: Add check
    )


def create_project(
    short_title: str,
    long_title: str,
    description: str,
    sections: list[dict[str, Any]],
    context_text: str = ""
) -> int:
    """
    Create new project with databases.

    Args:
        short_title: Short project title
        long_title: Long project title
        description: Project description
        sections: Datasheet sections
        context_text: Optional context from uploaded files

    Returns:
        New project ID
    """
    # Check if master DB exists
    master_db = get_master_db_name()
    if not os.path.exists(master_db):
        create_master_db()

    # Get next project ID
    store = get_db(master_db)
    result = store.query(f"SELECT MAX(project_id) FROM {PROJECTS_TABLE}", True)
    next_id = 1 if result.iloc[0, 0] is None else int(result.iloc[0, 0]) + 1

    # Create Tier 1 and Tier 2 databases
    tier1_db_name = make_tier1_db_name(short_title, only_name=True)
    tier2_db_name = make_tier2_db_name(short_title, only_name=True)

    tier1_db_path = make_tier1_db_name(short_title)
    tier2_db_path = make_tier2_db_name(short_title)

    create_tier1_db(tier1_db_path, sections)
    create_tier2_db(tier2_db_path)

    # Add project to master DB
    project_row = {
        "project_id": next_id,
        "project_name": long_title,
        "tier1_db_path": tier1_db_name,
        "tier2_db_path": tier2_db_name,
        "has_moved": "no"
    }
    store.read(project_row, "Collection", table_name=PROJECTS_TABLE)
    store.close()

    # Initialize datasheet with section 0 data
    # Note: short_project_title is NOT a column (excluded in all_question_columns)
    # First insert a row (UPDATE requires existing row)
    tier1_store = get_db(tier1_db_path)
    question_cols = all_question_columns(sections)
    init_row = {col: "" for col in question_cols}
    init_row.update({
        "project_name": long_title,
        "project_description": description,
        "context_files_text": context_text
    })
    tier1_store.read(init_row, "Collection", table_name=DATASHEET_TABLE)
    tier1_store.close()

    return next_id


def to_snake_case(text: str) -> str:
    # Separate acronyms from normal words:
    # "HTTPServer" -> "HTTP_Server"
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", text)

    # Separate lowercase letters or numbers from capitals:
    # "sensorData" -> "sensor_Data"
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)

    # Replace whitespace, hyphens, punctuation, etc. with one underscore
    text = re.sub(r"[^A-Za-z0-9]+", "_", text)

    # Remove leading/trailing underscores and normalize case
    return text.strip("_").lower()


def get_conditional_info(field_path: str, yaml_dict: dict) -> dict | None:
    """
    Check if a field path is inside a conditional context block.
    Returns dict with conditional info if found, None otherwise.
    
    The discriminator field is a SIBLING of the conditional alternative,
    so we need to build the path correctly.
    
    Example:
    field_path = "discoverability.authors.person.given_name"
    
    Structure:
        authors:
        type: <discriminator>
        person: <conditional alternative>
            given_name: <this field>
            
    Returns: {
        "is_conditional": True,
        "discriminator": "type",
        "discriminator_path": "discoverability.authors.type",  # Sibling of person
        "alternative": "person"
    }
    """
    parts = field_path.split(".")

    # Walk the YAML structure following the path
    current = yaml_dict
    path_to_here = []

    for i, part in enumerate(parts):
        path_to_here.append(part)

        # Navigate into the structure
        if isinstance(current, dict):
            if part in current:
                current = current[part]
            elif "value" in current and isinstance(current["value"], dict):
                # Step into value dict
                current = current["value"]
                if part in current:
                    current = current[part]
                else:
                    return None
            else:
                return None
        else:
            return None

        # Check if THIS level has conditional_context
        if isinstance(current, dict) and current.get("conditional_context") == "one_of_alternatives":
            discriminator = current.get("condition_discriminator")

            # The discriminator is a SIBLING - go back to parent level
            # parent_path is everything EXCEPT the current part
            parent_path_parts = path_to_here[:-1]  # Remove the conditional alternative from path

            # Build discriminator path: parent + discriminator name
            discriminator_path_parts = parent_path_parts + [discriminator]

            return {
                "is_conditional": True,
                "discriminator": discriminator,
                "discriminator_path": ".".join(discriminator_path_parts),
                "alternative": part,  # The current part IS the alternative name
                "parent_path": ".".join(parent_path_parts)
            }

    return None