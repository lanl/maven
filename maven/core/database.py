"""
Database operations for MAVEN.

All DSI database operations with no UI dependencies.
"""

import os
import shutil
from typing import Any, Optional
import numpy as np
import pandas as pd
import re
from dsi.dsi import DSI

from maven.core.config import (
    AGENT_META_COLUMNS,
    DATACARD_SUFFIX,
    DATASHEET_SUFFIX,
    DATASHEET_TABLE,
    DSI_SYNC_TABLES,
    FILE_POINTERS_TABLE,
    MASTER_DB_PATH,
    MIGRATED_TABLE,
    OLD_DATACARD_SUFFIX,
    OLD_TIER1_MARKDOWN_TABLE,
    OLD_TIER1_YAML_TABLE,
    PROJECTS_TABLE,
    TIER1_DB_SUFFIX,
    TIER1_YAML_TABLE,
    TIER2_DB_SUFFIX,
    TIER_2_FILES_TABLE,
    TIER_2_TABLE,
    get_maven_dir,
)
from maven.core.models import ProjectInfo


def get_db(db_path: str) -> DSI:
    """
    Get DSI instance for database.

    Master DB stays SQLite; project (tier 1/2) DBs are DuckDB because the v2.0 datacard
    stores list-valued cells, which DSI's SQLite backend flattens to str(list).
    Matches origin/datacard_v2_final.
    """
    if db_path == get_master_db_name():
        return DSI(db_path, check_same_thread=False, silence_messages=True)
    return DSI(db_path, backend_name="DuckDB", silence_messages=True)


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
        return f"{cleaned}{TIER1_DB_SUFFIX}"
    maven_dir = get_maven_dir()
    if maven_dir is None:
        raise ValueError("MAVEN directory not configured")
    return str(maven_dir / f"{cleaned}{TIER1_DB_SUFFIX}")


def make_tier2_db_name(short_title: str, only_name: bool = False) -> str:
    """Generate Tier 2 database filename."""
    cleaned = short_title.strip().lower().replace(" ", "_").replace("/", "_")
    if only_name:
        return f"{cleaned}{TIER2_DB_SUFFIX}"
    maven_dir = get_maven_dir()
    if maven_dir is None:
        raise ValueError("MAVEN directory not configured")
    return str(maven_dir / f"{cleaned}{TIER2_DB_SUFFIX}")


def get_master_db_name() -> str:
    """Get master database path."""
    maven_dir = get_maven_dir()
    if maven_dir is None:
        raise ValueError("MAVEN directory not configured")
    return str(maven_dir / MASTER_DB_PATH)


def create_master_db() -> None:
    """Create master projects database if it doesn't exist, then migrate SQLite project DBs."""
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

    migrate_project_dbs_to_duckdb()


def migrate_project_dbs_to_duckdb() -> None:
    """
    Convert any SQLite tier 1/2 project DBs to DuckDB (see get_db).

    Must run before a pre-DuckDB project DB is opened. Converted paths are recorded in
    MIGRATED_TABLE so later runs only check new projects. Matches origin/datacard_v2_final.
    """
    master_db = get_master_db_name()
    if not os.path.exists(master_db):
        return

    store = get_db(master_db)
    projects_df = store.get_table(PROJECTS_TABLE, True)
    if projects_df.empty:
        store.close()
        return

    maven_dir = get_maven_dir()
    db_paths = [str(maven_dir / path) for column in ("tier1_db_path", "tier2_db_path")
                for path in projects_df[column] if path]

    if MIGRATED_TABLE in store.list(True):
        migrated_table_df = store.get_table(MIGRATED_TABLE, True)
        migrated_projects_list = migrated_table_df.iloc[:, 0].tolist()
        db_paths = list(set(db_paths) - set(migrated_projects_list))
        if not db_paths:
            store.close()
            return

    for db in db_paths:
        if os.path.exists(db) and store.t.identify_backend(db).lower() == "sqlite":
            backup_path = db + ".backup"
            shutil.copy2(db, backup_path)
            os.remove(db)
            temp_store = DSI(backup_path, check_same_thread=False, silence_messages=True)
            temp_store.process("DuckDB", db)
            temp_store.close()
            os.remove(backup_path)

    store.read({"project_files": db_paths}, "Collection", table_name=MIGRATED_TABLE)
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


def flattened_tier1_fields(yaml_dict: dict, parent_lists: bool = False) -> dict[str, dict[str, Any]] | list[str]:
    """
    Flatten the v2.0 breakdown YAML into dot-path -> field dict.

    Leaf dicts keep every breakdown key (type, options, visible, required, length, value, ...)
    because validation, preset filling, and the UI each read different keys.
    Matches origin/main semantics.

    Args:
        yaml_dict: Parsed genesis_v2.0_breakdown.yaml
        parent_lists: If True, return only the dot-paths of list-type parent sections (nested
            value dict, a "type" key, and length > 1). Length-1 list parents (contact.person,
            maintainer.person) are excluded so their children stay scalars.

    Returns:
        Dict of dot-path -> leaf field dict, or list of parent dot-paths when parent_lists=True
    """
    def walk(field, path, result):
        if not isinstance(field, dict):
            raise ValueError(f"Breakdown field '{path}' is not a dict: {field!r}")

        value = field.get("value")
        if not isinstance(value, dict):
            if not parent_lists:
                result[path] = field
            return

        if parent_lists and "type" in field and field["length"] > 1:
            result.append(path)
            return

        for key, child in value.items():
            walk(child, f"{path}.{key}", result)

    result = [] if parent_lists else {}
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

    # Only the v2.0 YAML table means Tier 1 exists; a leftover v1.2 markdown table alone does not
    if check_exists:
        store.close()
        return TIER1_YAML_TABLE in curr_tables

    curr_tables = [t for t in curr_tables if t not in [DATASHEET_TABLE, FILE_POINTERS_TABLE, *DSI_SYNC_TABLES]]
    all_tbls = {}
    for tbl in curr_tables:
        df = store.get_table(tbl, collection=True, update=update)
        all_tbls[tbl] = df
    store.close()
    return all_tbls


def get_tier1_dict(project_id: int) -> dict[str, Any]:
    """
    Get the Tier 1 v2.0 datacard row as dot-path -> value.

    DuckDB returns list cells as numpy arrays; they are converted back to lists so the
    form and datacard writer can index/extend them.

    Args:
        project_id: Project ID

    Returns:
        Flattened datacard dict, or {} if Tier 1 has not been generated
    """
    tier1_db = get_tier1_db_path(project_id)
    store = get_db(tier1_db)
    if TIER1_YAML_TABLE not in store.list(True):
        store.close()
        return {}

    tier1_vals = store.get_table(TIER1_YAML_TABLE, collection=True).iloc[0]
    tier1_dict = tier1_vals.map(lambda value: value.tolist() if isinstance(value, np.ndarray) else value).to_dict()
    store.close()
    return tier1_dict


def get_old_tier1_dict(project_id: int) -> dict[str, Any]:
    """
    Get the pre-rename datacard row (OLD_TIER1_YAML_TABLE) as dot-path -> value.

    A project that still has this table must be regenerated with the row as
    OLD_DATACARD_CONTEXT, then archive_old_tier1_tables. Matches origin/main.

    Args:
        project_id: Project ID

    Returns:
        Flattened old datacard dict, or {} if the project has no old table
    """
    tier1_db = get_tier1_db_path(project_id)
    store = get_db(tier1_db)
    if OLD_TIER1_YAML_TABLE not in store.list(True):
        store.close()
        return {}

    old_vals = store.get_table(OLD_TIER1_YAML_TABLE, collection=True).iloc[0]
    old_dict = old_vals.map(lambda value: value.tolist() if isinstance(value, np.ndarray) else value).to_dict()
    store.close()
    return old_dict


def archive_old_tier1_tables(project_id: int) -> None:
    """
    Rename OLD_TIER1_YAML_TABLE / OLD_TIER1_MARKDOWN_TABLE to "<name>_old" and clear their values.

    Run after the regenerated datacard is saved, so a failed regeneration leaves the old
    table in place and the next run migrates again. Missing tables are skipped. Matches origin/main.

    Args:
        project_id: Project ID
    """
    tier1_db = get_tier1_db_path(project_id)
    store = get_db(tier1_db)
    curr_tables = store.list(True)
    for table_name in (OLD_TIER1_YAML_TABLE, OLD_TIER1_MARKDOWN_TABLE):
        if table_name not in curr_tables:
            continue
        old_table_name = f"{table_name}_old"
        store.query(f"ALTER TABLE {table_name} RENAME TO {old_table_name}")

        old_df = store.get_table(old_table_name, True, True)
        old_df.iloc[0, 1:] = None
        store.update(old_df)
    store.close()


def save_tier1_dict(project_id: int, tier1_dict: dict[str, Any]) -> None:
    """
    Write the Tier 1 v2.0 datacard row: UPDATE if the table exists, else create it.

    UPDATE (not a second store.read) because DSI appends rows and get_tier1_dict reads row 0.

    Args:
        project_id: Project ID
        tier1_dict: Flattened datacard dict (dot-path -> value)
    """
    tier1_db = get_tier1_db_path(project_id)
    store = get_db(tier1_db)
    if TIER1_YAML_TABLE in store.list(True):
        query = f'UPDATE {TIER1_YAML_TABLE} SET ' + ", ".join(f'"{k}" = ?' for k in tier1_dict)
        store.query(query, params=list(tier1_dict.values()))
    else:
        store.read(tier1_dict, "Collection", table_name=TIER1_YAML_TABLE)
    store.close()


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

    # temp tier 2 copy made for HPC moves (name without "_tier2")
    tier2_temp_path = "".join(tier2_path.rsplit("_tier2", 1))
    if os.path.exists(tier2_temp_path):
        os.remove(tier2_temp_path)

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
    old_datacard_path = get_maven_dir() / (full_proj_name + OLD_DATACARD_SUFFIX)
    old_datacard_path.unlink(missing_ok=True)

    if len(projects_df) == 1:
        store.close()
        os.remove(get_master_db_name())
    else:
        projects_df["project_id"] = projects_df["project_id"].astype(int)
        projects_df = projects_df[projects_df["project_id"] != qid]
        store.update(projects_df)

        if MIGRATED_TABLE in store.list(True):
            migrated_dbs_df = store.get_table(MIGRATED_TABLE, True, True)
            migrated_dbs_df = migrated_dbs_df[~migrated_dbs_df["project_files"].isin([tier1_path, tier2_path])]
            store.update(migrated_dbs_df)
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
        short_title=row["tier1_db_path"].replace(TIER1_DB_SUFFIX, ""),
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
