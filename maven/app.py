'''
###############################################################################
# This program is Open-Source under the BSD-3 License.                        #
#                                                                             #
# © 2026. Triad National Security, LLC. All rights reserved. O5152            #
#                                                                             #
# This program was produced under U.S. Government contract 89233218CNA000001  #
# for Los Alamos National Laboratory (LANL), which is operated by Triad       #
# National Security, LLC for the U.S. Department of Energy/National Nuclear   #
# Security Administration. All rights in the program are reserved by Triad    #
# National Security, LLC, and the U.S. Department of Energy/National Nuclear  #
# Security Administration. The Government is granted for itself and others    #
# acting on its behalf a nonexclusive, paid-up, irrevocable worldwide license #
# in this material to reproduce, prepare. derivative works, distribute copies #
# to the public, perform publicly and display publicly, and to permit others  #
# to do so.                                                                   #
# Redistribution and use in source and binary forms, with or without          #
# modification, are permitted provided that the following conditions are met: #
#                                                                             #  
# Redistributions of source code must retain the above copyright notice, this #
# list of conditions and the following disclaimer.                            #
# Redistributions in binary form must reproduce the above copyright notice,   #
# this list of conditions and the following disclaimer in the documentation   #
# and/or other materials provided with the distribution.                      #
# Neither the name of the copyright holder nor the names of its contributors  #
# may be used to endorse or promote products derived from this software       #
# without specific prior written permission.                                  #
#                                                                             #
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" #
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE   #
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE  #
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE   #
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR         #
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF        #
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS    #
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN     #
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)     #
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF      #
# THE POSSIBILITY OF SUCH DAMAGE.                                             #
###############################################################################


User provides required inputs and an LLM parses the responses to populate the required fields for:
1) MAVEN Datasheet
2) Findability Metadata
3) AI-Ready Data
4) DSI Move


Authors:
Christopher W Johnson (cwj@lanl.gov)
Vedant Iyer (iyer@lanl.gov)
'''
import json
import yaml
from typing import Any, Dict, List, Tuple
from pathlib import Path, PurePosixPath
import posixpath
import os
import streamlit as st
import pypdf
import docx
from pptx import Presentation
import pandas as pd
import numpy as np
import shutil
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
import html
import time
import subprocess
import shlex
import getpass
import socket
import re
import ast
import sys
import tempfile
try:
    from openai import OpenAI
except Exception:
    import platform
    st.error("Could not load OpenAI due to an SSL Error. If on a server, ensure you are using the latest global Python version.")
    py_version = platform.python_version()
    st.code(f"Current Python version: {py_version}")
    st.stop()
import httpx
# from linkml_runtime import SchemaView
from datetime import UTC, datetime, date
import requests
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
from textwrap import dedent
from importlib.metadata import version
from contextlib import redirect_stdout

from dsi.dsi import DSI
from dsi.sync import Sync

from maven.ursa_autofill import (
    AGENT_META_COLUMNS,
    build_followup_questions,
    load_agent_meta,
    merge_autofill_result,
    run_followup_autofill,
    run_initial_autofill,
    summarize_autofill,
)

from maven.lanl_checks import lanl_kerberos_check
from maven.genesis_dc_agent import run_tier1_yaml
from maven.datacard_agent import run_input_datacard
from ursa.agents.chat_agent import ChatAgent
try:
    from ursa.util.http import inject_truststore_into_ssl
    inject_truststore_into_ssl()
except ImportError:
    raise ImportError("Ensure you have ursa-ai>=0.15.8 downloaded from pypi")
from langchain.chat_models import init_chat_model

curr_dir = Path(__file__).parent
files_dir = curr_dir / "metadata_template"


# GENESIS v2.0 datacard files
GENESIS_DATACARD_BREAKDOWN_V2 = files_dir / "genesis_v2.0_breakdown.yaml"
GENESIS_DATACARD_REFERENCE_V2 = files_dir / "genesis_v2.0_reference_guide.md"

# Genesis datasheet 
datasheet_file = files_dir / "datasheet_sections.yaml"
SECTIONS = yaml.safe_load(datasheet_file.read_text(encoding="utf-8"))

REVIEW_SECTION_IDX = -1
FOLLOWUP_SECTION_IDX = -2

SECTION_BY_IDX = {s["section_idx"]: s for s in SECTIONS}
# exclude section 0 from all questions
ALL_QUESTIONS = {q["id"]:q.get("full_text", q["label"]) for s in SECTIONS for q in s["questions"] if s["section_idx"] != 0}


MASTER_DB_PATH = "maven.db"
PROJECTS_TABLE = "projects"
MIGRATED_TABLE = "migrated_projects"

DATASHEET_TABLE = "datasheet"
FILE_POINTERS_TABLE = "metadata_file_paths"
TIER1_YAML_TABLE = "genesis_datacard"
USER_INPUT_DATACARD_TABLE = "user_input_datacard"
OLD_TIER1_YAML_TABLE = "datacard_yaml"
OLD_TIER1_MARKDOWN_TABLE = "datacard_markdown"

FINDABILITY_TEMPLATE_TYPES = ["genesis", "user"]

USER_TEMPLATE_TABLE = "findability_template"

DATASHEET_SUFFIX = "_datasheet.pdf"
OLD_DATACARD_SUFFIX = "_genesis_datacard_v1.2.md"
DATACARD_SUFFIX = "_genesis_datacard_v2.0.yaml"

TIER_2_TABLE = "data_and_hpc_info"
TIER_2_FILES_TABLE = "tier2_files"

CONFIG_DIR = Path.home() / ".maven_config"
CONFIG_FILE = CONFIG_DIR / "files_location.txt"
API_KEYS_FILE = CONFIG_DIR / "ai_api_keys.txt"

MAVEN_FOLDER = "maven_files"

remote_script = curr_dir / "remote_move.py"
REMOTE_MOVE_SCRIPT = remote_script.read_text(encoding="utf-8")

remote_endpoint_script = curr_dir / "remote_register_endpoint.py"
REMOTE_REGISTER_ENDPOINT_SCRIPT = remote_endpoint_script.read_text(encoding="utf-8")

is_remote = any(os.environ.get(x) for x in ["SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"])

TEMP = 0.2

def get_maven_dir() -> Path | None:
    if not CONFIG_FILE.exists():
        return None

    path_str = CONFIG_FILE.read_text(encoding="utf-8").strip()
    if not path_str:
        return None

    path = Path(path_str).expanduser()

    if not path.is_dir() or not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        return None

    return path


def configure_chat_agent() -> ChatAgent:
    # Configure model
    llm = init_chat_model(model=os.getenv("AI_MODEL"),
                          base_url=os.getenv("AI_API_URL"),
                          api_key=os.getenv("AI_API_KEY"),
                          temperature=TEMP,
                          max_tokens=os.getenv("AI_MODEL_MAX_TOKENS")
                          )
    # Setup workspace and thread for conversation persistence
    workspace = Path(get_maven_dir()) / "ursa_workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    # Create ChatAgent with conversation state
    chat_agent = ChatAgent(llm=llm, workspace=workspace, autosave_metrics=False)
    return chat_agent


def save_maven_dir(path_str: str) -> bool:
    path = Path(path_str).expanduser()

    if not path.is_dir():
        st.error("That path is not a valid directory or does not exist.")
        return False

    if not path.is_absolute():
        st.error("Please provide an absolute directory path.")
        return False

    if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        st.error("You do not have read/write/access permission for that directory.")
        return False

    if path.name != MAVEN_FOLDER:
        path = path / MAVEN_FOLDER
    path.mkdir(parents=True, exist_ok=True)

    old_dir = get_maven_dir()
    if old_dir is not None and old_dir.resolve() != path.resolve():
        for item in old_dir.iterdir():
            target = path / item.name
            if target.exists():
                st.warning(f"Skipping move of {item.name} as it already exists in {path}.")
                continue
            shutil.move(str(item), str(target))

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(str(path.resolve()) + "\n")
    return True


def load_env_keys() -> None:
    if API_KEYS_FILE.exists():
        for line in API_KEYS_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()

            if not line or "=" not in line:
                return False

            key, value = line.split("=", 1)
            os.environ[key.strip()] = value.strip()
        if (not os.environ.get("AI_API_KEY") or not os.environ.get("AI_API_URL") or 
            not os.environ.get("AI_MODEL") or not os.environ.get("AI_MODEL_MAX_TOKENS")):
            return False
        return True
    return False


def get_db(db_path: str) -> DSI:
    if db_path == get_master_db_name():
        return DSI(db_path, check_same_thread=False, silence_messages=True)
    return DSI(db_path, backend_name="DuckDB", silence_messages=True)


def all_question_columns() -> List[str]:
    cols: List[str] = []
    for section in SECTIONS:
        for q in section["questions"]:
            if q["id"] != "short_project_title":
                cols.append(q["id"])
    cols.extend(AGENT_META_COLUMNS)
    cols.append("context_files_text")
    cols.append("ROSY_ID")
    cols.append("ROSY_Z_NUMBER")
    return cols


def make_tier1_db_name(short_title: str, only_name: bool = False) -> str:
    cleaned = short_title.strip().lower().replace(" ", "_").replace("/", "_")
    if only_name:
        return f"{cleaned}_tier1.db"
    maven_dir = get_maven_dir()
    return str(maven_dir / f"{cleaned}_tier1.db")


def make_tier2_db_name(short_title: str, only_name: bool = False) -> str:
    cleaned = short_title.strip().lower().replace(" ", "_").replace("/", "_")
    if only_name:
        return f"{cleaned}_tier2.db"
    maven_dir = get_maven_dir()
    return str(maven_dir / f"{cleaned}_tier2.db")


def get_master_db_name() -> str:
    maven_dir = get_maven_dir()
    return str(maven_dir / MASTER_DB_PATH)


def create_master_db():
    store = get_db(get_master_db_name())
    master_dict = {"project_id": "", "project_name": "", "tier1_db_path": "",
                   "tier2_db_path": "", "has_moved": "", "findability_choice": ""}
    store.read(master_dict, "Collection", table_name=PROJECTS_TABLE)

    # migrate any tier 1 and tier 2 dbs that are sqlite to duckdb -- have to do this every run
    projects_df = store.get_table(PROJECTS_TABLE, True)
    if not projects_df.empty:
        db_paths = [str(get_maven_dir() / path) for column in ("tier1_db_path", "tier2_db_path") for path in projects_df[column]]

        if MIGRATED_TABLE in store.list(True):
            migrated_table_df = store.get_table(MIGRATED_TABLE, True)
            migrated_projects_list = migrated_table_df.iloc[:, 0].tolist()
            db_paths = list(set(db_paths) - set(migrated_projects_list))
            if not db_paths:
                store.close()
                return

        for db in db_paths:
            if os.path.exists(db) and store.t.identify_backend(db).lower() == "sqlite":
                shutil.copy2(db, db+".backup")
                os.remove(db)
                temp_store = DSI(db+".backup", check_same_thread=False, silence_messages=True)
                temp_store.process("DuckDB", db)
                temp_store.close()
                os.remove(db+".backup")

        store.read({"project_files": db_paths}, "Collection", table_name=MIGRATED_TABLE)
    store.close()

def create_tier1_db(db_path: str):
    question_cols = all_question_columns()
    project_dict = {x: [""] for x in question_cols}

    store = get_db(db_path)
    store.read(project_dict, "Collection", DATASHEET_TABLE)
    store.close()


def create_tier2_db(db_path: str):
    store = get_db(db_path)
    tier2_data_dict = {"local_data_path": "", "username": "", "hpc_system": "",
                "hpc_staging_space": "", "hpc_campaign_space": "", "user_group": "", 
                "access_permissions": "", "diana_endpoint": "", "contact_email": "", "using_ssh": ""}
    store.read(tier2_data_dict, "Collection", table_name=TIER_2_TABLE)
    tier2_files_dict = {"filepaths": ""}
    store.read(tier2_files_dict, "Collection", table_name=TIER_2_FILES_TABLE)
    store.close()


def list_projects() -> pd.DataFrame:
    store = get_db(get_master_db_name())
    project_df = store.query(f"SELECT project_id, project_name FROM {PROJECTS_TABLE} ORDER BY project_id ASC", True)
    store.close()
    return project_df


def get_tier1_db_path(project_id: int, only_name: bool = False) -> str:
    store = get_db(get_master_db_name())
    df = store.query(f"SELECT tier1_db_path FROM {PROJECTS_TABLE} WHERE project_id = {project_id}", True)
    store.close()
    if only_name:
        return df.iloc[0, 0]
    maven_dir = get_maven_dir()
    return str(maven_dir / df.iloc[0, 0])


def get_tier2_db_path(project_id: int, only_name: bool = False) -> str:
    store = get_db(get_master_db_name())
    df = store.query(f"SELECT tier2_db_path FROM {PROJECTS_TABLE} WHERE project_id = {project_id}", True)
    store.close()
    if only_name:
        return df.iloc[0, 0]
    maven_dir = get_maven_dir()
    return str(maven_dir / df.iloc[0, 0])


def get_datasheet(qid: int, df_return=False) -> pd.DataFrame | Dict[str, Any]:
    tier1_db = get_tier1_db_path(qid)

    store = get_db(tier1_db)
    df = store.get_table(DATASHEET_TABLE, True)
    store.close()

    if df_return:
        return df
    return df.iloc[0].to_dict()


def update_datasheet(qid: int, updates: Dict[str, Any]) -> None:
    if not updates:
        return

    tier1_db = get_tier1_db_path(qid)
    store = get_db(tier1_db)

    query = (f'UPDATE {DATASHEET_TABLE} SET ' + ", ".join(f'"{k}" = ?' for k in updates))
    store.query(query, params=list(updates.values()))
    store.close()


def get_genesis_table(project_id: int, check_exists=False) -> dict | bool:
    tier1_db = get_tier1_db_path(project_id)
    store = get_db(tier1_db)
    curr_tables = store.list(True)
    if check_exists:
        store.close()
        if TIER1_YAML_TABLE not in curr_tables:
            return False
        return True

    if TIER1_YAML_TABLE not in curr_tables:
        store.close()
        return {}
    tier1_vals = store.get_table(TIER1_YAML_TABLE, collection=True).iloc[0]
    tier1_dict = tier1_vals.map(lambda value: value.tolist() if isinstance(value, np.ndarray) else value).to_dict()
    store.close()
    return tier1_dict


def get_findability_choice(project_id: int) -> str | None:
    store = get_db(get_master_db_name())
    choice = store.query(f"SELECT findability_choice FROM {PROJECTS_TABLE} WHERE project_id = {project_id}", True).iloc[0, 0]

    if choice is None:
        store1 = get_db(get_tier1_db_path(project_id))
        curr_tables = store1.list(True)
        store1.close()
        if TIER1_YAML_TABLE in curr_tables and USER_INPUT_DATACARD_TABLE not in curr_tables:
            choice = "genesis"
        elif TIER1_YAML_TABLE not in curr_tables and USER_INPUT_DATACARD_TABLE in curr_tables:
            choice = "user"
        elif TIER1_YAML_TABLE in curr_tables and USER_INPUT_DATACARD_TABLE in curr_tables:
            choice = "genesis"
        elif OLD_TIER1_YAML_TABLE in curr_tables:
            choice = "genesis"

        if choice is not None:
            store.query(f"UPDATE {PROJECTS_TABLE} SET findability_choice = ? WHERE project_id = ?", params=[choice, project_id])

    store.close()

    return choice # if choice in (FINDABILITY_TEMPLATE_TYPES[0], FINDABILITY_TEMPLATE_TYPES[1]) else None


def findability_card_exists(project_id: int) -> bool:
    choice = get_findability_choice(project_id)
    if choice is None:
        return False
    store = get_db(get_tier1_db_path(project_id))
    curr_tables = store.list(True)
    if choice == "genesis" and TIER1_YAML_TABLE in curr_tables:
        return True
    elif choice == "user" and USER_INPUT_DATACARD_TABLE in curr_tables:
        return True
    return False


def get_findability_card(project_id: int) -> Dict[str, Any]:
    choice = get_findability_choice(project_id)
    if choice == FINDABILITY_TEMPLATE_TYPES[0]:
        table_name = TIER1_YAML_TABLE
    else:
        table_name = USER_INPUT_DATACARD_TABLE

    store = get_db(get_tier1_db_path(project_id))
    if table_name not in store.list(True):
        store.close()
        return {}
    values = store.get_table(table_name, collection=True).iloc[0]
    card = values.map(lambda value: value.tolist() if isinstance(value, np.ndarray) else value).to_dict()
    store.close()
    return card


def update_findability_choice(project_id: int, choice: str) -> None:
    store = get_db(get_master_db_name())
    store.query(f"UPDATE {PROJECTS_TABLE} SET findability_choice = ? WHERE project_id = ?", params=[choice, project_id])
    store.close()


def flatten_input_datacard(value: Any, prefix: str = "") -> Dict[str, Any]:
    """Flatten an arbitrary mapping while leaving lists as editable leaf values."""
    if not isinstance(value, dict):
        raise ValueError("The datacard template must be a YAML or JSON object at its top level.")
    flattened: Dict[str, Any] = {}
    for key, child in value.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(child, dict) and child:
            flattened.update(flatten_input_datacard(child, path))
        else:
            flattened[path] = child
    return flattened


def rebuild_input_datacard(flattened: Dict[str, Any]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for path, value in flattened.items():
        current = result
        parts = path.split(".")
        for part in parts[:-1]:
            current = current.setdefault(part, {})
        current[parts[-1]] = value
    return result


def delete_project(qid: int) -> None:
    tier1_path = get_tier1_db_path(qid)
    if os.path.exists(tier1_path):
        os.remove(tier1_path)

    hidden_user_db = str(get_maven_dir() / f".{get_tier1_db_path(qid, True).removesuffix("_tier1.db")}.db")
    if os.path.exists(hidden_user_db):
        os.remove(hidden_user_db)

    tier2_path = get_tier2_db_path(qid)
    if os.path.exists(tier2_path):
        os.remove(tier2_path)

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
    # old datacard deletion
    old_datacard_path = get_maven_dir() / (full_proj_name + OLD_DATACARD_SUFFIX)
    old_datacard_path.unlink(missing_ok=True)

    if len(projects_df) == 1:
        store.close()
        os.remove(get_master_db_name())
    else:
        projects_df["project_id"] = projects_df["project_id"].astype(int)
        projects_df = projects_df[projects_df["project_id"] != qid]
        store.update(projects_df)

        migrated_dbs_df = store.get_table(MIGRATED_TABLE, True, True)
        migrated_dbs_df = migrated_dbs_df[~migrated_dbs_df["project_files"].isin([tier1_path, tier2_path])]
        store.update(migrated_dbs_df)
        store.close()


def genesis_template_items():
    datacard_dict = yaml.safe_load(GENESIS_DATACARD_BREAKDOWN_V2.read_text(encoding="utf-8"))

    # Reference guide str
    reference_guide = GENESIS_DATACARD_REFERENCE_V2.read_text(encoding="utf-8")

    # creates a dict of all flattened leaf nodes whose value is dict of required or not and visible or not
    # ex: fieldA: {required: true, visible: false, value: 'some value' or '' or []}
    flattened_fields = flattened_genesis_fields(datacard_dict)

    return datacard_dict, reference_guide, flattened_fields


def flattened_genesis_fields(yaml_dict: dict, parent_lists = False):

    def walk(field, path, result, parent_lists):
        children = {}
        value = field.get("value")
        if isinstance(value, dict):
            children = value

        # This is an actual field.
        if not children and not parent_lists:
            result[path] = field
            return
        if children and parent_lists and "type" in field.keys() and field["length"] > 1:
            result.append(path)
            return

        for key, child in children.items():
            child_path = f"{path}.{key}"
            walk(child, child_path, result, parent_lists)

    result = [] if parent_lists else {}
    for key, field_data in yaml_dict.items():
        walk(field_data, key, result, parent_lists)
    return result


def complete_preset_genesis_values(datacard_dict, flattened_fields, tier1_dict):
    # first fill default values for any dataset
    for field_name, flattened_dict in flattened_fields.items():
        leaf_value = flattened_dict["value"]
        # identify which leaf nodes are lists and clean them up
        if flattened_dict["type"] == "list":
            if tier1_dict[field_name] in ("", None):
                tier1_dict[field_name] = []
            elif isinstance(tier1_dict[field_name], list):
                cleaned_vals = [x for x in tier1_dict[field_name] if x not in (None, "")]
                tier1_dict[field_name] = cleaned_vals
            else:
                st.error(f"{field_name} value in AI model output must be empty string or list. Try again.")
                st.stop()
        elif flattened_dict["type"] == "dropdown" and tier1_dict[field_name] not in ("", None) and flattened_dict["visible"]:
            val = tier1_dict[field_name]
            if isinstance(val, list):
                val = val[0] if val else ""
            tier1_dict[field_name] = val if val in flattened_dict["options"] else ""
        elif tier1_dict[field_name] in ("", None):
            tier1_dict[field_name] = leaf_value

    # now fill values specific to this maven run with this dataset
    store = get_db(get_master_db_name())
    projects_df = store.get_table(PROJECTS_TABLE, True, True)
    store.close()

    matching_name = projects_df.loc[projects_df["project_id"] == str(qid), "project_name"]
    if not matching_name.empty:
        matching_name = matching_name.iloc[0]
    else:
        matching_name = projects_df.loc[projects_df["project_id"] == int(qid), "project_name"].iloc[0]
    full_proj_name = to_snake_case(matching_name)
    datacard_filename = full_proj_name + DATACARD_SUFFIX
    today_date = date.today().isoformat()
    ai_model_name = os.getenv("AI_MODEL").removeprefix("openai:")
    match = re.search(r"\d.*", ai_model_name[5:])
    model_version = match.group() if match else ""
    ursa_version = version("ursa-ai")
    dataset_specific_values = {
        "discoverability.datacard.filename": datacard_filename,
        "discoverability.datacard.id.value": datacard_filename,
        "discoverability.datacard.created_date": today_date,
        "discoverability.datacard.updated_date": today_date,
        "discoverability.datacard.change_log.change_date": today_date,
        "discoverability.datacard.created_by.contribution_date": today_date,
        "discoverability.datacard.created_by.creator.ai_model.name": ai_model_name,
        "discoverability.datacard.created_by.creator.ai_model.version": model_version,
        "discoverability.datacard.created_by.creator.ai_model.accessed_date": today_date,
        "discoverability.datacard.created_by.creator.software.version": ursa_version,        
    }
    for field_name, new_value in dataset_specific_values.items():
        if field_name not in tier1_dict.keys():
            st.error(f"{field_name} not in AI model generated output. Try again")
            st.stop()
        tier1_dict[field_name] = new_value

    # now identify which parent fields are lists and make all their children lists too
    list_parents = flattened_genesis_fields(datacard_dict, True)
    for key, value in tier1_dict.items():
        for parent_name in list_parents:
            if parent_name in key:
                tier1_dict[key] = [value]
                break
    return tier1_dict


def complete_optional_genesis_fields(flattened_yaml_dict: dict[str, str], hpc_move = False, hpc_campaign_path = None, hpc_name = None):
    dataset_specific_values = {
        "governed_use.compliance.doe_data_management_plan": "",
        "governed_use.compliance.osti_elink2_metadata_compliant": "",
        "governed_use.compliance.irb_approved": "",
    }

    if hpc_move:
        today_date = date.today().isoformat()
        dsi_py_version = version("dsi-workflow")
        dataset_specific_values = {
            **dataset_specific_values,
            "accessibility.access.current_location": hpc_campaign_path,
            "accessibility.access.intended_repositories.name": f"DIANA {hpc_name} Campaign",
            "accessibility.access.intended_repositories.access_level": "Controlled",
            "accessibility.access.intended_repositories.is_primary": "Yes",
            "accessibility.access.intended_repositories.date_deposited": today_date,
            "accessibility.access.intended_repositories.data_services.name": "DSI",
            "accessibility.access.intended_repositories.data_services.endpoint": "pip install dsi-workflow",
            "accessibility.access.intended_repositories.data_services.authentication": "Certificate",
            "accessibility.access.intended_repositories.data_services.version": dsi_py_version,
        }

        # update datacard file name in the datacard itself
        store = get_db(get_master_db_name())
        projects_df = store.get_table(PROJECTS_TABLE, True, True)
        store.close()
        matching_name = projects_df.loc[projects_df["project_id"] == str(qid), "project_name"]
        if not matching_name.empty:
            matching_name = matching_name.iloc[0]
        else:
            matching_name = projects_df.loc[projects_df["project_id"] == int(qid), "project_name"].iloc[0]
        full_proj_name = to_snake_case(matching_name)
        datacard_filename = full_proj_name + DATACARD_SUFFIX
        flattened_yaml_dict["discoverability.datacard.filename"] = datacard_filename
        flattened_yaml_dict["discoverability.datacard.id.value"] = datacard_filename

    for key, value in dataset_specific_values.items():
        if key not in flattened_yaml_dict.keys():
            st.error(f"{key} not in AI model generated output. Try again")
            st.stop()
        # only overwrite if user left empty
        if flattened_yaml_dict[key] is None or flattened_yaml_dict[key] in ("", []):
            flattened_yaml_dict[key] = value

    return flattened_yaml_dict


def extract_text_from_pdf(file) -> str:
    reader = pypdf.PdfReader(file)
    chunks = []
    for page in reader.pages:
        chunks.append(page.extract_text() or "")
    return "\n".join(chunks)


def extract_text_from_docx(file) -> str:
    doc = docx.Document(file)
    return "\n".join(p.text for p in doc.paragraphs if p.text.strip())


def extract_text_from_pptx(file_path: str) -> str:
    prs = Presentation(file_path)
    text_parts = []

    for slide_number, slide in enumerate(prs.slides, start=1):
        text_parts.append(f"--- Slide {slide_number} ---")

        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                text_parts.append(shape.text.strip())

    return "\n".join(text_parts)


def parse_uploaded_context_files(uploaded_files) -> str:
    combined = []

    for uploaded_file in uploaded_files:
        remote_file = isinstance(uploaded_file, dict)
        filename = uploaded_file["name"] if remote_file else uploaded_file.name
        suffix = Path(filename).suffix.lower()
        context_file = uploaded_file["path"] if remote_file else uploaded_file

        try:
            if suffix == ".pdf":
                text = extract_text_from_pdf(context_file)
            elif suffix == ".docx":
                text = extract_text_from_docx(context_file)
            elif suffix in [".md", ".txt"]:
                text = (Path(context_file).read_text(encoding="utf-8") if remote_file
                        else context_file.getvalue().decode("utf-8"))
            elif suffix == ".pptx":
                text = extract_text_from_pptx(context_file)
            else:
                continue

            if text.strip():
                combined.append(
                    f'\n\n--- Uploaded file: {filename} ---\n\n{text}')

        except Exception as e:
            st.warning(f'Could not parse {filename}: {e}')

    return "\n".join(combined).strip()


def parse_uploaded_t2_files(uploaded_files) -> dict:
    combined = {}

    for uploaded_file in uploaded_files:
        t2_file = uploaded_file["path"] if is_remote else uploaded_file
        t2_file_name = uploaded_file["name"] if is_remote else uploaded_file.name
        suffix = Path(t2_file_name).suffix.lower()

        try:
            if suffix == ".csv":
                df = pd.read_csv(t2_file)
            elif suffix == ".tsv":
                df = pd.read_csv(t2_file, sep="\t")
            elif suffix == ".xlsx":
                with pd.ExcelFile(t2_file) as excel:
                    if len(excel.sheet_names) != 1:
                        st.warning(f"Skipping {t2_file_name} - expected only one sheet and found {len(excel.sheet_names)}")
                        continue
                    df = pd.read_excel(excel, sheet_name=0)
            else:
                continue

            combined[t2_file_name] = df

        except Exception as e:
            st.warning(f'Could not parse {t2_file_name}: {e}')

    return combined


def save_datasheet_pdf(df: pd.DataFrame, output_pdf: str):
    row = df.iloc[0]

    doc = SimpleDocTemplate(output_pdf, pagesize=letter)
    styles = getSampleStyleSheet()
    elements = []

    for section in SECTIONS:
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


def move_into_group(data, original_key, group_key):
    value = data[original_key]
    just_field_name = original_key.rsplit(".", 1)[-1]

    if group_key in data:
        # Group already exists.
        for index, val in enumerate(value):
            data[group_key][index][just_field_name] = val
        data.pop(original_key)
        return

    # Create the group at the original key's current position.
    rebuilt = {}

    for key, current_value in data.items():
        if key == original_key:
            rebuilt[group_key] = [{} for _ in range(len(current_value))]
            for index, val in enumerate(current_value):
                rebuilt[group_key][index][just_field_name] = val
        else:
            rebuilt[key] = current_value

    data.clear()
    data.update(rebuilt)


class LeafListDumper(yaml.SafeDumper):
    pass
LeafListDumper.add_representer(
    list,
    lambda dumper, value: dumper.represent_sequence(
        "tag:yaml.org,2002:seq",
        value,
        flow_style=all(
            not isinstance(item, (dict, list, tuple))
            for item in value
        ),
    ),
)

def save_genesis_datacard(qid: int, output_file: str, hpc_name = None, hpc_campaign_path = None):
    flattened_fields_dict = get_genesis_table(qid)

    if hpc_name is not None:
        flattened_fields_dict = complete_optional_genesis_fields(flattened_fields_dict, True, hpc_name, hpc_campaign_path)

    # reformat leaf nodes that are in parent list
    datacard_dict, _, _ = genesis_template_items()
    list_parents = flattened_genesis_fields(datacard_dict, True)
    for original_key in list(flattened_fields_dict.keys()):
        for parent_name in list_parents:
            if parent_name in original_key:
                move_into_group(flattened_fields_dict, original_key, parent_name)
                break

    yaml_portion = {}
    for flattened_key, value in flattened_fields_dict.items():
        keys = flattened_key.split(".")
        current = yaml_portion

        for key in keys[:-1]:
            current = current.setdefault(key, {})

        current[keys[-1]] = value

    front_matter = {
        **({"ResourceURI": f"{hpc_name}:{hpc_campaign_path}"} if hpc_name is not None else {}),
        **yaml_portion,
    }

    with open(output_file, "w", encoding="utf-8") as f:
        yaml.dump(front_matter, f, Dumper=LeafListDumper, default_flow_style=False, sort_keys=False)


def has_text(val: Any) -> bool:
    return isinstance(val, str) and val.strip() != ""


def is_required(q: Dict[str, Any]) -> bool:
    return q.get("required", True)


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


def section_complete(section_idx: int, row: Dict[str, Any]) -> Tuple[bool, List[str]]:
    section = SECTION_BY_IDX[section_idx]
    missing: List[str] = []

    for q in section["questions"]:
        if not is_required(q):
            continue

        qtype = q.get("type", "text")
        qid = q["id"]

        if qtype == "table":
            cols = q.get("columns", ["version", "date", "authors", "changes"])
            min_full = int(q.get("min_full_rows", 1))

            rows = parse_table_json(row.get(qid, ""))
            rows = update_table(rows, cols)
            full_rows = sum(1 for r in rows if is_full_table_row(r, cols))

            if full_rows < min_full:
                missing.append(qid)
        else:
            # skip short_project_title
            if not has_text(row.get(qid, "")) and qid != "short_project_title":
                missing.append(qid)

    # Special Section 0 rule: user must either upload context files OR fill all three fields
    if section_idx == 0:
        desc_id = "project_description"
        composition_id = "data_composition"
        urls_id = "project_url"

        has_context_file = has_text(row.get("context_files", "")) or has_text(
            row.get("context_files_text", ""))
        has_all_manual_context = all(
            has_text(row.get(qid, ""))
            for qid in [desc_id, composition_id, urls_id]
        )

        if not has_context_file and not has_all_manual_context:
            if is_remote:
                missing.append("Either input a valid file in Question 7 or complete all of Questions 8, 9, and 10.")
            else:
                missing.append("Either upload a file in Question 7 or complete all of Questions 8, 9, and 10.")

        # Check for API key configuration
        if not os.environ.get("AI_API_KEY"):
            missing.append("No API key found with this app. Set AI_API_KEY environment variable.")
        if not os.environ.get("AI_API_URL"):
            missing.append("No API base URL found with this app. Set AI_API_URL environment variable.")
        if not os.environ.get("AI_MODEL"):
            missing.append("No AI Model selected for this app. Set AI_MODEL environment variable.")
        if not os.environ.get("AI_MODEL_MAX_TOKENS"):
            missing.append("No AI Model Max Tokens selected for this app. Set AI_MODEL_MAX_TOKENS environment variable.")

    return (len(missing) == 0, missing)


def accessed_section_idx(row: Dict[str, Any], return_type) -> int:
    """
    Section 0 must be complete before user sees other sections.
    Return first incomplete section > 0.
    - If everything complete, return 0 or last section (if max return type).
    """
    ok0, _ = section_complete(0, row)
    if not ok0:
        return 0

    for idx in SECTION_BY_IDX:
        if idx == 0:
            continue
        ok, _ = section_complete(idx, row)
        if not ok:
            return idx

    if return_type == "first":
        return 0
    elif return_type == "max":
        return max(SECTION_BY_IDX)


def parse_table_json(val: Any) -> List[Dict[str, Any]]:
    if isinstance(val, str) and val.strip():
        try:
            data = json.loads(val)
            return data if isinstance(data, list) else []
        except json.JSONDecodeError:
            return []
    return []


def update_table(rows: List[Dict[str, Any]], cols: List[str]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        rr = {}
        for c in cols:
            rr[c] = "" if r.get(c) is None else r.get(c)
        out.append(rr)
    return out


def clear_context_file_state(qid_token: str) -> None:
    keys_to_remove = [
        f"context_files_widget__{qid_token}",
        f"context_files_uploader__{qid_token}",
        f"context_files_files_list__{qid_token}",
    ]

    for key in keys_to_remove:
        st.session_state.pop(key, None)


def apply_data_editor_diff(base_rows: List[Dict[str, Any]], diff: Dict[str, Any], cols: List[str]) -> List[Dict[str, Any]]:
    """
    base_rows: list of dict rows (original)
    diff: dict with keys edited_rows, added_rows, deleted_rows
    returns the updated base_rows (new version)
    """
    rows = update_table(list(base_rows), cols)

    edited = diff.get("edited_rows") or {}
    added = diff.get("added_rows") or []
    deleted = diff.get("deleted_rows") or []

    # deleted_rows is list of row indices --- delete from highest to lowest so indices don't shift
    for idx in sorted(deleted, reverse=True):
        if isinstance(idx, int) and 0 <= idx < len(rows):
            rows.pop(idx)

    # edited_rows is usually dict
    for idx_str, changes in edited.items():
        try:
            idx = int(idx_str)
        except Exception:
            idx = idx_str if isinstance(idx_str, int) else None
        if idx is None or not (0 <= idx < len(rows)) or not isinstance(changes, dict):
            continue
        for c in cols:
            if c in changes:
                rows[idx][c] = changes[c]

    # added_rows is usually list of dicts
    for r in added:
        if isinstance(r, dict):
            new_row = {c: r.get(c, "") for c in cols}
            rows.append(new_row)

    return update_table(rows, cols)


def is_full_table_row(r: Dict[str, Any], cols: List[str]) -> bool:
    # Checks if every column is empty --- cannot proceed with section 1
    for c in cols:
        v = r.get(c, None)
        if v is None:
            return False
        if isinstance(v, str) and v.strip() == "":
            return False
        if str(v).strip() == "":
            return False
    return True


def drop_all_empty_rows(rows: List[Dict[str, Any]], cols: List[str]) -> List[Dict[str, Any]]:
    def all_empty(r: Dict[str, Any]) -> bool:
        return all(str(r.get(c, "")).strip() == "" for c in cols)
    return [r for r in rows if isinstance(r, dict) and not all_empty(r)]


def _qid_token(active_qid: int | None) -> str:
    return "draft" if active_qid is None else f"qid{int(active_qid)}"


def apply_section_updates(section_idx: int, qid_token: str) -> Dict[str, Any]:
    updates: Dict[str, Any] = {}
    section = SECTION_BY_IDX[section_idx]
    for q in section["questions"]:
        col = q["id"]
        qtype = q.get("type", "text")
        key = f"q__{col}__{qid_token}"

        if qtype == "file_uploader":
            # Get the actual file objects to extract metadata
            files_list_key = f"{col}_files_list__{qid_token}"
            uploaded_files = st.session_state.get(files_list_key, [])

            # Store file metadata (names, types, sizes) as JSON
            if uploaded_files:
                file_metadata = [
                    {"name": f["name"], "size": f["size"]} if is_remote else {"name": f.name, "size": f.size}
                    for f in uploaded_files
                ]
                updates[col] = json.dumps(file_metadata)

                uploader_key = f"{col}_uploader__{qid_token}"
                if is_remote:
                    parsed_text = parse_uploaded_context_files(uploaded_files)
                else:
                    parsed_text = st.session_state.get(uploader_key, "")
                # Store extracted text separately
                updates["context_files_text"] = parsed_text
            else:
                continue

        elif qtype == "table":
            cols = q.get("columns", ["version", "date", "authors", "changes"])
            original_key = f"original__{col}__{qid_token}"
            widget_key = f"q__{col}__{qid_token}"

            if original_key not in st.session_state:
                continue

            base_rows = st.session_state.get(original_key, [])
            diff = st.session_state.get(widget_key, {})

            if isinstance(diff, dict) and {"edited_rows", "added_rows", "deleted_rows"} <= set(diff.keys()):
                new_rows = apply_data_editor_diff(base_rows, diff, cols)
            else:
                new_rows = diff if isinstance(diff, list) else base_rows

            new_rows = update_table(new_rows, cols)
            rows_to_save = drop_all_empty_rows(new_rows, cols)
            if not rows_to_save and base_rows:
                rows_to_save = drop_all_empty_rows(base_rows, cols)
            st.session_state[original_key] = keep_one_blank_row(new_rows, cols)
            updates[col] = json.dumps(rows_to_save)
        else:
            if key not in st.session_state:
                continue
            val = st.session_state[key]

            if section_idx == 0 and qid_token != "draft" and col == "project_name":
                maven_db_store = get_db(get_master_db_name())
                maven_db_store.query(f"UPDATE {PROJECTS_TABLE} SET project_name = ? WHERE project_id = ?", 
                                     params=[val.upper(), qid_token[3:]])
                maven_db_store.close()

            # check to ensure short title is not None
            if col == "short_project_title":
                if not val.strip():
                    st.error("Please fill all required fields before continuing:")
                    st.write("- Short Descriptive Title")
                    st.stop()

            # special check to see if short_project_title changed
            if col == "short_project_title" and token != "draft":
                project_id = int(qid_token[3:]) # qid3 or qid33
                # compare t1 db names, not full paths
                curr_tier1_name = get_tier1_db_path(project_id, True)
                new_tier1_name = make_tier1_db_name(val, True)

                if curr_tier1_name != new_tier1_name:
                    # make new tier2 name as well
                    tier2_db_path = get_tier2_db_path(project_id)
                    new_tier2_name = make_tier2_db_name(val, True)

                    store = get_db(get_master_db_name())

                    # if changed, check that new short title is not same as current ones
                    df = store.query(f"SELECT tier1_db_path FROM {PROJECTS_TABLE} WHERE project_id != {project_id}", True)
                    curr_proj_list = df["tier1_db_path"].str.removesuffix("_tier1.db").tolist()
                    if new_tier1_name.removesuffix("_tier1.db") in curr_proj_list:
                        st.error("Short Descriptive Title must be unique. A project with this title already exists locally.")
                        st.stop()

                    this_project = store.find(f"project_id = {project_id}", True, True)
                    this_project["tier1_db_path"] = new_tier1_name
                    this_project["tier2_db_path"] = new_tier2_name
                    store.update(this_project)
                    store.close()

                    new_tier1_path = make_tier1_db_name(val)
                    tier1_db_path = str(get_maven_dir() / curr_tier1_name)
                    shutil.copy2(tier1_db_path, new_tier1_path)
                    os.remove(tier1_db_path)

                    # check if tier2 db exists and only then copy
                    if os.path.exists(tier2_db_path):
                        new_tier2_path = make_tier2_db_name(val)
                        shutil.copy2(tier2_db_path, new_tier2_path)
                        os.remove(tier2_db_path)

                continue # don't add to updates
            if col == "project_name":
                val = val.upper()
            updates[col] = val
    return updates


def keep_one_blank_row(rows: List[Dict[str, Any]], cols: List[str]) -> List[Dict[str, Any]]:
    if rows and len(rows) > 0:
        return rows
    return [{c: "" for c in cols}]


def render_section(section_idx: int, row: Dict[str, Any], qid_token: str) -> None:
    section = SECTION_BY_IDX[section_idx]
    st.subheader(section["title"])

    if section.get("description"):
        for s in section["description"]:
            st.markdown(f"##### {s}")

    st.markdown("##### Please answer all questions with as much detail as possible. Even if a question does not apply, explain why")

    q_counter = 1
    for q in section["questions"]:
        qtype = q.get("type", "text")
        col = q["id"]
        required = is_required(q)

        q_num = f"**{q_counter}.** " if section_idx == 0 else f"**{col[1:]}** "
        q_counter += 1
        label = q_num + q["label"] + (" *" if required else " (optional)")
        caption = q.get("caption", None)

        if qtype == "file_uploader":
            if q.get("intro"):
                st.space()
                for i in q["intro"]:
                    if is_remote:
                        i = i.replace("Upload", "Input absolute path to")
                    st.markdown(f'<h5 style="color: #ff0000;">{i}</h5>', unsafe_allow_html=True)

            widget_key = f"{col}_widget__{qid_token}"
            key = f"{col}_uploader__{qid_token}"

            if is_remote:
                st.write("Enter absolute path to context files -- 1 per line")
                st.caption("NOTE: DO NOT enclose file name in quotes if it has spaces. Example: /home/user/context file.pdf")
            else:
                st.write(label)

            existing_files = parse_table_json(row.get(col, ""))
            if existing_files:
                st.info("Previously uploaded file(s): " + ", ".join(f.get("name", "unknown") for f in existing_files))

            files_list_key = f"{col}_files_list__{qid_token}"
            if is_remote:
                uploaded_files = st.text_area(label, key=widget_key, height=100, label_visibility="collapsed")

                uploaded_files = [{"path": p, "name": p.name, "size": p.stat().st_size} for line in uploaded_files.splitlines() 
                                  if (line1 := line.strip()) if (p := Path(line1)).is_file()]
                st.session_state[files_list_key] = uploaded_files
            else:
                uploaded_files = st.file_uploader(label, type=["pdf", "docx", "md", "txt", "pptx"], label_visibility="collapsed",
                                                accept_multiple_files=True, key=widget_key)
                if uploaded_files:
                    # Save file objects to session state for metadata extraction in apply_section_updates
                    st.session_state[files_list_key] = uploaded_files

                combined_text = parse_uploaded_context_files(uploaded_files)
                st.session_state[key] = combined_text
                if combined_text:
                    file_str = "file" if len(uploaded_files) == 1 else "files"
                    st.success(f"Uploaded {len(uploaded_files)} {file_str}.")

        elif qtype == "table":
            cols = q.get("columns", ["version", "date", "authors", "changes"])
            original_key = f"original__{col}__{qid_token}"

            if original_key not in st.session_state:
                existing = parse_table_json(row.get(col, ""))
                existing = update_table(existing, cols)
                if not existing:
                    existing = [dict.fromkeys(cols, "")]
                    existing = update_table(existing, cols)
                existing = keep_one_blank_row(existing, cols)
                st.session_state[original_key] = existing
            else:
                st.session_state[original_key] = keep_one_blank_row(
                    update_table(st.session_state[original_key], cols), cols)
            widget_key = f"q__{col}__{qid_token}"

            st.write(label)
            if caption is not None:
                st.caption(caption)
            st.data_editor(
                st.session_state[original_key],
                num_rows="dynamic",
                width="stretch",
                key=widget_key,
                column_config={
                    "version": st.column_config.TextColumn("Version"),
                    "date": st.column_config.TextColumn("Date"),
                    "authors": st.column_config.TextColumn("Authors"),
                    "changes": st.column_config.TextColumn("Changes"),
                },
            )

        elif qtype == "button":
            key = f"q__{col}__{qid_token}"
            values = q.get("values", [])
            st.write(label)
            if caption is not None:
                st.caption(caption)
            existing_value = row.get(col, "") or None

            index = None
            if existing_value in values:
                index = values.index(existing_value)

            st.radio(label, options=values, index=index, key=key, horizontal=False, label_visibility="collapsed")

        else:
            key = f"q__{col}__{qid_token}"
            st.write(label)
            if caption is not None:
                st.caption(caption)
            q_height = q.get("height", None)
            height = q_height if q_height is not None else 130

            value = row.get(col, "") or ""
            if col == "short_project_title" and qid_token != "draft":
                project_id = int(qid_token[3:]) # qid3 or qid33
                value = get_tier1_db_path(project_id, True).removesuffix("_tier1.db")
            st.text_area(label, value=value,
                         key=key, height=height, label_visibility="collapsed")


def go_to_section(qid: int, target_idx: int) -> None:
    st.session_state.active_qid = int(qid)
    st.session_state.section_idx = int(target_idx)


def commit_section0_and_create_row(section0_row: Dict[str, Any]) -> int:
    section0_row["project_name"] = section0_row["project_name"].upper()

    short_title = section0_row["short_project_title"]
    tier1_db_path = make_tier1_db_name(short_title)
    create_tier1_db(tier1_db_path)

    tier1_db_name = make_tier1_db_name(short_title, True)
    # do not make file, but add path to the projects table
    tier2_db_name = make_tier2_db_name(short_title, True)

    updates0 = {
        q["id"]: section0_row.get(q["id"], "")
        for q in SECTION_BY_IDX[0]["questions"]
        if q["id"] != "short_project_title"
    }

    if "context_files_text" in section0_row:
        updates0["context_files_text"] = section0_row["context_files_text"]

    project_store = get_db(tier1_db_path)
    project_store.read(updates0, "Collection", table_name=DATASHEET_TABLE)
    project_store.close()

    master_store = get_db(get_master_db_name())
    df = master_store.query(f"SELECT project_id FROM {PROJECTS_TABLE} ORDER BY project_id DESC LIMIT 1;", True)
    curr_proj_id = 1 if df.empty else int(df.iloc[0, 0]) + 1

    master_dict = {"project_id": curr_proj_id, "project_name": section0_row["project_name"],
                   "tier1_db_path": tier1_db_name, "tier2_db_path": tier2_db_name, "has_moved": "no"}
    master_store.read(master_dict, "Collection", table_name=PROJECTS_TABLE)
    master_store.close()

    return curr_proj_id


def render_autofill_review(row: Dict[str, Any]) -> None:    
    meta = load_agent_meta(row)
    payload = {"fields": meta.get("fields", {})}
    summary = summarize_autofill(payload, SECTIONS)

    source = meta.get("last_source", "Heuristic Autofill")
    st.write(f'## {source.replace("_", " ").title()} Review')
    st.write(" ")

    if summary["filled"]:
        st.write("#### Autofilled fields")
        st.write("##### Note: You can edit all autofilled fields after answering the clarification questions. " \
                "Some responses may be shortened in this preview, but the complete text will appear in the editable fields."
            )

        for item in summary["filled"][:12]:
            st.write(f"- **`{item['qid'][1:]}`** {item['label']}")
            st.caption(item["answer"][:240] if item["answer"]
                       else "No text stored.")
    st.write(" ")
    if summary["needs_user"] or summary["unknown"]:
        st.write("#### Fields that still need user input")
        for item in (summary["needs_user"] + summary["unknown"])[:12]:
            st.write(f"- **`{item['qid'][1:]}`** {item['label']}")
    st.write(" ")
    if summary["low_confidence"]:
        st.write("#### Low-confidence autofill")
        for item in summary["low_confidence"][:8]:
            st.write(f"- **`{item['qid'][1:]}`** {item['label']}")
            if item["rationale"]:
                st.caption(item["rationale"])
    st.write(" ")
    followups = meta.get("followup_questions", [])
    if followups:
        st.write("#### Suggested follow-up prompts (Answer on next screen)")
        for question in followups:
            st.write(f"- {question}")
    else:
        st.success(
            "No follow-up prompts were generated. You can continue to the remaining sections.")


def render_followup_form(row: Dict[str, Any], qid: int) -> None:
    st.subheader("Follow-Up Clarifications")
    meta = load_agent_meta(row)
    questions = meta.get("followup_questions") or build_followup_questions(
        row,
        {"fields": meta.get("fields", {})},
        SECTIONS,
    )
    if not questions:
        st.info("No clarification prompts remain. Continue to the datasheet sections.")
        return

    st.write("##### Clarifications can be skipped if the information is unknown or not applicable.")
    for idx, question in enumerate(questions, start=1):
        key = f"followup__{qid}__{idx}"
        question = re.sub(r' \(s\d{1,2}\.\d{1,2}\)$', '', question)
        st.write(f"**{idx}.** {question.replace("Section 0", "the Project Description")}")
        st.text_area(
            label=f"{idx}. {question}",
            key=key,
            height=140,
            label_visibility="collapsed"
        )


def collect_followup_answers(qid: int, questions: List[str]) -> Dict[str, str]:
    answers: Dict[str, str] = {}
    for idx, question in enumerate(questions, start=1):
        key = f"followup__{qid}__{idx}"
        value = st.session_state.get(key, "")
        if isinstance(value, str) and value.strip():
            answers[question] = value.strip()
    return answers


def route_after_autofill(row: Dict[str, Any]) -> int:
    target = accessed_section_idx(row, "first")
    if target == 0 and section_complete(0, row)[0]:
        return 1
    return target


def run_initial_autofill_for_project(chat_agent: ChatAgent, qid: int) -> Dict[str, Any]:
    row = get_datasheet(qid)
    payload = run_initial_autofill(chat_agent, row, SECTIONS)
    updates, _ = merge_autofill_result(
        row,
        payload,
        ALL_QUESTIONS,
        previous_meta=load_agent_meta(row),
    )
    update_datasheet(qid, updates)
    return get_datasheet(qid)


def run_followup_autofill_for_project(chat_agent: ChatAgent, qid: int, clarifications: Dict[str, str]) -> Dict[str, Any]:
    row = get_datasheet(qid)

    existing = {}
    current = row.get("user_clarifications", "")
    if isinstance(current, str) and current.strip():
        try:
            existing = json.loads(current)
        except json.JSONDecodeError:
            existing = {}
    existing.update(clarifications)
    payload = run_followup_autofill(chat_agent, row, clarifications, SECTIONS)
    updates, _ = merge_autofill_result(
        row,
        payload,
        ALL_QUESTIONS,
        previous_meta=load_agent_meta(row),
    )
    updates["user_clarifications"] = json.dumps(
        existing, indent=2, sort_keys=True)
    update_datasheet(qid, updates)
    return get_datasheet(qid)


def rebuild_yaml_structure(flattened_keys_dict):
    result = {}

    for flattened_key, value in flattened_keys_dict.items():
        parts = flattened_key.split(".")
        current = result

        for part in parts[:-1]:
            current = current.setdefault(part, {})

        current[parts[-1]] = value

    return result


def validate_rosy(rosy_id:str, rosy_z_num:int, verify_ssl=False):
    base_url = "https://rassti.lanl.gov"
    try:
        response = requests.get(base_url, verify=verify_ssl, timeout=10)
        response.raise_for_status()
    except requests.exceptions.RequestException as e:
        st.error(f"Failed to connect to {base_url}; check network. Error: {str(e)}")
        st.stop()

    test_url = f"{base_url}/api/query/rosy?submitter_znumber={rosy_z_num}&rosy_pid={rosy_id}"
    try:
        response = requests.get(
            test_url,
            verify=verify_ssl,
            timeout=2
        )
        response.raise_for_status()
        data = response.json()

        if data.get("error"):
            st.error("Error while checking if the ROSY ID was reviewed. Review ID and Z# fields.")
            st.stop()
        if not (data.get("rosy_pid") and data.get("submitter_znumber") and data.get("review_complete")):
            st.error("Error while checking if the ROSY ID was reviewed. Review ID and Z# fields.")
            st.stop()

        return data["review_complete"]

    except requests.exceptions.ConnectionError:
        st.error(f"Connection failed: Cannot connect to {base_url}. Ensure you are on an approved network.")
        st.stop()
    except requests.exceptions.HTTPError as e:
        if e.response.status_code == 404:
            st.error(f"ROSY API not found at {base_url}. Verify this is a valid ROSY endpoint.")
            st.stop()
        else:
            st.error(f"{str(e)}. Review ID and Z# fields")
            st.stop()
    except ValueError as e:
        st.error(f"Invalid JSON response from {base_url}: {str(e)}")
        st.stop()
    except Exception:
        st.error("Error accessing ROSY; ensure you are on an approved network.")
        st.stop()


@st.dialog("Confirm Data Changes", width="medium", dismissible=False)
def confirm_unchanged_data_dialog(qid: int, local_data: str):
    st.subheader(f"The data at '{local_data}' was recently moved")

    st.write("Has the local data changed since the last move?")

    yes_col, no_col = st.columns(2)
    with yes_col:
        if st.button("Unchanged", type="primary", width="stretch"):
            st.session_state.unchanged_data = True
            st.session_state.ran_change_dialog = True
            st.rerun()
    with no_col:
        if st.button("Changed", type="secondary", width="stretch"):
            st.session_state.unchanged_data = False
            st.session_state.ran_change_dialog = True
            st.rerun()


@st.dialog("Update Short Descriptive Title", width="medium", dismissible=False)
def update_short_project_title_dialog(qid: int, short_proj_name: str, hpc_campaign: str):

    st.subheader(f"The project '{short_proj_name}' already exists in '{hpc_campaign}'")
    st.write("Update the Short Descriptive Title by adding a suffix such as '_1' or entering a new short name.")

    curr_short_name = get_tier1_db_path(qid, True).removesuffix("_tier1.db")
    short_title_input = st.text_input("Short Project Title", value=curr_short_name)

    if st.button("Save", type="primary", width="stretch"):
        cleaned_name = short_title_input.strip()
        if not cleaned_name:
            st.error("Short Project Title cannot be empty.")
            st.stop()
        if curr_short_name.lower() == cleaned_name.replace(" ", "_").lower():
            st.error("Short Project Title cannot be the same.")
            st.stop()

        curr_tier1_path = get_tier1_db_path(qid)
        curr_tier2_path = get_tier2_db_path(qid)

        new_tier1_name = make_tier1_db_name(cleaned_name, True)
        new_tier2_name = make_tier2_db_name(cleaned_name, True)

        store = get_db(get_master_db_name())

        # check that new short title is not same as current local ones
        df = store.query(f"SELECT tier1_db_path FROM {PROJECTS_TABLE} WHERE project_id != {qid}", True)
        curr_proj_list = df["tier1_db_path"].str.removesuffix("_tier1.db").tolist()
        if new_tier1_name.removesuffix("_tier1.db") in curr_proj_list:
            st.error("Short Descriptive Title must be unique locally too. Please enter another title.")
            st.stop()

        this_project = store.find(f"project_id = {qid}", True, True)
        this_project["tier1_db_path"] = new_tier1_name
        this_project["tier2_db_path"] = new_tier2_name

        store.update(this_project)
        store.close()

        new_tier1_path = make_tier1_db_name(cleaned_name)
        new_tier2_path = make_tier2_db_name(cleaned_name)


        shutil.copy2(curr_tier1_path, new_tier1_path)
        os.remove(curr_tier1_path)

        shutil.copy2(curr_tier2_path, new_tier2_path)
        os.remove(curr_tier2_path)

        st.success("Short project title updated.")
        st.session_state.change_short_proj_title = False
        st.rerun()


@st.dialog("Update MAVEN Directory", width="medium")
def update_maven_dir_dialog():
    st.write("Enter a directory where MAVEN should store all metadata databases.")
    st.caption("NOTE: MAVEN will create its own folder here called 'maven_files'")

    curr_dir = str(get_maven_dir())
    dir_input = st.text_input("MAVEN Directory", value=curr_dir.removesuffix("maven_files"), key="update_maven_dir")

    if st.button("Save", type="primary", width="stretch"):
        if dir_input.endswith(("maven_files/", "maven_files")):
            st.error("Do not specify the 'maven_files' folder. MAVEN will create it separately")
            st.stop()

        if save_maven_dir(dir_input):
            # update migrated project table with new maven dir
            new_dir = str(get_maven_dir())
            store = get_db(get_master_db_name())
            if MIGRATED_TABLE in store.list(True):
                curr_migrated_tbl = store.get_table(MIGRATED_TABLE, True, True)
                mask = curr_migrated_tbl["project_files"].str.startswith(curr_dir, na=False)

                curr_migrated_tbl.loc[mask, "project_files"] = (
                    curr_migrated_tbl.loc[mask, "project_files"]
                    .str.replace(rf"^{re.escape(curr_dir)}", new_dir, regex=True)
                )
                store.update(curr_migrated_tbl)
            store.close()

            st.success("MAVEN Directory saved.")
            st.rerun()


@st.dialog("Update AI API Info", width="medium")
def update_api_info_dialog():
    st.subheader("Enter a new AI API Key and Base URL")

    st.write("AI API Key")
    api_key_input = st.text_input("AI API Key", value=os.environ.get("AI_API_KEY"), type="password",
                                label_visibility="collapsed", key="update_maven_api_key")

    st.write("AI Base URL")
    api_url_input = st.text_input("AI Base URL", value=os.environ.get("AI_API_URL"), label_visibility="collapsed",
                                key="update_maven_api_base_url")

    if st.button("Select New Model ➡", type="primary", width="stretch"):
        if not api_key_input.strip() or not api_url_input.strip():
                st.error("Please enter an AI API Key and Base URL")
                st.stop()

        if get_maven_dir():
            st.session_state.api_variables = [api_key_input.strip(), api_url_input.strip()]
            st.session_state.update_ai_info_screen = False
            st.session_state.select_model_screen = True
            st.rerun()


@st.dialog("Update AI API Info", width="medium", dismissible=False)
def update_ai_model_dialog():
    if st.session_state.select_model_screen:
        back_col, _ = st.columns([1, 2], width="stretch")
        with back_col:
            if st.button("⬅ Edit API Variables", width="stretch"):
                st.session_state.api_variables = []
                st.session_state.update_ai_info_screen = True
                st.session_state.select_model_screen = False
                st.rerun()

    st.subheader("Select a new AI Model to use with your API key")
    try:
        key, url = st.session_state.api_variables
        client = OpenAI(api_key=key, base_url=url, http_client=httpx.Client(verify=False))
        models = {model.id:int(model.model_dump().get('max_output_tokens') or 50000) for model in client.models.list().data}
    except Exception as e:
        st.error("Error finding models with the input AI API Key and Base URL")
        st.error(e)
        st.stop()

    st.write(f"##### Please review security guidelines and Rules of Use at your input base URL: {url}")

    selected_model = st.selectbox("val", list(models.keys()), label_visibility="collapsed",
                    index=list(models).index(os.environ.get("AI_MODEL")[7:]) if os.environ.get("AI_MODEL") and os.environ.get("AI_MODEL")[7:] in models.keys() else None,
                                    key="update_ai_model_selection")

    if st.button("Save", type="primary", width="stretch"):
        if selected_model is None:
            st.error("Please select an AI Model.")
            st.stop()
        
        if get_maven_dir():
            API_KEYS_FILE.write_text(
                f"AI_API_KEY={key}\n"
                f"AI_API_URL={url}\n"
                f"AI_MODEL=openai:{selected_model}\n"
                f"AI_MODEL_MAX_TOKENS={models[selected_model]-1}\n"
            )
            st.success("Updated AI Model")
            st.session_state.api_variables = []
            st.session_state.select_model_screen = False
            st.session_state.update_ai_info_screen = False
            load_env_keys()
            st.rerun()


@st.dialog("Context files classification", width="medium", dismissible=False)
def confirm_context_files_dialog(context_files): # add :str or :list
    st.subheader("Confirm that these context files can be sent to the selected AI Model")
    st.write(f'**Selected AI Model**: :red[{os.getenv("AI_MODEL").removeprefix("openai:")}]')
    context_files = json.loads(context_files)
    context_files = [d["name"] for d in context_files]
    files_str = "\n - ".join(context_files)
    st.write(f"**Input context file(s)**: \n - {files_str}")
    st.space()
    st.write("Note: If unsure, first submit a ROSY review to ensure it can be sent to that model")
    st.space()
    col1, col2 = st.columns(2)
    if col1.button("Yes", width="stretch"):
        st.session_state.confirm_submit_context_files = True
        st.session_state._scroll_to_top = False
        st.rerun()
    if col2.button("No", width="stretch"):
        st.session_state._scroll_to_top = False
        st.rerun()


@st.dialog("Duplicate Project", width="medium", dismissible=False)
def confirm_duplicate_project(qid: int):
    store = get_db(get_master_db_name())
    projects_df = store.get_table(PROJECTS_TABLE, True, True)
    store.close()

    full_proj_name = projects_df.loc[projects_df["project_id"] == str(qid), "project_name"]
    if not full_proj_name.empty:
        full_proj_name = full_proj_name.iloc[0]
        curr_short_title = projects_df.loc[projects_df["project_id"] == str(qid), "tier1_db_path"].iloc[0].removesuffix("_tier1.db")
    else:
        full_proj_name = projects_df.loc[projects_df["project_id"] == int(qid), "project_name"].iloc[0]
        curr_short_title = projects_df.loc[projects_df["project_id"] == int(qid), "tier1_db_path"].iloc[0].removesuffix("_tier1.db")

    st.subheader(f"Enter new Title fields to duplicate `{full_proj_name}`")

    st.write("Full Project Title")
    new_full_title_input = st.text_input("Full Project Title", value="", label_visibility="collapsed", key="new_full_title")

    st.write("Short Descriptive Title")
    st.caption(f"Current Short Descriptive Title: `{curr_short_title}`")
    new_short_title_input = st.text_input("Short Descriptive Title", value="", label_visibility="collapsed", key="new_short_title")

    duplicate_col, cancel_col = st.columns(2)
    
    with duplicate_col:
        duplicate_btn = st.button("Duplicate", key="duplicate_proj_btn", type="primary", width="stretch")

    with cancel_col:
        cancel_duplicate_btn = st.button("Cancel", key="cancel_duplicate_proj_btn", width="stretch")

    if duplicate_btn:
        new_full_title = new_full_title_input.strip().upper()
        new_short_title = new_short_title_input.strip().lower().replace(" ", "_").replace("/", "_")
        if not new_full_title or not new_short_title:
            st.error("Both Full Project Title and Short Descriptive Title must be provided.")
            st.stop()

        curr_proj_list = projects_df["tier1_db_path"].str.removesuffix("_tier1.db").tolist()
        if new_short_title in curr_proj_list:
            st.error("Short Descriptive Title must be unique. A project with this title already exists locally.")
            st.stop()

        curr_tier1_path = get_tier1_db_path(qid)
        new_tier1_name = new_short_title + "_tier1.db"
        if os.path.exists(curr_tier1_path):
            shutil.copy2(curr_tier1_path, str(get_maven_dir() / new_tier1_name))

            new_tier1_store = get_db(str(get_maven_dir() / new_tier1_name))
            datasheet_df = new_tier1_store.get_table(DATASHEET_TABLE, True, True)
            datasheet_df["project_name"] = new_full_title
            new_tier1_store.update(datasheet_df)
            new_tier1_store.close()

        curr_tier2_path = get_tier2_db_path(qid)
        new_tier2_name = new_short_title + "_tier2.db"
        if os.path.exists(curr_tier2_path):
            shutil.copy2(curr_tier2_path, str(get_maven_dir() / new_tier2_name))

        master_store = get_db(get_master_db_name())
        df = master_store.query(f"SELECT project_id FROM {PROJECTS_TABLE} ORDER BY project_id DESC LIMIT 1;", True)
        curr_proj_id = 1 if df.empty else int(df.iloc[0, 0]) + 1

        master_dict = {"project_id": curr_proj_id, "project_name": new_full_title,
                        "tier1_db_path": new_tier1_name, "tier2_db_path": new_tier2_name, "has_moved": "no",
                        "findability_choice": get_findability_choice(qid)}
        master_store.read(master_dict, "Collection", table_name=PROJECTS_TABLE)
        master_store.close()

        if st.session_state.active_qid == qid:
            st.session_state.active_qid = None
            st.session_state.section_idx = 0
        st.rerun()

    if cancel_duplicate_btn:
        if st.session_state.active_qid == qid:
            st.session_state.active_qid = None
            st.session_state.section_idx = 0
        st.rerun()


@st.dialog("Run Findability Metadata Agent Again", width="medium", dismissible=False)
def confirm_update_user_datacard(qid):
    st.subheader("Do you want to re-run the findability metadata agent with the updated user datacard info?")

    yes_col, no_col = st.columns(2)
    with yes_col:
        yes_btn = st.button("Yes", key="yes_rerun_agent", type="primary", width="stretch")

    with no_col:
        no_btn = st.button("No", key="no_rerun_agent", width="stretch")

    if yes_btn or no_btn:
        if yes_btn:
            store = get_db(get_tier1_db_path(qid))
            old_table_name = f"{USER_INPUT_DATACARD_TABLE}_old"
            num_user_input_tbls = sum(USER_INPUT_DATACARD_TABLE in tbl for tbl in store.list(True))
            old_table_name += f"_{num_user_input_tbls-1}" if num_user_input_tbls > 1 else ""

            store.query(f"ALTER TABLE {USER_INPUT_DATACARD_TABLE} RENAME TO {old_table_name}")
            old_df = store.get_table(old_table_name, True, True)
            old_df.iloc[0, 1:] = None
            store.update(old_df)
            store.close()

        st.session_state.screen = "tier1"
        st.session_state._scroll_to_top = True
        st.rerun()



def generate_genesis_dc_table(datasheet_df, datacard_dict, reference_guide, flattened_fields, old_tier1_dict=None, incomplete_message=""):
    args = (CHAT_AGENT, datasheet_df, ALL_QUESTIONS, datacard_dict, reference_guide, flattened_fields)
    if old_tier1_dict is not None:
        args = (*args, old_tier1_dict)

    agent_action = "Populating" if old_tier1_dict is None else "Updating"
    with st.spinner(f"{agent_action} Findability Metadata. May take a few minutes..."):
        ai_model_error_msg = None
        try:
            tier1_dict = run_tier1_yaml(*args)
        except Exception as e:
            ai_model_error_msg = str(e)
    
    if ai_model_error_msg is not None:
        if "connection error" in ai_model_error_msg.lower():
            st.error("Cannot access AI Model. Ensure you are on the correct network.")
        else:
            st.error("Error connecting to AI Model:")
            st.exception(ai_model_error_msg)
        st.stop()
    if tier1_dict is None or tier1_dict == {}:
        st.error("The AI model returned an empty response. Try a different model or verify your API key and connection.")
        st.stop()
    if not isinstance(tier1_dict, dict):
        st.error("Unexpected response from AI model. Try a different model or verify your API key and connection.")
        st.stop()
    # check if agent returned incorrect output fields
    if flattened_fields.keys() != tier1_dict.keys():
        st.error(f"AI model returned incomplete output for datacard {incomplete_message}. Refresh page or select a different model and try again.")
        st.stop()

    return complete_preset_genesis_values(datacard_dict, flattened_fields, tier1_dict)


def generate_user_dc_table(datasheet_df, template_table_dict):
    """Complete a user-provided card without relying on Genesis field metadata."""
    template = ast.literal_eval(template_table_dict["template"])
    reference_text = template_table_dict["reference"]
    agent_info = template_table_dict["agent_info"]
    with st.spinner("Populating uploaded Findability Metadata template. May take a few minutes..."):
        ai_model_error_msg = None
        try:
            tier1_dict = run_input_datacard(CHAT_AGENT, datasheet_df, ALL_QUESTIONS, flatten_input_datacard(template), reference_text, agent_info)
        except Exception as e:
            ai_model_error_msg = str(e)

    if ai_model_error_msg is not None:
        if "connection error" in ai_model_error_msg.lower():
            st.error("Cannot access AI Model. Ensure you are on the correct network.")
        else:
            st.error("Error connecting to AI Model:")
            st.exception(ai_model_error_msg)
        st.stop()
    if tier1_dict is None or tier1_dict == {}:
        st.error("The AI model returned an empty response. Try a different model or verify your API key and connection.")
        st.stop()
    if not isinstance(tier1_dict, dict):
        st.error("Unexpected response from AI model. Try a different model or verify your API key and connection.")
        st.stop()
    flattened_template = flatten_input_datacard(template)

    # Empty answers keep meaningful defaults supplied in the user's template.
    return {
        field: tier1_dict[field] if field in tier1_dict and tier1_dict[field] not in (None, "") else (val if not isinstance(val, (dict, list)) else "")
        for field, val in flattened_template.items()
    }


def parse_uploaded_datacard_template(uploaded_file) -> Dict[str, Any]:
    filename = uploaded_file.name.lower()
    try:
        raw_text = uploaded_file.getvalue().decode("utf-8")
        template = json.loads(raw_text) if filename.endswith(".json") else yaml.safe_load(raw_text)
    except (UnicodeDecodeError, json.JSONDecodeError, yaml.YAMLError) as exc:
        raise ValueError(f"Could not read the template: {exc}") from exc
    flattened_template = flatten_input_datacard(template)  # validates the top-level shape
    if not flattened_template:
        raise ValueError("The datacard template must contain at least one field.")
    return template


def input_datacard_filename(filename: str, extension: str) -> str:
    """Use a local filename with the same extension as the uploaded template."""
    filename = filename.strip()
    if not filename or filename in (".", "..") or "/" in filename or "\\" in filename:
        raise ValueError("Enter an output filename without a folder path.")
    if extension not in (".yaml", ".yml", ".json"):
        raise ValueError("Upload a YAML or JSON template.")
    return str(Path(filename).with_suffix(extension))


def serialize_input_datacard(card: Dict[str, Any], extension: str) -> str:
    if extension == ".json":
        return json.dumps(card, indent=2, ensure_ascii=False) + "\n"
    return yaml.safe_dump(card, sort_keys=False)


def save_user_input_datacard(qid: int, card: Dict[str, Any], template_dict: Dict[str, Any]) -> None:
    store = get_db(get_tier1_db_path(qid))
    if USER_INPUT_DATACARD_TABLE in store.list(True):
        query = (f'UPDATE {USER_INPUT_DATACARD_TABLE} SET ' + ", ".join(f'"{k}" = ?' for k in card))
        store.query(query, params=list(card.values()))
    else:
        store.read(card, "Collection", table_name=USER_INPUT_DATACARD_TABLE)
    store.close()

    output_path = get_maven_dir() / (template_dict["output_filename"]+template_dict["extension"])
    output_path.write_text(serialize_input_datacard(rebuild_input_datacard(card), template_dict["extension"]), encoding="utf-8")


def render_user_input_datacard_form(qid: int, card: Dict[str, Any]) -> None:
    store = get_db(str(get_maven_dir() / f".{get_tier1_db_path(qid, True).removesuffix("_tier1.db")}.db"))
    template_dict = store.get_table(USER_TEMPLATE_TABLE, True).iloc[0].to_dict()
    store.close()

    is_json = template_dict["extension"] == ".json"
    format_name = "JSON" if is_json else "YAML"
    editor_key = f"user_input_datacard_editor_{qid}"
    if editor_key not in st.session_state:
        st.session_state[editor_key] = serialize_input_datacard(rebuild_input_datacard(card), template_dict["extension"])

    st.write(f"#### Review and edit the uploaded template. Save it as valid {format_name} before continuing.")
    st.caption(f"Output file: **{template_dict['output_filename'] + template_dict['extension']}**")
    with st.form(f"user_input_datacard_form_{qid}"):
        st.text_area("Findability metadata", height=700, key=editor_key)
        save_col, next_col = st.columns(2)
        with save_col:
            save_clicked = st.form_submit_button("Save Metadata", width="stretch")
        with next_col:
            next_clicked = st.form_submit_button("Continue to Usability/AI-Ready Metadata ➡", type="primary", width="stretch")

    if not (save_clicked or next_clicked):
        return

    try:
        updated = (json.loads(st.session_state[editor_key]) if is_json
                   else yaml.safe_load(st.session_state[editor_key]))
        flattened = flatten_input_datacard(updated)
    except (ValueError, yaml.YAMLError) as exc:
        st.error(f"The datacard must be valid {format_name}: {exc}")
        return
    if set(flattened) != set(card):
        st.error("The uploaded template's field names cannot be changed on this screen.")
        return

    save_user_input_datacard(qid, flattened, template_dict)
    if next_clicked:
        st.session_state.screen = "tier2"
        st.session_state.section_idx = 0
        st.session_state._scroll_to_top = True
        st.rerun()
    st.success("Findability Metadata Saved.")


def highlight_invalid_field(field_type, label, options, parent_num):
    if label not in st.session_state.invalid_fields:
        return

    if field_type == "dropdown" and parent_num is None and options is not None and len(options) <=10:
        field_type = "segmented"

    if field_type == "segmented":
        selector = f'div[data-testid="stButtonGroup"] [aria-label="{label}"]'
    else:
        input_test_ids = {
            "string": "stTextInput",
            "dropdown": "stSelectbox",
            "int": "stNumberInput",
        }

        test_id = input_test_ids[field_type]
        selector = f'div[data-testid="{test_id}"]:has(input[aria-label="{label}"]) input'

    st.markdown(
        f"""
        <style>
        {selector} {{
            border: 5px solid red !important;
            border-radius: 8px !important;
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def add_list_item(count_key):
    st.session_state[count_key] += 1


def delete_list_item(count_key):
    if st.session_state[count_key] > 1:
        st.session_state[count_key] -= 1


def render_leaf_input(qid, field_dict, widget_key, value, parent_num=None):
    field_type = field_dict["type"]

    # A leaf list renders one text input for each item.
    if field_type == "list":
        count_key = f"list_count_{widget_key}_{qid}"
        if count_key not in st.session_state:
            st.session_state[count_key] = max(1, len(value))

        result = []
        display_cols = st.columns(st.session_state[count_key])
        for index in range(st.session_state[count_key]):
            label = f"{widget_key}_{index}"
            highlight_invalid_field("string", label, field_dict["options"], parent_num)
            with display_cols[index]:
                initial_val = value[index] if index < len(value) else ""
                result.append(st.text_input(label=label, value="" if pd.isna(initial_val) else str(initial_val),
                                            key=f"field_{index}_{widget_key}", label_visibility="collapsed")
                )

        l_list, r_list = st.columns(2)
        with l_list:
            st.form_submit_button(
                "＋",
                key=f"add_list_item_{count_key}",
                on_click=add_list_item,
                args=(count_key,),
                width="stretch"
            )
        with r_list:
            st.form_submit_button(
                "－",
                key=f"delete_list_item_{count_key}",
                on_click=delete_list_item,
                args=(count_key,),
                width="stretch",
                disabled=st.session_state[count_key] == 1
            )
        return result

    if parent_num is not None:
        value = value[parent_num] if parent_num < len(value) else None
        label = f"{widget_key}_{parent_num}"
        state_key = f"field_{parent_num}_{widget_key}"
    else:
        label = widget_key
        state_key = f"field_{widget_key}"

    highlight_invalid_field(field_type, label, field_dict["options"], parent_num)

    if field_type == "string":
        return st.text_input(label=label, value="" if pd.isna(value) else str(value), key=state_key, label_visibility="collapsed")

    if field_type == "dropdown":
        options = list(field_dict["options"])
        if len(options) <= 10 and parent_num is None:
            return st.segmented_control(label=label, options=options, default=value if value in options else None, 
                                        key=state_key, label_visibility="collapsed")
        index = options.index(value) if value is not None and value in options else None
        return st.selectbox(label=label, options=options, index=index, key=state_key, label_visibility="collapsed")

    if field_type == "int":
        return st.number_input(label=label, value=None if pd.isna(value) or value == "" else int(value), key=state_key, 
                               label_visibility="collapsed")

    raise ValueError(f"Unsupported type: {field_type}")


@st.fragment
def render_genesis_datacard(qid, tier1_dict, datacard_dict, flattened_fields):
    st.markdown(
    """
    <input autofocus style= "position: absolute; top: 0; left: 0; width: 0px;
    height: 0px; opacity: 0; border: 0; padding: 0; margin: 0; pointer-events: none;"/>
    """, unsafe_allow_html=True)

    with st.form(f"tier1_metadata_form_{qid}"):
        updated_values = {}
        actual_field_reqs = {}

        actual_yaml_struct = rebuild_yaml_structure(tier1_dict)

        def render_yaml_portion(data, path=(), depth=0):

            for key, value in data.items():
                current_path = (*path, key)
                widget_key = ".".join(current_path)

                # don't show hidden fields -- if stops at parent, will skip all fields under it
                nested_value = datacard_dict
                for index, key in enumerate(current_path):
                    if index == 0:
                        nested_value = nested_value[key]
                    else:
                        nested_value = nested_value["value"][key]
                # add hidden fields to updated_values with default value. make them all optional for checker
                if not nested_value["visible"]:
                    if isinstance(value, dict):
                        render_yaml_portion(
                            value,
                            path=current_path,
                            depth=depth+1,
                        )
                    else:
                        updated_values[widget_key] = value
                        actual_field_reqs[widget_key] = False
                    continue

                # Create a blank column to indent the entire row.
                if depth == 0:
                    content = st.container()
                else:
                    _, content = st.columns([depth, 12])

                if isinstance(value, dict):
                    # if parent field is a list itself duplicate generation of children fields
                    if nested_value.get("type", "") == "list":
                        with content:                            
                            child_fields = {k:k.removeprefix(widget_key + ".") for k in flattened_fields if k.startswith(widget_key + ".")}
                            count_key = f"parent_list_{qid}_{widget_key}"

                            if count_key not in st.session_state:
                                parts = next(iter(child_fields.values())).split(".")
                                child_val = value
                                for p in parts:
                                    child_val = child_val[p]
                                st.session_state[count_key] = max(1, len(child_val) if nested_value["length"] > 1 else 1)

                            st.write(f"**{key.replace("_", " ")}**")
                            st.caption(nested_value["description"])

                            _, content2 = st.columns([depth if depth==1 else depth-1, 12])

                            with content2:
                                child_field_cols = st.columns(len(child_fields))
                                for i, (field_name, display_name) in enumerate(child_fields.items()):
                                    with child_field_cols[i]:
                                        st.write(
                                            f'{html.escape(display_name + (" *" if flattened_fields[field_name]["required"] else ""))} '
                                            f'<span title="{html.escape(flattened_fields[field_name]["description"], quote=True)}" '
                                            f'style="cursor: help;"> ⓘ</span>',
                                            unsafe_allow_html=True,
                                        )

                                for row_num in range(st.session_state[count_key]):
                                    row_cols = st.columns(len(child_fields))
                                    for i, (field_name, display_name) in enumerate(child_fields.items()):
                                        with row_cols[i]:
                                            field_dict = flattened_fields[field_name]
                                            actual_field_reqs.setdefault(field_name, field_dict["required"])

                                            parts = display_name.split(".")
                                            temp_val = value
                                            for p in parts:
                                                temp_val = temp_val[p]

                                            new_value = render_leaf_input(qid, field_dict, field_name, temp_val, 
                                                                          row_num if nested_value["length"] > 1 else None)
                                            if nested_value["length"] > 1:
                                                updated_values.setdefault(field_name, []).append(new_value)
                                            else:
                                                updated_values[field_name] = new_value

                                if nested_value["length"] > 1:
                                    l_list, r_list = st.columns(2)
                                    with l_list:
                                        st.form_submit_button(
                                            "＋",
                                            key=f"add_parent_row_{qid}_{widget_key}",
                                            on_click=add_list_item,
                                            args=(count_key,),
                                            width="stretch"
                                        )
                                    with r_list:
                                        st.form_submit_button(
                                            "－",
                                            key=f"delete_parent_row_{qid}_{widget_key}",
                                            on_click=delete_list_item,
                                            args=(count_key,),
                                            width="stretch",
                                            disabled=st.session_state[count_key] == 1
                                        )
                    else:
                        with content:
                            if depth == 0:
                                st.write(f"### {key.replace("_", " ")}")
                                st.caption(datacard_dict[key]["description"])
                            st.write(f"**{key.replace("_", " ")}**")
                        render_yaml_portion(
                            value,
                            path=current_path,
                            depth=depth + 1
                        )
                else:
                    with content:
                        if depth > 0: # actual child fields
                            field_dict = flattened_fields[widget_key]
                            is_required = field_dict["required"]
                            actual_field_reqs.setdefault(widget_key, is_required)

                            st.write(key.replace("_", " ") + (" *" if is_required else ""))
                            st.caption(field_dict["description"])

                            new_value = render_leaf_input(qid, field_dict, widget_key, value)
                            updated_values[widget_key] = new_value

        render_yaml_portion(actual_yaml_struct)

        st.markdown(
            """
            <style>
            .st-key-tier1-save-bar {
                position: fixed;
                bottom: 1rem;
                right: 1rem;
                width: min(700px, calc(100vw - 2rem));
                z-index: 999;
                background-color: white;
                padding: 0.75rem;
                border: 1px solid rgba(128, 128, 128, 0.3);
                border-radius: 0.5rem;
                box-shadow: 0 2px 10px rgba(0, 0, 0, 0.15);
            }
            </style>
            """,
            unsafe_allow_html=True,
        )

        with st.container(key="tier1-save-bar"):
            message_area = st.empty()
            if st.session_state.invalid_fields:
                st.error("Please complete all missing required fields above")

            save_col, next_col = st.columns(2)
            with save_col:
                submitted = st.form_submit_button("Save Metadata", key=f"save_tier1_{qid}", width="stretch")
            with next_col:
                next_clicked = st.form_submit_button("Continue to Usability/AI-Ready Metadata ➡", key=f"next_tier2_{qid}", 
                                                        width="stretch", type="primary")

    if submitted or next_clicked:
        invalid_fields = []
        for col, val in updated_values.items():
            field_required_bool = actual_field_reqs[col]
            if isinstance(val, list) and field_required_bool:
                if all(v is None or (isinstance(v, str) and not v.strip()) for v in val):
                    invalid_fields.append(f"{col}_0")
            elif field_required_bool:
                if val is None or (isinstance(val, str) and not str(val).strip()):
                    invalid_fields.append(col)

        st.session_state.invalid_fields = invalid_fields

        if invalid_fields:
            st.rerun(scope="fragment")
        else:
            st.session_state.invalid_fields = []
            for field_name, field_val_dict in flattened_fields.items():
                if field_val_dict["mapping"] is not None:
                    mapped_field_name = field_val_dict["mapping"]
                    updated_values[field_name] = updated_values[mapped_field_name]
            
            updated_values = complete_optional_genesis_fields(updated_values)

            tier1_db = get_tier1_db_path(qid)
            store = get_db(tier1_db)
            query = (f'UPDATE {TIER1_YAML_TABLE} SET ' + ", ".join(f'"{k}" = ?' for k in updated_values))
            store.query(query, params=list(updated_values.values()))
            store.close()

            store = get_db(get_master_db_name())
            long_proj_name = store.query(f"SELECT project_name FROM {PROJECTS_TABLE} WHERE project_id = {qid}",
                                    True).iloc[0,0].strip()
            store.close()

            datacard_name = to_snake_case(long_proj_name) + DATACARD_SUFFIX
            save_genesis_datacard(qid, str(get_maven_dir() / datacard_name))

            if next_clicked:
                st.session_state.screen = "tier2"
                st.session_state.section_idx = 0
                st.session_state._scroll_to_top = True
                st.session_state.render_hpc_move_btn = False
                st.session_state.local_to_staging_moved = False
                st.session_state.staging_to_campaign_moved = False
                st.rerun()
            else:
                message_area.success("Findability Metadata Saved.")
                time.sleep(5)
                message_area.empty()


@st.fragment(run_every=0.5)
def start_tier1_generation(qid):
    ready_key = f"tier1_generation_ready_{qid}"
    start_key = f"tier1_loading_started_{qid}"

    if start_key not in st.session_state:
        st.session_state[start_key] = time.monotonic()

    # Give the loading screen time to render before starting the slow work.
    if time.monotonic() - st.session_state[start_key] >= 0.5:
        st.session_state[ready_key] = True
        del st.session_state[start_key]
        st.rerun()  # Full app rerun


# -----------------------------
# App start
# -----------------------------
image_path = Path(__file__).parent / "images" / "logo.png"
st.set_page_config(page_title="MAVEN",
                   page_icon=image_path, layout="wide")

st.markdown("""
<style>
[data-testid="stFileUploaderDropzone"] { min-height: 140px; align-items: center; }
# [data-testid="stFileUploaderDropzone"] button { margin-left: 12px; }

.st-key-section_btns:has(button) button { width: 100%; }
.st-key-section_btns:has(button) button > div { justify-content: flex-start !important; }
.st-key-section_btns:has(button) button p { text-align: left !important; margin: 0; width: 100%; }
</style>
""", unsafe_allow_html=True)

if st.session_state.get("_scroll_to_top"):
    st.session_state._scroll_to_top = False
    st.markdown(
        """
        <input autofocus style= "position: absolute; top: 0; left: 0; width: 0px;
        height: 0px; opacity: 0; border: 0; padding: 0; margin: 0; pointer-events: none;"/>
        """, unsafe_allow_html=True)



if "active_qid" not in st.session_state:
    st.session_state.active_qid = None
if "section_idx" not in st.session_state:
    st.session_state.section_idx = 0
if "draft_answers" not in st.session_state:
    st.session_state.draft_answers = {}
if "jumped_once" not in st.session_state:
    st.session_state.jumped_once = {}
if "draft_mode" not in st.session_state:
    st.session_state.draft_mode = False
if "screen" not in st.session_state:
    st.session_state.screen = "datasheet"
if "confirm_delete_qid" not in st.session_state:
    st.session_state.confirm_delete_qid = None
if "render_hpc_move_btn" not in st.session_state:
    st.session_state.render_hpc_move_btn = False
if "tier2_loc_dict" not in st.session_state:
    st.session_state.tier2_loc_dict = None
if "change_short_proj_title" not in st.session_state:
    st.session_state.change_short_proj_title = False
if "unchanged_data" not in st.session_state:
    st.session_state.unchanged_data = False
if "ran_change_dialog" not in st.session_state:
    st.session_state.ran_change_dialog = False
if "local_to_staging_moved" not in st.session_state:
    st.session_state.local_to_staging_moved = False
if "staging_to_campaign_moved" not in st.session_state:
    st.session_state.staging_to_campaign_moved = False
if "select_model_screen" not in st.session_state:
    st.session_state.select_model_screen = False
if "api_variables" not in st.session_state:
    st.session_state.api_variables = []
if "update_ai_info_screen" not in st.session_state:
    st.session_state.update_ai_info_screen = False
if "confirm_submit_context_files" not in st.session_state:
    st.session_state.confirm_submit_context_files = False
if "invalid_fields" not in st.session_state:
    st.session_state.invalid_fields = []
if "t2_uploader_version" not in st.session_state:
    st.session_state.t2_uploader_version = 0
if "bashrc_path" not in st.session_state:
    st.session_state.bashrc_path = None


if get_maven_dir() is None:
    st.title("Welcome to the MAVEN App")
    st.write("Enter a space to create a directory store metadata databases and AI API variables.")

    st.write("MAVEN Directory")
    st.caption("Location where a directory will be created that stores all metadata files")
    dir_input = st.text_input("MAVEN Directory", placeholder="/path/to/maven/projects", label_visibility="collapsed")
    api_keys_exist = load_env_keys()
    if not api_keys_exist:
        st.write("AI API Key")
        st.caption("Secret token to access an LLM provider's API")
        api_key_input = st.text_input("AI API Key", placeholder="API token", label_visibility="collapsed",
                                      key="maven_api_key_new_app", type="password")
        st.write("AI Base URL")
        st.caption("Endpoint URL to access an LLM provider's API")
        api_url_input = st.text_input("AI Base URL", placeholder="https://api-key.com/", label_visibility="collapsed",
                                      key="maven_api_url_new_app")

    if st.button("Save", type="primary", width="stretch"):
        if not api_keys_exist:
            if not api_key_input.strip() or not api_url_input.strip():
                st.error("Please enter an API key and its base URL")
                st.stop()

        if save_maven_dir(dir_input):
            if not api_keys_exist:
                st.session_state.api_variables = [api_key_input.strip(), api_url_input.strip()]
                st.session_state.select_model_screen = True
                st.success("Directory and API variables saved.")
            else:
                st.success("Directory saved.")
            st.rerun()

    st.stop()

loaded_keys = load_env_keys()
if not loaded_keys:
    aim_left, aim_mid, aim_right = st.columns([0.5, 3.6, 0.5], width='stretch')
    with aim_mid:
        st.title("Welcome to the MAVEN App")
        if not st.session_state.select_model_screen:
            st.subheader("Enter AI API Key and Base URL")
            
            if not st.session_state.api_variables:
                st.write("AI API Key")
                st.caption("Secret token to access an LLM provider's API")
                if os.environ.get("AI_API_KEY"):
                    api_key_input = st.text_input("AI API Key", value=os.environ.get("AI_API_KEY"), type="password",
                                                  key="maven_api_key_existing_app", label_visibility="collapsed")
                else:
                    api_key_input = st.text_input("AI API Key", placeholder="API token", type="password",
                                                  key="maven_api_key_existing_app", label_visibility="collapsed")
                st.write("AI Base URL")
                st.caption("Endpoint (URL) to access an LLM provider's API")
                if os.environ.get("AI_API_URL"):
                    api_url_input = st.text_input("AI Base URL", value=os.environ.get("AI_API_URL"), 
                                                  key="maven_api_url_existing_app", label_visibility="collapsed")
                else:
                    api_url_input = st.text_input("AI Base URL", placeholder="https://api-key.com/", 
                                                  key="maven_api_url_existing_app", label_visibility="collapsed")
            else:
                key, url = st.session_state.api_variables
                st.write("AI API Key")
                st.caption("Secret token to access an LLM provider's API")
                api_key_input = st.text_input("AI API Key", value=key, key="maven_api_key_existing_app", 
                                              type="password", label_visibility="collapsed")
                st.write("AI Base URL")
                st.caption("Endpoint (URL) to access an LLM provider's API")
                api_url_input = st.text_input("AI Base URL", value=url, key="maven_api_url_existing_app", 
                                              label_visibility="collapsed")

            if st.button("Save", type="primary", width="stretch"):
                if not api_key_input.strip() or not api_url_input.strip():
                    st.error("Please enter an API key and its base URL")
                    st.stop()

                if get_maven_dir():
                    st.session_state.api_variables = [api_key_input.strip(), api_url_input.strip()]
                    st.session_state.select_model_screen = True
                    st.success("API variables saved.")
                    st.rerun()
        else:
            back_col, other = st.columns([1, 4], width="stretch")
            with back_col:
                if st.button("⬅ Edit API Variables", width="stretch"):
                    st.session_state.select_model_screen = False
                    st.rerun()

            try:
                key, url = st.session_state.api_variables
                client = OpenAI(api_key=key, base_url=url, http_client=httpx.Client(verify=False))
                models = {model.id:int(model.model_dump().get('max_output_tokens') or 50000) for model in client.models.list().data}
            except Exception as e:
                st.error("Error finding models with the input AI API Key and Base URL")
                st.code(e)
                st.stop()
            
            st.space()
            st.subheader("Pick the AI model to use with your API key")

            st.write(f"##### Please review security guidelines and Rules of Use at your input base URL: {url}")

            selected_model = st.selectbox("val", list(models.keys()), label_visibility="collapsed",
                              index=list(models).index(os.environ.get("AI_MODEL")[7:]) if os.environ.get("AI_MODEL") and os.environ.get("AI_MODEL")[7:] in models.keys() else None,
                                        key="new_ai_model_selection")
            if st.button("Save"):
                if selected_model is None:
                    st.error("Please select an AI Model.")
                    st.stop()
                
                if get_maven_dir():
                    API_KEYS_FILE.write_text(
                        f"AI_API_KEY={key}\n"
                        f"AI_API_URL={url}\n"
                        f"AI_MODEL=openai:{selected_model}\n"
                        f"AI_MODEL_MAX_TOKENS={models[selected_model]-1}\n"
                    )
                    st.success("Saved model")
                    st.session_state.api_variables = []
                    st.session_state.select_model_screen = False
                    st.rerun()
        st.stop()

if st.session_state.select_model_screen:
    update_ai_model_dialog()

if st.session_state.update_ai_info_screen:
    update_api_info_dialog()


create_master_db()
CHAT_AGENT = configure_chat_agent()


if st.session_state.active_qid is not None or st.session_state.draft_mode:
    # -----------------------------
    # Sidebar
    # -----------------------------
    if st.sidebar.button("🏠 Home"):
            # Save current progress
            if st.session_state.active_qid is not None:
                qid = int(st.session_state.active_qid)
                token = _qid_token(qid)
                sec = int(st.session_state.section_idx)
                if sec in SECTION_BY_IDX:
                    updates = apply_section_updates(sec, token)
                    update_datasheet(qid, updates)
    
            st.session_state.active_qid = None
            st.session_state.section_idx = 0
            st.session_state.draft_answers = {}
            st.session_state.draft_mode = False
            st.session_state.screen = "datasheet"
            st.session_state.ran_change_dialog = False
            st.session_state.invalid_fields = []
            st.session_state.local_to_staging_moved = False
            st.session_state.staging_to_campaign_moved = False
            st.session_state.confirm_submit_context_files = False
            st.rerun()


    if st.sidebar.button("➕ New project"):
        # Save current progress
        if st.session_state.active_qid is not None:
            qid = int(st.session_state.active_qid)
            token = _qid_token(qid)
            sec = int(st.session_state.section_idx)
            if sec in SECTION_BY_IDX:
                updates = apply_section_updates(sec, token)
                update_datasheet(qid, updates)
            clear_context_file_state(token)
        clear_context_file_state("draft")

        st.session_state.active_qid = None
        st.session_state.section_idx = 0
        st.session_state.draft_answers = {}
        st.session_state.draft_mode = True
        st.session_state.screen = "datasheet"
        st.session_state.ran_change_dialog = False
        st.session_state.invalid_fields = []
        st.session_state.local_to_staging_moved = False
        st.session_state.staging_to_campaign_moved = False
        st.session_state.confirm_submit_context_files = False
        st.rerun()

    st.sidebar.divider()
    st.sidebar.write("### Project Setup")

    if st.session_state.active_qid is None:
        label = f"{SECTION_BY_IDX[0]['title']}"
        st.sidebar.button(label, disabled=False,
                        key="nav_draft_0", width="stretch")

        st.sidebar.space()
        st.sidebar.write("### Datasheet Sections")

        for idx in SECTION_BY_IDX:
            if idx == 0:
                continue
            label = f"{idx}: {SECTION_BY_IDX[idx]['title']}"
            st.sidebar.button(label, disabled=True,
                            key=f"nav_draft_{idx}", width="stretch")

    else:
        qid = int(st.session_state.active_qid)
        token = _qid_token(qid)
        row_latest = get_datasheet(qid)
        max_unlocked = accessed_section_idx(row_latest, "max")

        # Section 0 separated
        is_complete, _ = section_complete(0, row_latest)
        label_prefix = "✅ " if is_complete else "⬜ "
        label = f"{label_prefix} {SECTION_BY_IDX[0]['title']}"

        if st.sidebar.button(label, key=f"nav_{qid}_0", width="stretch"):
            st.session_state.screen = "datasheet"
            if st.session_state.section_idx in SECTION_BY_IDX:
                updates = apply_section_updates(
                    st.session_state.section_idx, token)
                update_datasheet(qid, updates)
            st.session_state.section_idx = 0
            st.session_state._scroll_to_top = True
            st.session_state.invalid_fields = []
            st.session_state.ran_change_dialog = False
            st.session_state.local_to_staging_moved = False
            st.session_state.staging_to_campaign_moved = False
            st.session_state.confirm_submit_context_files = False
            st.rerun()

        st.sidebar.space()
        st.sidebar.write("### Datasheet Sections")

        with st.sidebar:
            with st.container(key="section_btns"):
                for idx in SECTION_BY_IDX:
                    if idx == 0:
                        continue

                    is_complete, _ = section_complete(idx, row_latest)
                    label_prefix = "✅ " if is_complete else "⬜ "
                    label = f"{label_prefix}{idx}: {SECTION_BY_IDX[idx]['title']}"
                    disabled = idx > max_unlocked
                    if st.button(label, key=f"nav_{qid}_{idx}", disabled=disabled, width="stretch"):
                        st.session_state.screen = "datasheet"
                        if st.session_state.section_idx in SECTION_BY_IDX:
                            updates = apply_section_updates(
                                st.session_state.section_idx, token)
                            update_datasheet(qid, updates)
                        st.session_state.section_idx = idx
                        st.session_state._scroll_to_top = True
                        st.session_state.invalid_fields = []
                        st.session_state.ran_change_dialog = False
                        st.session_state.local_to_staging_moved = False
                        st.session_state.staging_to_campaign_moved = False
                        st.session_state.confirm_submit_context_files = False
                        st.rerun()

    st.sidebar.space()
    st.sidebar.write("### Metadata Levels")

    is_metadata_btn_disabled = False

    if st.session_state.active_qid is None:
        is_metadata_btn_disabled = True
    else:
        all_data = get_datasheet(qid)
        if any(not section_complete(idx, all_data)[0] for idx in SECTION_BY_IDX):
            is_metadata_btn_disabled = True

    project_findability_choice = False

    if st.session_state.active_qid is not None:
        store1 = get_db(get_master_db_name())
        proj_df = store1.get_table(PROJECTS_TABLE, True)
        choice = proj_df.loc[proj_df["project_id"].astype(str).eq(str(qid)),"findability_choice"].iloc[0]
        if not pd.isna(choice):
            project_findability_choice = True
        

    other_metadata_disabled = False
    if st.session_state.active_qid is None or is_metadata_btn_disabled or not findability_card_exists(st.session_state.active_qid):
        other_metadata_disabled = True
    else:
        if get_findability_choice(qid) == FINDABILITY_TEMPLATE_TYPES[0]:
            tier1_dict_test = get_findability_card(qid)
            _, _, flattened_fields = genesis_template_items()
            for field, val in tier1_dict_test.items():
                # Only Genesis declares required and visible fields in code.
                if flattened_fields[field]["required"] and flattened_fields[field]["visible"]:
                    if val is None or val == "" or (isinstance(val, list) and not any(x is not None and x != "" for x in val)):
                        other_metadata_disabled = True
                        break

    if st.sidebar.button("Findability Template Choice", disabled=is_metadata_btn_disabled, width="stretch",
                         help="First fill out datasheet sections" if is_metadata_btn_disabled else ""):
        st.session_state.screen = "findability_template_choice"
        st.session_state.section_idx = 0
        st.session_state._scroll_to_top = True
        st.session_state.invalid_fields = []
        st.rerun()

    t1_button_help = ""
    if is_metadata_btn_disabled:
        t1_button_help = "First fill out datasheet sections"
    elif not project_findability_choice:
        t1_button_help = "First select a findability template"

    t1_btn_prefix = "" if is_metadata_btn_disabled or other_metadata_disabled else "✅ "
    if st.sidebar.button(f"{t1_btn_prefix}Findability Metadata", disabled=not project_findability_choice, width="stretch",
                        help=t1_button_help):
        st.session_state.screen = "tier1"
        st.session_state.section_idx = 0
        st.session_state._scroll_to_top = True
        st.session_state.invalid_fields = []
        st.session_state.ran_change_dialog = False
        st.session_state.local_to_staging_moved = False
        st.session_state.staging_to_campaign_moved = False
        st.session_state.confirm_submit_context_files = False
        st.rerun()

    if st.sidebar.button("Usability/AI-Ready Metadata", disabled=other_metadata_disabled, width="stretch",
                        help="First fill out datasheet and findability metadata" if other_metadata_disabled else ""):
        st.session_state.screen = "tier2"
        st.session_state.section_idx = 0
        st.session_state._scroll_to_top = True
        st.session_state.invalid_fields = []
        st.session_state.render_hpc_move_btn = False
        st.session_state.local_to_staging_moved = False
        st.session_state.staging_to_campaign_moved = False
        st.session_state.confirm_submit_context_files = False
        st.rerun()

    st.sidebar.space()

    data_movement_disabled = (other_metadata_disabled or st.session_state.active_qid is None
                              or not get_genesis_table(st.session_state.active_qid, check_exists=True))
    if st.sidebar.button("Data Movement", disabled=data_movement_disabled, width="stretch",
                        help="Complete the datasheet and Genesis Findability Metadata first" if data_movement_disabled else ""):
        st.session_state.screen = "hpc_move"
        st.session_state.section_idx = 0
        st.session_state._scroll_to_top = True
        st.session_state.invalid_fields = []
        st.session_state.render_hpc_move_btn = False
        st.session_state.local_to_staging_moved = False
        st.session_state.staging_to_campaign_moved = False
        st.session_state.confirm_submit_context_files = False
        st.rerun()


if st.session_state.screen == "datasheet":
    # -----------------------------
    # Home screen on every load
    # -----------------------------
    if st.session_state.active_qid is None and int(st.session_state.section_idx) != 0:
        st.session_state.section_idx = 0

    if st.session_state.active_qid is None and not st.session_state.draft_mode and not st.session_state.draft_answers:

        first_l, first_m, first_r = st.columns([0.75, 5, 0.75])
        with first_m:
            st.title("MAVEN Home")
            second_l, second_r = st.columns(2)
            with second_l:
                if st.button("Edit MAVEN Directory", key="edit_maven_dir_btn", width="stretch"):
                    st.session_state.select_model_screen = False
                    st.session_state.update_ai_info_screen = False
                    update_maven_dir_dialog()
            with second_r:
                if st.button("Edit AI API Info", key="edit_ai_api_info_btn", width="stretch"):
                    st.session_state.select_model_screen = False
                    st.session_state.update_ai_info_screen = False
                    update_api_info_dialog()

            st.space()
            st.caption("Click **New Project** to start a new project or choose an existing project to continue.")

            if st.button("➕ New Project", key="new_project_top", type="primary", width="stretch"):
                st.session_state.active_qid = None
                st.session_state.section_idx = 0
                st.session_state.draft_answers = {}
                st.session_state.draft_mode = True
                st.session_state.screen = "datasheet"
                st.session_state.local_to_staging_moved = False
                st.session_state.staging_to_campaign_moved = False
                st.session_state.select_model_screen = False
                st.session_state.update_ai_info_screen = False
                st.rerun()

            rows = list_projects()
            if not rows.empty:
                st.divider()

                for r in rows.itertuples(index=True):
                    qid = int(r.project_id)
                    pname = (r.project_name or "").strip()

                    col_project, col_duplicate, col_delete = st.columns([6, 0.75, 0.75])

                    with col_project:
                        if st.button(pname, key=f"pick_{qid}", width="stretch"):
                            st.session_state.draft_mode = False
                            try:
                                row = get_datasheet(qid)
                                target = accessed_section_idx(row, "first")
                                go_to_section(qid, target)
                                st.session_state.jumped_once[qid] = True
                            except Exception:
                                delete_project(qid)
                                st.session_state.active_qid = None
                                st.session_state.section_idx = 0

                            if os.path.exists(get_tier2_db_path(qid)): # if t2 db exists, go to that screen
                                store = get_db(get_tier2_db_path(qid))
                                if TIER_2_TABLE in store.list(True) and not store.get_table(TIER_2_TABLE, True).empty:
                                    st.session_state.screen = "hpc_move"
                                else:
                                    st.session_state.screen = "tier2"
                            elif findability_card_exists(qid): # if a selected Findability card exists, go to that screen
                                st.session_state.screen = "tier1"
                            else: # else default to datasheet screens
                                st.session_state.screen = "datasheet"
                            st.session_state.local_to_staging_moved = False
                            st.session_state.staging_to_campaign_moved = False
                            st.session_state.select_model_screen = False
                            st.session_state.update_ai_info_screen = False
                            st.rerun()

                    with col_duplicate:
                        if st.button(":material/content_copy:", key=f"duplicate_{qid}", width="stretch"):
                            confirm_duplicate_project(qid)

                    with col_delete:
                        if st.button("🗑️", key=f"delete_{qid}", width="stretch"):
                            st.session_state.confirm_delete_qid = qid
                            st.session_state.select_model_screen = False
                            st.session_state.update_ai_info_screen = False
                            st.rerun()

                    if st.session_state.get("confirm_delete_qid") == qid:
                        st.warning(f"Delete **{pname}**? This cannot be undone.")

                        confirm_col, cancel_col = st.columns(2)

                        with confirm_col:
                            if st.button("Yes, delete", key=f"confirm_delete_{qid}", type="primary", width="stretch"):
                                delete_project(qid)

                                if st.session_state.active_qid == qid:
                                    st.session_state.active_qid = None
                                    st.session_state.section_idx = 0

                                st.session_state.confirm_delete_qid = None
                                st.rerun()

                        with cancel_col:
                            if st.button("Cancel", key=f"cancel_delete_{qid}", width="stretch"):
                                st.session_state.confirm_delete_qid = None
                                st.rerun()
        st.stop()

    # -----------------------------
    # Main screen
    # -----------------------------
    active_qid = st.session_state.active_qid
    section_idx = int(st.session_state.section_idx)

    if active_qid is None:  # only Section 0 is visible
        section_idx = 0
        st.session_state.section_idx = 0
        token = _qid_token(None)

        row = dict(st.session_state.draft_answers)

        pname = (row.get("project_name") or "").strip()
        st.title(f"Metadata Collection {' for ' + pname if pname else ''}")
    else:  # Existing datasheet
        active_qid = int(active_qid)
        token = _qid_token(active_qid)

        row = get_datasheet(active_qid)
        if not row:
            st.session_state.active_qid = None
            st.session_state.section_idx = 0
            st.rerun()

        # if section 0 incomplete, force section 0
        ok0, _ = section_complete(0, row)
        if not ok0 and section_idx not in {0, REVIEW_SECTION_IDX, FOLLOWUP_SECTION_IDX}:
            section_idx = 0
            st.session_state.section_idx = 0

        if not st.session_state.jumped_once.get(active_qid, False):
            target = accessed_section_idx(row, "first")
            st.session_state.section_idx = target
            st.session_state.jumped_once[active_qid] = True

        section_idx = int(st.session_state.section_idx)

        pname = (row.get("project_name") or "").strip()
        st.title(f"Datasheet for {pname}")

    # -----------------------------
    # Progress bar
    # -----------------------------
    completed = 0
    if st.session_state.active_qid is not None:
        latest_row = get_datasheet(int(st.session_state.active_qid))
        for idx in list(SECTION_BY_IDX)[1:]:
            ok, _ = section_complete(idx, latest_row)
            if ok:
                completed += 1

        st.progress(completed / (len(SECTION_BY_IDX) - 1))
        st.write(f"Progress: **{completed}/{(len(SECTION_BY_IDX) - 1)}** sections complete")
        st.divider()
    else:
        ok0, _ = section_complete(0, row)

    if section_idx == REVIEW_SECTION_IDX:
        render_autofill_review(row)
    elif section_idx == FOLLOWUP_SECTION_IDX:
        render_followup_form(row, int(active_qid))
    else:
        render_section(section_idx, row, token)
    st.divider()

    # -----------------------------
    # Navigation buttons
    # -----------------------------
    only_next = (
        section_idx == 0
        or st.session_state.active_qid is None
        or section_idx not in SECTION_BY_IDX
    )
    if only_next:
        col1, next_col, col3 = st.columns(3, width="stretch")
    else:
        back_col, save_col, next_col = st.columns(3, width="stretch")

    if not only_next:
        with back_col:
            if st.button("⬅ Back", width="stretch"):
                qid = int(st.session_state.active_qid)
                if section_idx in SECTION_BY_IDX:
                    updates = apply_section_updates(section_idx, token)
                    update_datasheet(qid, updates)
                    target = max(0, section_idx - 1)
                elif section_idx == FOLLOWUP_SECTION_IDX:
                    target = REVIEW_SECTION_IDX
                else:
                    target = 0
                st.session_state.section_idx = target
                st.session_state._scroll_to_top = True
                st.rerun()

    if not only_next:
        with save_col:
            if st.button("💾 Save", width="stretch"):
                qid = int(st.session_state.active_qid)
                updates = apply_section_updates(section_idx, token)
                update_datasheet(qid, updates)
                st.success("Saved changes")

    with next_col:
        is_last = (section_idx == max(SECTION_BY_IDX))
        if section_idx == REVIEW_SECTION_IDX:
            next_label = "Clarify ➡"
        elif section_idx == FOLLOWUP_SECTION_IDX:
            next_label = "Apply Clarifications ➡"
        elif st.session_state.active_qid is None:
            next_label = "Submit for Autofill ➡"
        else:
            next_label = "Continue to Findability Metadata ➡" if is_last else "Next ➡"

        if st.button(next_label, type="primary", width="stretch"):
            if st.session_state.active_qid is None:
                # commit section 0 only if complete
                updates0 = apply_section_updates(0, "draft")
                st.session_state.draft_answers.update(updates0)

                short_name = make_tier1_db_name(st.session_state.draft_answers.get("short_project_title", ""), True).removesuffix("_tier1.db")

                temp_store = get_db(get_master_db_name())
                df = temp_store.query(f"SELECT tier1_db_path FROM {PROJECTS_TABLE}", True)
                curr_proj_list = df["tier1_db_path"].str.removesuffix("_tier1.db").tolist()
                if short_name in curr_proj_list:
                    st.error("Short Descriptive Title must be unique. A project with this title already exists locally.")
                    st.stop()

                ok, missing = section_complete(
                    0, st.session_state.draft_answers)
                if not ok:
                    question_lookup = {q["id"]: q["label"]
                                       for q in SECTION_BY_IDX[0]["questions"]}
                    missing_labels = [
                        question_lookup.get(m, m) for m in missing]
                    st.error("Please fill all required fields before continuing:")
                    for ml in missing_labels:
                        st.write(f"- {ml}")
                    st.stop()

                if not st.session_state.confirm_submit_context_files:
                    context_files = st.session_state.draft_answers.get("context_files", "")
                    if context_files:
                        confirm_context_files_dialog(context_files)
                        st.stop()
                    else:
                        st.session_state.confirm_submit_context_files = True

                new_id = commit_section0_and_create_row(st.session_state.draft_answers)
                with st.spinner("Running URSA-assisted autofill. May take a few minutes..."):
                    ai_model_error_msg = None
                    try:
                        row_after_autofill = run_initial_autofill_for_project(CHAT_AGENT, new_id)
                    except Exception as e:
                        ai_model_error_msg = str(e)
                if ai_model_error_msg is not None:
                    if "connection error" in ai_model_error_msg.lower():
                        st.error("Cannot access AI Model. Ensure you are on the correct network.")
                    else:
                        st.error("Error connecting to AI Model:")
                        st.exception(ai_model_error_msg)
                    st.stop()

                st.session_state.active_qid = new_id
                meta = load_agent_meta(row_after_autofill)
                st.session_state.section_idx = (
                    REVIEW_SECTION_IDX
                    if meta.get("fields")
                    else route_after_autofill(row_after_autofill)
                )
                st.session_state.draft_answers = {}
                st.session_state.draft_mode = False
                st.session_state.jumped_once[new_id] = True
                st.session_state._scroll_to_top = True
                st.rerun()
            elif section_idx == REVIEW_SECTION_IDX:
                meta = load_agent_meta(row)
                followups = meta.get("followup_questions", [])
                st.session_state.section_idx = (FOLLOWUP_SECTION_IDX if followups else route_after_autofill(row))
                st.session_state._scroll_to_top = True
                st.rerun()
            elif section_idx == FOLLOWUP_SECTION_IDX:
                qid = int(st.session_state.active_qid)
                questions = load_agent_meta(row).get("followup_questions", [])
                clarifications = collect_followup_answers(qid, questions)
                with st.spinner("Applying clarifications. May take a few minutes..."):
                    ai_model_error_msg = None
                    try:
                        row_after_followup = run_followup_autofill_for_project(CHAT_AGENT, qid, clarifications)
                    except Exception as e:
                        ai_model_error_msg = str(e)
                if ai_model_error_msg is not None:
                    if "connection error" in ai_model_error_msg.lower():
                        st.error("Cannot access AI Model. Ensure you are on the correct network.")
                    else:
                        st.error("Error connecting to AI Model:")
                        st.exception(ai_model_error_msg)
                    st.stop()
                st.session_state.section_idx = route_after_autofill(row_after_followup)
                st.session_state._scroll_to_top = True
                st.rerun()
            else:
                qid = int(st.session_state.active_qid)
                updates = apply_section_updates(section_idx, token)
                update_datasheet(qid, updates)

                datasheet_df = get_datasheet(qid, True)
                row2 = datasheet_df.iloc[0].to_dict()
                ok, missing = section_complete(section_idx, row2)
                if not ok:
                    st.error("Please fill all required fields before continuing:")
                    if section_idx > 0:
                        for ml in missing:
                            st.write(f"- {ml[1:]}")
                    else:
                        question_lookup = {q["id"]: q["label"]
                                           for q in SECTION_BY_IDX[0]["questions"]}
                        missing_labels = [question_lookup.get(m, m) for m in missing]
                        for ml in missing_labels:
                            st.write(f"- {ml}")
                    st.stop()

                if section_idx == 0:
                    st.session_state.section_idx = 1
                    st.session_state._scroll_to_top = True
                    st.session_state.screen = "datasheet"
                    st.rerun()

                if not is_last:
                    st.session_state.section_idx = section_idx + 1
                    st.session_state._scroll_to_top = True
                    st.session_state.screen = "datasheet"
                    st.rerun()

                # Choose a template before any Findability-Metadata agent call.
                else:
                    full_name = to_snake_case(datasheet_df["project_name"].iloc[0].strip()) + DATASHEET_SUFFIX
                    save_datasheet_pdf(datasheet_df, str(get_maven_dir() / full_name))
                    st.session_state.screen = "findability_template_choice"
                    st.session_state.section_idx = 0
                    st.session_state._scroll_to_top = True
                    st.session_state.local_to_staging_moved = False
                    st.session_state.staging_to_campaign_moved = False
                    st.rerun()


# -----------------------------
# FINDABILITY TEMPLATE CHOICE
# -----------------------------
elif st.session_state.screen == "findability_template_choice":
    if st.session_state.active_qid is None:
        st.error("No project selected for choosing a Findability template. Choose a project on the Home Screen.")
        st.stop()

    st.title("Findability Template Choice")
    st.write("Choose the template MAVEN should use to generate Findability Metadata.")
    saved = get_findability_choice(qid)
    kind = st.radio(
        "Template type",
        options=FINDABILITY_TEMPLATE_TYPES,
        index=FINDABILITY_TEMPLATE_TYPES.index(saved) if saved in FINDABILITY_TEMPLATE_TYPES else 0,
        key=f"findability_choice_{qid}",
        format_func=lambda value: "Genesis datacard" if value == FINDABILITY_TEMPLATE_TYPES[0] else "Upload my own datacard",
    )

    if kind == FINDABILITY_TEMPLATE_TYPES[0]:
        st.info("MAVEN will generate the standard Genesis v2.0 datacard.")
        if st.button("Use Genesis Datacard ➡", type="primary", width="stretch"):
            update_findability_choice(qid, kind)
            st.session_state.screen = "tier1"
            st.session_state._scroll_to_top = True
            st.rerun()
        st.stop()

    
    hidden_user_db = str(get_maven_dir() / f".{get_tier1_db_path(qid, True).removesuffix("_tier1.db")}.db")
    if os.path.exists(hidden_user_db):
        st.info("Your uploaded template and reference guide are saved. Continue with them or upload replacements below.")

        store = get_db(hidden_user_db)
        temp_table = store.get_table(USER_TEMPLATE_TABLE, True).iloc[0].to_dict()
        store.close()

        prev_temp_file = temp_table["template_name"]
        prev_template = ast.literal_eval(temp_table["template"])
        prev_ref_files = temp_table["reference_filenames"]
        prev_ref = temp_table["reference"]
        prev_filename = temp_table["output_filename"]
        prev_extension = temp_table["extension"]
        prev_agent_info = temp_table["agent_info"]
    else:
        prev_temp_file = None
        prev_template = None
        prev_ref_files = None
        prev_ref = None
        prev_filename = None
        prev_extension = "..."
        prev_agent_info = None

    st.write("Upload a YAML or JSON datacard template")
    if prev_temp_file is not None:
        st.info(f"Previously uploaded template: {prev_temp_file}")
    template_file = st.file_uploader("Enter", type=["yaml", "yml", "json"], key=f"findability_template_upload_{qid}",
                                     label_visibility="collapsed")

    st.write("Upload the template's reference file(s)")
    if prev_ref_files is not None:
        st.info(f"Previously uploaded reference file(s): {",".join(prev_ref_files)}")
    reference_files = st.file_uploader("Enter", type=["pdf", "docx", "md", "txt", "pptx"], accept_multiple_files=True, 
                                        key=f"findability_reference_upload_{qid}", label_visibility="collapsed")

    file_col, ext_col = st.columns([8, 1])
    with file_col:
        st.write("Output datacard filename")
        output_filename = st.text_input("Enter", value=prev_filename if prev_filename is not None else "", 
                                        key=f"output_filename_{qid}", label_visibility="collapsed")
    with ext_col:
        st.write("Extension")
        extension = Path(template_file.name).suffix.lower() if template_file else prev_extension
        st.write(f"##### {extension}")

    st.write("Instructions for the agent")

    default_agent_info = dedent("""
    Use only information supported by the datasheet, reference guide, and
    additional instructions.  Fill fields when evidence is available; do not
    invent facts.  Preserve a non-empty template value when the context does not
    justify replacing it.

    Return a valid JSON object with exactly the same dotted keys as the flattened
    template.  Values must be JSON-compatible and retain the natural type of the
    template field (strings, numbers, booleans, lists, or null).  Do not include
    markdown, explanations, or keys that are not in the template.
    """).replace("\n", "", 1)

    st.caption("Briefly describe the dataset and how the agent should use this template.")
    agent_details = st.text_area("Enter", value=prev_agent_info if prev_agent_info is not None and prev_agent_info.strip() else default_agent_info,
                                 height=400, key=f"agent_details_{qid}", label_visibility="collapsed")

    if st.button("Use Uploaded Template ➡", type="primary", width="stretch"):
        if ((template_file is None and not prev_temp_file) or (reference_files is None and not not prev_ref_files)
                or not output_filename.strip() or not agent_details.strip()):
            st.error("Upload a template and reference file(s). Then enter an output file name and instructions for the agent")
            st.stop()
        if output_filename.strip() in (".", "..") or "/" in output_filename.strip() or "\\" in output_filename.strip():
            st.error("Enter an output filename without a folder path")
            st.stop()
        if extension not in (".yaml", ".yml", ".json"):
            st.error("Upload a YAML or JSON template.")
            st.stop()

        template_name = Path(template_file.name) if template_file else prev_temp_file
        template = parse_uploaded_datacard_template(template_file) if template_file else prev_template
        ref_list = [Path(f.name) for f in reference_files] if reference_files else prev_ref_files
        reference_text = parse_uploaded_context_files(reference_files) if reference_files else prev_ref

        if not reference_text:
            st.error("MAVEN could not extract text from the reference guide.")
            st.stop()

        user_template_dict = {"template_name": template_name, "template": f"{template}",
                 "reference_filenames": ref_list,
                 "reference": reference_text, "output_filename": output_filename.strip(),
                 "extension": extension, "agent_info": agent_details.strip()}

        updated_data = False
        if os.path.exists(hidden_user_db):
            if prev_temp_file != template_name or prev_template != template or prev_ref_files != ref_list or prev_ref != reference_text or \
            prev_filename != output_filename.strip() or prev_extension != extension or prev_agent_info != agent_details.strip():
                store = get_db(hidden_user_db)
                query = (f'UPDATE {USER_TEMPLATE_TABLE} SET ' + ", ".join(f'"{k}" = ?' for k in user_template_dict))
                store.query(query, params=list(user_template_dict.values()))
                updated_data = True
        else:
            store = get_db(hidden_user_db)
            store.read(user_template_dict, "Collection", USER_TEMPLATE_TABLE)
        store.close()

        update_findability_choice(qid, kind)
        st.session_state.pop(f"user_input_datacard_editor_{qid}", None)
        if updated_data:
            confirm_update_user_datacard(qid)
        else:
            st.session_state.screen = "tier1"
            st.session_state._scroll_to_top = True
            st.rerun()


# -----------------------------
# TIER 1 Screen
# -----------------------------
elif st.session_state.screen == "tier1":
    if st.session_state.active_qid is None:
        st.error("No project selected for displaying Findability Metadata. Choose a project on the home screen.")
        st.stop()

    qid = int(st.session_state.active_qid)
    if get_findability_choice(qid) is None and not findability_card_exists(qid):
        st.session_state.screen = "findability_template_choice"
        st.rerun()

    template_choice = get_findability_choice(qid)
    tier1_dict = get_findability_card(qid)
    datasheet_df = get_datasheet(qid, df_return=True)

    st.title(f"Findability Metadata - {template_choice.capitalize()}")

    needs_tier1 = not findability_card_exists(qid)

    store1 = get_db(get_tier1_db_path(qid))
    needs_genesis_migration = False
    # if old datacard tbl is not empty, then project was using v1.2 card. must migrate to v2.0 (current) card
    if template_choice == FINDABILITY_TEMPLATE_TYPES[0] and OLD_TIER1_YAML_TABLE in store1.list(True):
        tier1_dict = store1.get_table(OLD_TIER1_YAML_TABLE, True).iloc[0].to_dict()
        needs_genesis_migration = True
    store1.close()

    if needs_tier1 and datasheet_df.empty:
        delete_project(qid)
        st.session_state.active_qid = None
        st.session_state.section_idx = 0
        st.session_state.screen = "datasheet"
        st.session_state.local_to_staging_moved = False
        st.session_state.staging_to_campaign_moved = False
        st.rerun()

    if needs_tier1 or needs_genesis_migration:
        ready_key = f"tier1_generation_ready_{qid}"

        if not st.session_state.get(ready_key, False):
            start_tier1_generation(qid)
            st.stop()
        del st.session_state[ready_key]

        if template_choice == FINDABILITY_TEMPLATE_TYPES[1]:
            store = get_db(str(get_maven_dir() / f".{get_tier1_db_path(qid, True).removesuffix("_tier1.db")}.db"))
            user_temp_dict = store.get_table(USER_TEMPLATE_TABLE, True).iloc[0].to_dict()
            store.close()
            tier1_dict_new = generate_user_dc_table(datasheet_df, user_temp_dict)
            save_user_input_datacard(qid, tier1_dict_new, user_temp_dict)
        else:
            datacard_dict, reference_guide, flattened_fields = genesis_template_items()
            tier1_dict_new = generate_genesis_dc_table(
                datasheet_df, datacard_dict, reference_guide, flattened_fields,
                old_tier1_dict=tier1_dict if needs_genesis_migration else None,
                incomplete_message=" update" if needs_genesis_migration else " generation",
            )
            store = get_db(get_tier1_db_path(qid))
            if needs_genesis_migration:
                curr_tables = store.list(True)
                for table_name in (OLD_TIER1_YAML_TABLE, OLD_TIER1_MARKDOWN_TABLE):
                    if table_name not in curr_tables:
                        continue
                    old_table_name = f"{table_name}_old"
                    store.query(f"ALTER TABLE {table_name} RENAME TO {old_table_name}")
                    old_df = store.get_table(old_table_name, True, True)
                    old_df.iloc[0, 1:] = None
                    store.update(old_df)
            store.read(tier1_dict_new, "Collection", table_name=TIER1_YAML_TABLE)
            store.close()
        st.rerun()

    if template_choice == FINDABILITY_TEMPLATE_TYPES[1]:
        render_user_input_datacard_form(qid, tier1_dict)
    else:
        datacard_dict, _, flattened_fields = genesis_template_items()
        st.write("#### Review model-generated answers for correctness. Required fields are marked with an asterisk (*).")
        st.write("#### If you make changes, click the *Save* button to apply them. Click *Continue* to move to the next screen.")
        render_genesis_datacard(qid, tier1_dict, datacard_dict, flattened_fields)


# -----------------------------
# TIER 2 Screen
# -----------------------------
elif st.session_state.screen == "tier2":
    if st.session_state.active_qid is None:
        st.error("No project selected for extracting Usability/AI-Ready Metadata. Please choose a project on the home screen.")
        st.stop()

    qid = int(st.session_state.active_qid)
    tier2_db_path = get_tier2_db_path(qid)
    create_tier2_db(tier2_db_path)

    st.title("Usability/AI-Ready Metadata")

    tier2_store = get_db(tier2_db_path)
    files_tbl = tier2_store.get_table(TIER_2_FILES_TABLE, True)
    tier2_store.close()

    if not files_tbl.empty:
        prev_uploaded_t2_files = files_tbl.iloc[:, 0].tolist()
        if prev_uploaded_t2_files:
            st.info("Previously uploaded file(s): " + ", ".join(prev_uploaded_t2_files))

    uploader_key = f"t2_files_uploader_{st.session_state.t2_uploader_version}"
    if is_remote:
        st.write("Enter absolute path to metadata file(s) -- 1 per line")
        st.caption("NOTE: DO NOT enclose file name in quotes if it has spaces. Example: /home/user/metadata file.csv")
        t2_uploaded_files = st.text_area("enter", key=uploader_key, height=100, label_visibility="collapsed")
        t2_uploaded_files = [{"path": p, "name": p.name, "size": p.stat().st_size} for line in t2_uploaded_files.splitlines() 
                        if (line1 := line.strip()) if (p := Path(line1)).is_file()]
    else:
        st.write("Drop or upload metadata file(s) here")
        t2_uploaded_files = st.file_uploader("Enter", type=["csv", "tsv", "xlsx"], label_visibility="collapsed",
                                            accept_multiple_files=True, key=uploader_key)

    st.space()
    save_col, next_col = st.columns(2)
    with save_col:
        submitted = st.button("Save Usability/AI-Ready Metadata", key=f"save_tier2_{qid}", width="stretch")
    with next_col:
        next_clicked = st.button("Save and Continue to HPC Move ➡", key=f"next_tier2_{qid}", 
                                             width="stretch", type="primary",
                                             disabled=not get_genesis_table(qid, check_exists=True),
                                             help="Generate a Genesis datacard before moving data.")

    if submitted or next_clicked:
        combined_t2_files = parse_uploaded_t2_files(t2_uploaded_files)
        if combined_t2_files:
            tier2_store = get_db(tier2_db_path)
            tier2_store.read({"filepaths":list(combined_t2_files.keys())}, "Collection", TIER_2_FILES_TABLE)
            for filename, t2_file_df in combined_t2_files.items():
                tier2_store.read(t2_file_df, "Collection", os.path.splitext(filename)[0])
            tier2_store.close()

        st.session_state.t2_uploader_version += 1

        if next_clicked:
            st.session_state.screen = "hpc_move"
            st.session_state.section_idx = 0
            st.session_state._scroll_to_top = True
            st.session_state.render_hpc_move_btn = False
            st.session_state.local_to_staging_moved = False
            st.session_state.render_hpc_move_btn = False
            st.session_state.staging_to_campaign_moved = False
            st.rerun()
        else:
            st.success("Usability/AI-Ready Metadata Updated")
            st.session_state._scroll_to_top = False
            st.rerun()


# -----------------------------
# HPC MOVE Screen
# -----------------------------
elif st.session_state.screen == "hpc_move":
    if st.session_state.active_qid is None:
        st.error("No project selected for extracting Usability/AI-Ready Metadata. Please choose a project on the home screen.")
        st.stop()

    qid = int(st.session_state.active_qid)
    if not get_genesis_table(qid, check_exists=True):
        st.info("Generate a Genesis datacard before moving data.")
        st.stop()
    tier2_db_path = get_tier2_db_path(qid)
    create_tier2_db(tier2_db_path)

    st.title("Move Data and Metadata to HPC")

    plink = shutil.which("plink.exe") or shutil.which("plink")
    pscp = shutil.which("pscp.exe") or shutil.which("pscp")

    show_tier2_extraction = (st.session_state.render_hpc_move_btn and st.session_state.tier2_loc_dict is not None)

    if not show_tier2_extraction:
        st.subheader("Enter data locations and HPC information to enable data movement")

        if os.name == "nt":
            tier2_store = get_db(tier2_db_path)
            locations_tbl = tier2_store.get_table(TIER_2_TABLE, True)
            tier2_store.close()

            options = ["SSH", "PuTTY"]
            using_ssh = locations_tbl["using_ssh"].iloc[0] if not locations_tbl.empty else ""
            default_index = options.index(str(using_ssh)) if str(using_ssh) in options else None
            st.write("Are you using SSH or PuTTY to connect to HPC?")
            st.caption("**PuTTY is recommended for Windows users.** If unsure, contact maven-help@lanl.gov.")
            new_using_ssh_value = st.radio("radio_label", options, index=default_index, key="windows_using_ssh_btn", 
                    label_visibility="collapsed", horizontal=True)
            if new_using_ssh_value is not None:
                tier2_store = get_db(tier2_db_path)
                if using_ssh == "":
                    tier2_store.read({"using_ssh":new_using_ssh_value}, "Collection", TIER_2_TABLE)
                else:
                    tier2_store.query(f"UPDATE {TIER_2_TABLE} SET using_ssh = ?", params=[new_using_ssh_value])
                tier2_store.close()
                if using_ssh != new_using_ssh_value:
                    st.rerun()
            else:
                st.warning("Please select a HPC connection type")
                st.stop()

            if new_using_ssh_value.lower() == "putty" and (not plink or not pscp):
                st.error("Could not find PuTTY tools. Quit MAVEN, install PuTTY from company software center, and then relaunch MAVEN.")
                st.stop()
        
        else:
            tier2_store = get_db(tier2_db_path)
            if tier2_store.get_table(TIER_2_TABLE, True).empty:
                tier2_store.read({"using_ssh":"SSH"}, "Collection", TIER_2_TABLE)
            else:
                tier2_store.query(f"UPDATE {TIER_2_TABLE} SET using_ssh = ?", params=["SSH"])
            tier2_store.close()
        

        tier2_store = get_db(tier2_db_path)
        locations_tbl = tier2_store.get_table(TIER_2_TABLE, True)
        tier2_store.close()

        updated_tier2_dict = {}
        if is_remote and "lanl.gov" in socket.getfqdn().lower():
            updated_tier2_dict["local_data_path"] = "N/A"
            updated_tier2_dict["username"] = "N/A"
            updated_tier2_dict["hpc_system"] = "N/A"
        else:
            st.write("Local Data Location")
            st.caption("Absolute path to data on current filesystem. Ex: /users/my_user/my_proj_data/")
            updated_tier2_dict["local_data_path"] = st.text_input("Enter", key=f"local_data_path_{qid}",
                                    value=locations_tbl["local_data_path"].iloc[0] if not locations_tbl.empty else "",
                                    label_visibility="collapsed")

            if locations_tbl["using_ssh"].iloc[0].lower() == "putty":
                updated_tier2_dict["username"] = "N/A"
                st.write("PuTTY Session Name")
                st.caption("Name of the PuTTY session to use to access HPC. Choose the session for a HPC transfer node.")
                st.caption("PuTTY Session's Host Name must include username. Ex: my_username@hpc_transfer_node")
                updated_tier2_dict["hpc_system"] = st.text_input("Enter", key=f"hpc_system_{qid}",
                                    value=locations_tbl["hpc_system"].iloc[0] if not locations_tbl.empty else "", label_visibility="collapsed")
            else:
                l1, r1 = st.columns(2)
                with l1:
                    st.write("Username")
                    st.caption("Username to access the HPC System. Ex: ssh **username**@hpc_system:/path/")
                    updated_tier2_dict["username"] = st.text_input("Enter", key=f"hpc_username_{qid}",
                                        value=locations_tbl["username"].iloc[0] if not locations_tbl.empty else "",
                                        label_visibility="collapsed")
                with r1:
                    st.write("HPC System")
                    st.caption("HPC system to access. **Specify the transfer node, not head node**. Ex: ssh username@**hpc_system**:/path/")
                    updated_tier2_dict["hpc_system"] = st.text_input("Enter", key=f"hpc_system_{qid}",
                                        value=locations_tbl["hpc_system"].iloc[0] if not locations_tbl.empty else "", label_visibility="collapsed")

        l2, r2 = st.columns(2)
        with l2:
            if is_remote and "lanl.gov" in socket.getfqdn().lower():
                st.write("Staging Directory")
                st.caption("Absolute path to directory where data is currently staged")
            else:
                st.write("HPC Staging Directory")
                st.caption("Absolute path to HPC directory where data and metadata will be temporarily staged")
            updated_tier2_dict["hpc_staging_space"] = st.text_input("Enter", key=f"hpc_staging_{qid}",
                                value=locations_tbl["hpc_staging_space"].iloc[0] if not locations_tbl.empty else "",
                                label_visibility="collapsed")
        with r2:
            if is_remote and "lanl.gov" in socket.getfqdn().lower():
                st.write("Campaign Directory")
                st.caption("Absolute path to Campaign directory where a project folder will be created for permanent storage")
            else:
                st.write("HPC Campaign Directory")
                st.caption("Absolute path to Campaign directory where a project folder will be created for permanent storage")
            updated_tier2_dict["hpc_campaign_space"] = st.text_input("Enter", key=f"hpc_campaign_{qid}",
                                value=locations_tbl["hpc_campaign_space"].iloc[0] if not locations_tbl.empty else "",
                                label_visibility="collapsed")

        l3, r3 = st.columns(2)
        with l3:
            st.write("User Group (Optional)")
            st.caption("User group to share campaign data folder with. Ex: my_user_group")
            updated_tier2_dict["user_group"] = st.text_input("Enter", key=f"user_group_{qid}",
                                value=locations_tbl["user_group"].iloc[0] if not locations_tbl.empty 
                                and not pd.isna(locations_tbl["user_group"].iloc[0]) else "",
                                label_visibility="collapsed")
        with r3:
            st.write("Data Access Permissions (Optional)")
            st.caption("Set access permissions for all files in the campaign data folder")

            PERMISSION_OPTIONS = {
                "750": "Owner full access; group read/execute; others no access",
                "700": "Owner full access; everyone else no access",
                "755": "Owner full access; everyone else read/execute",
                "770": "Owner and group full access; others no access",
                "775": "Owner/group full access; others read/execute",
                "644": "Owner read/write; everyone else read-only",
                "640": "Owner read/write; group read-only; others no access",
                "600": "Owner read/write; everyone else no access",
                "664": "Owner/group read/write; others read-only",
                "660": "Owner and group read/write; others no access",
                "444": "Everyone read-only",
                "400": "Owner read-only; everyone else no access",
                "666": "Everyone read/write — generally unsafe",
                "777": "Everyone full access — generally unsafe",
            }
            saved_permission = locations_tbl["access_permissions"].iloc[0] if not locations_tbl.empty else None
            updated_tier2_dict["access_permissions"] = st.selectbox(
                "Enter", key=f"access_permissions_{qid}",
                options=PERMISSION_OPTIONS,
                index=list(PERMISSION_OPTIONS).index(saved_permission) if saved_permission is not None else None,
                format_func=lambda mode: (f"{mode}: {PERMISSION_OPTIONS[mode]}"),
                label_visibility="collapsed"
            )

        l4, r4 = st.columns(2)
        with l4:
            st.write("DIANA Catalog Endpoint Directory")
            st.caption("Absolute path to HPC directory where this project will be registered in the DIANA catalog")
            updated_tier2_dict["diana_endpoint"] = st.text_input("Enter", key=f"diana_endpoint_{qid}",
                                value=locations_tbl["diana_endpoint"].iloc[0] if not locations_tbl.empty else "",
                                label_visibility="collapsed")
        with r4:
            st.write("Contact Email Address")
            st.caption("Contact email for questions about this project in the DIANA catalog.")
            updated_tier2_dict["contact_email"] = st.text_input("Enter", key=f"contact_email_{qid}",
                                value=locations_tbl["contact_email"].iloc[0] if not locations_tbl.empty else "",
                                label_visibility="collapsed")

        st.write(f"Optionally submit the generated datasheet in `{get_maven_dir()}` for a ROSY review and register it here.")
        l5, r5 = st.columns(2)
        temp_df = get_datasheet(qid)
        with l5:
            st.write("ROSY ID (Optional)")
            st.caption("Enter a valid ROSY ID")
            rosy_id_input = st.text_input("Enter", key=f"rosy_id_{qid}", 
                                value=temp_df["ROSY_ID"] if not pd.isna(temp_df["ROSY_ID"]) else "",
                                label_visibility="collapsed") 
        with r5:
            st.write("Z# (Optional)")
            st.caption("Enter the Z-Number of the person who submitted to ROSY")
            rosy_z_num_input = st.number_input("Enter", key=f"rosy_z_num_{qid}", min_value=100000, step=1, max_value=999999,
                                value=int(temp_df["ROSY_Z_NUMBER"]) if not pd.isna(temp_df["ROSY_Z_NUMBER"]) else None,
                                label_visibility="collapsed")


        if st.button("Validate Data and HPC Fields", key=f"save_tier2_{qid}", width="stretch", type="primary"):
            missing_fields = [col for col, value in updated_tier2_dict.items() 
                              if not str(value).strip() and col not in ["user_group", "access_permissions"]]
            if missing_fields:
                required_names_dict = {
                    "local_data_path": "Local Data Location",
                    "username": "Username",
                    "hpc_system": "HPC System",
                    "hpc_staging_space": "HPC Staging Directory",
                    "hpc_campaign_space": "HPC Campaign Directory",
                    "diana_endpoint": "DIANA Catalog Endpoint Directory",
                    "contact_email": "Contact Email Address"
                }
                st.error("Please fill all fields before continuing:\n- " +
                         "\n- ".join(required_names_dict.get(m, m) for m in missing_fields))
                st.stop()

            local_data_input = updated_tier2_dict["local_data_path"].strip()
            local_path = Path(local_data_input)

            hpc_staging_input = updated_tier2_dict["hpc_staging_space"].strip()
            if "scratch" not in hpc_staging_input.lower():
                st.error("HPC Staging Directory must be in the 'scratch' cluster.")
                st.stop()
            if os.name != "nt":
                hpc_staging_path = Path(hpc_staging_input)
            else:
                hpc_staging_path = PurePosixPath(hpc_staging_input)

            is_lanl_remote = is_remote and "lanl.gov" in socket.getfqdn().lower()
            data_input = hpc_staging_input if is_lanl_remote else local_data_input
            label = "HPC Staging Directory" if is_lanl_remote else "Local Data Location"
            if "maven_files" in data_input.lower():
                st.error(f"{label} is **NOT** the `maven_files` directory. Enter the folder where your data is stored.")
                st.stop()

            hpc_campaign_input = updated_tier2_dict["hpc_campaign_space"].strip()
            if "campaign" not in hpc_campaign_input.lower():
                st.error("HPC Campaign Directory must be in the 'campaign' cluster.")
                st.stop()
            if os.name != "nt":
                hpc_campaign_path = Path(hpc_campaign_input)
            else:
                hpc_campaign_path = PurePosixPath(hpc_campaign_input)

            diana_endpoint_input = updated_tier2_dict["diana_endpoint"].strip()
            if "campaign" not in diana_endpoint_input.lower():
                st.error("DIANA Endpoint must be in the 'campaign' cluster.")
                st.stop()
            if "catalog" not in diana_endpoint_input.lower():
                st.error("DIANA Endpoint must be in a catalog folder.")
                st.stop()
            if os.name != "nt":
                diana_endpoint_path = Path(diana_endpoint_input)
            else:
                diana_endpoint_path = PurePosixPath(diana_endpoint_input)

            username_input = updated_tier2_dict["username"].strip()
            updated_tier2_dict["hpc_system"] = updated_tier2_dict["hpc_system"].lower()
            hpc_system_input = updated_tier2_dict["hpc_system"].strip()

            user_group_input = str(updated_tier2_dict["user_group"]).strip()

            t1_store = get_db(get_tier1_db_path(qid))
            # only add rosy id and z num to datasheet table if both complete
            valid_rosy_id = rosy_id_input is not None and rosy_id_input.strip()
            if valid_rosy_id and rosy_z_num_input is not None:
                reviewed_rosy_id = validate_rosy(rosy_id_input, int(rosy_z_num_input))
                if reviewed_rosy_id:
                    t1_store.query(f"UPDATE {DATASHEET_TABLE} SET ROSY_ID = ?, ROSY_Z_NUMBER = ?", params=(rosy_id_input, rosy_z_num_input))
                else:
                    st.error("This ROSY ID has not been reviewed yet and cannot be associated with this datasheet. " \
                            "Please try again later or clear the ROSY fields for now.")
                    st.stop()
            elif (valid_rosy_id and rosy_z_num_input is None) or (not valid_rosy_id and rosy_z_num_input is not None):
                st.error("If registering ROSY review, enter both ID and associated Z#. Cannot only save one and not the other.")
                st.stop()
            t1_store.close()

            # check if t2 table already has data and if it's same as current inputs
            if not locations_tbl.empty:
                existing_loc_dict = locations_tbl.iloc[0].to_dict()
                if all(str(existing_loc_dict[k]).strip() == str(updated_tier2_dict[k]).strip() for k in updated_tier2_dict.keys()):
                    st.session_state.render_hpc_move_btn = True
                    st.session_state.tier2_loc_dict = existing_loc_dict
                    st.rerun()

            error_output = lanl_kerberos_check()
            if error_output is not None:
                st.error(error_output)
                st.stop()

            if local_data_input.lower() == "n/a":
                if not (hpc_staging_path.is_absolute() and hpc_staging_path.is_dir()):
                    st.error("HPC Staging Directory must be an absolute path to the data you can access")
                    st.stop()
                try:
                    next(hpc_staging_path.iterdir(), None)
                    with tempfile.NamedTemporaryFile(dir=hpc_staging_path, delete=True):
                        pass
                except (PermissionError, OSError):
                    st.error("HPC Staging Directory must be a directory you can access")
                    st.stop()

                if not (hpc_campaign_path.is_absolute() and hpc_campaign_path.is_dir()):
                    st.error("HPC Campaign Directory must be an absolute path to a directory you can access")
                    st.stop()
                try:
                    next(hpc_campaign_path.iterdir(), None)
                except (PermissionError, OSError):
                    st.error("HPC Campaign Directory must be a directory you can access")
                    st.stop()

                if not (diana_endpoint_path.is_absolute() and diana_endpoint_path.is_dir()):
                    st.error("DIANA Endpoint must be an absolute path to a directory you can access")
                    st.stop()
                try:
                    next(diana_endpoint_path.iterdir(), None)
                except (PermissionError, OSError):
                    st.error("DIANA Endpoint must be a directory you can access")
                    st.stop()
                # set username
                updated_tier2_dict["username"] = getpass.getuser()
                updated_tier2_dict["hpc_system"] = socket.getfqdn()

                if user_group_input:
                    import grp
                    try:
                        grp.getgrnam(user_group_input)
                    except KeyError:
                        st.error("User Group does not exist on this HPC")
                        st.stop()
            else:
                if not (local_path.is_absolute() and local_path.is_dir() and os.access(local_path, os.R_OK | os.W_OK | os.X_OK)):
                    st.error("Local Data Location must be an absolute path to data you can access")
                    st.stop()
                if not hpc_staging_path.is_absolute():
                    st.error("HPC Staging Directory must be an absolute path to a directory on HPC")
                    st.stop()
                if not hpc_campaign_path.is_absolute():
                    st.error("HPC Campaign Directory must be an absolute path to a directory on HPC")
                    st.stop()
                if not diana_endpoint_path.is_absolute():
                    st.error("DIANA Catalog Endpoint Directory must be an absolute path to a directory on HPC")
                    st.stop()

                num_prompts = 5 if user_group_input else 4
                print(f" \nPassword prompt 1/{num_prompts}: validating HPC access")
                spinner_msg = ""
                if os.name == "nt":
                    if locations_tbl["using_ssh"].iloc[0].lower() == "putty":
                        spinner_msg = "- enter password in pop-up window"
                    else:
                        spinner_msg = f"— check the terminal for 1/{num_prompts} password prompts..."
                with st.spinner(f"Validating HPC field inputs {spinner_msg}"):
                    putty_error = None
                    if locations_tbl["using_ssh"].iloc[0].lower() == "putty":
                        cmd = [plink, "-v", "-no-antispoof", "-load", hpc_system_input, "echo", "test"]
                        try:
                            result = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=15)
                        except subprocess.TimeoutExpired as exc:
                            def as_text(value):
                                if value is None:
                                    return ""
                                if isinstance(value, bytes):
                                    return value.decode(errors="replace")
                                return value
                            stdout = as_text(exc.stdout)
                            stderr = as_text(exc.stderr)
                            if "GSSAPI authentication initialisation failed" in stderr:
                                putty_error = dedent("""Need to set CAPI Cert for your session in PuTTY app:
                                1. Open PuTTY app, select the session you were using and  **Load** it. Remember the Host Name field.
                                2. Select 'Default Settings' session and click **Load**
                                3. On the left bar, go to the **Connection -> SSH -> Certificate** screen
                                4. Check box for 'Attempt certificate authentication'
                                5. Select **Set CAPI Cert** and follow on screen steps
                                6. On the left bar, scroll up to **Session**
                                7. Select 'Default Settings' session again and click **Save**
                                8. Delete your previous session (if any)
                                9. Select 'Default Settings' session and click **Load**
                                10. Complete 'Host Name' & 'Saved Sessions' fields for your PuTTY session and click **Save**
                                """).strip()
                            if "Using username" not in stderr:
                                putty_error = "The PuTTY session's Host Name must be 'username@hpc_name'. Update the Host Name field in the PuTTY app"
                            elif any("The host key is not cached for this server" in text for text in (stdout, stderr)):
                                putty_error = "If first connection to this HPC, you must first click 'Open' in the PuTTY app to trust the host"
                            else:
                                putty_error = "Timed out in accessing HPC. Try again."
                    else:
                        cmd = ["ssh", f"{username_input}@{hpc_system_input}", "echo", "test"]
                        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if locations_tbl["using_ssh"].iloc[0].lower() == "putty":
                    if putty_error is not None:
                        st.error(putty_error)
                        st.stop()
                    if "Host does not exist" in result.stderr:
                        st.error("The PuTTY session or Host Name does not exist. Please check spelling and that the session is saved in the PuTTY app")
                        st.stop()
                    if "Using username" not in result.stderr:
                        st.error("The PuTTY session's Host Name must be 'username@hpc_name'. Update the Host Name field in the PuTTY app")
                        st.stop()
                    if any(msg in (result.stdout + result.stderr) for msg in ("Connection abandoned.", "User aborted at host key verification")):
                        st.error("On first connection to this HPC, you must enter 'y' to trust the host. Try again.")
                        st.stop()
                if result.returncode != 0:
                    if os.name == "nt":
                        print("View error on app")
                    st.error("Invalid HPC username or system name")
                    st.code(result.stderr)
                    st.stop()

                print(f" \nPassword prompt 2/{num_prompts}: validating HPC staging directory")
                spinner_msg = ""
                if os.name == "nt":
                    if locations_tbl["using_ssh"].iloc[0].lower() == "putty":
                        spinner_msg = "- enter password in pop-up window"
                    else:
                        spinner_msg = f"— check the terminal for 2/{num_prompts} password prompts..."
                with st.spinner(f"Validating HPC field inputs {spinner_msg}"):
                    if locations_tbl["using_ssh"].iloc[0].lower() == "putty":
                        cmd = [plink, "-no-antispoof", "-load", hpc_system_input, f'cd "{hpc_staging_input}" && pwd && ls']
                    else:
                        cmd = ["ssh", f"{username_input}@{hpc_system_input}", f'cd "{hpc_staging_input}" && pwd && ls']
                    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if result.returncode != 0:
                    if os.name == "nt":
                        print("View error on app")
                    st.error("HPC Staging Directory does not exist or is not accessible for this user")
                    st.code(result.stderr)
                    st.stop()

                print(f" \nPassword prompt 3/{num_prompts}: validating HPC campaign directory")
                spinner_msg = ""
                if os.name == "nt":
                    if locations_tbl["using_ssh"].iloc[0].lower() == "putty":
                        spinner_msg = "- enter password in pop-up window"
                    else:
                        spinner_msg = f"— check the terminal for 3/{num_prompts} password prompts..."
                with st.spinner(f"Validating HPC field inputs {spinner_msg}"):
                    if locations_tbl["using_ssh"].iloc[0].lower() == "putty":
                        cmd = [plink, "-no-antispoof", "-load", hpc_system_input, f'cd "{hpc_campaign_input}" && pwd && ls']
                    else:
                        cmd = ["ssh", f"{username_input}@{hpc_system_input}", f'cd "{hpc_campaign_input}" && pwd && ls']
                    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if result.returncode != 0:
                    if os.name == "nt":
                        print("View error on app")
                    st.error("HPC Campaign Directory does not exist or is not accessible for this user")
                    st.code(result.stderr)
                    st.stop()

                print(f" \nPassword prompt 4/{num_prompts}: validating DIANA endpoint")
                spinner_msg = ""
                if os.name == "nt":
                    if locations_tbl["using_ssh"].iloc[0].lower() == "putty":
                        spinner_msg = "- enter password in pop-up window"
                    else:
                        spinner_msg = f"— check the terminal for 4/{num_prompts} password prompts..."
                with st.spinner(f"Validating HPC field inputs {spinner_msg}"):
                    if locations_tbl["using_ssh"].iloc[0].lower() == "putty":
                        cmd = [plink, "-no-antispoof", "-load", hpc_system_input, f'cd "{diana_endpoint_input}" && pwd && ls']
                    else:
                        cmd = ["ssh", f"{username_input}@{hpc_system_input}", f'cd "{diana_endpoint_input}" && pwd && ls']
                    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
                if result.returncode != 0:
                    if os.name == "nt":
                        print("View error on app")
                    st.error("DIANA Catalog Endpoint Directory does not exist or is not accessible for this user")
                    st.code(result.stderr)
                    st.stop()

                if user_group_input:
                    print(f" \nPassword prompt 5/{num_prompts}: validating user group is valid")
                    spinner_msg = ""
                    if os.name == "nt":
                        if locations_tbl["using_ssh"].iloc[0].lower() == "putty":
                            spinner_msg = "- enter password in pop-up window"
                        else:
                            spinner_msg = f"— check the terminal for 5/{num_prompts} password prompts..."
                    with st.spinner(f"Validating user group input {spinner_msg}"):
                        if locations_tbl["using_ssh"].iloc[0].lower() == "putty":
                            cmd = [plink, "-no-antispoof", "-load", hpc_system_input, shlex.join(["getent", "group", user_group_input])]
                        else:
                            cmd = ["ssh", f"{username_input}@{hpc_system_input}", shlex.join(["getent", "group", user_group_input])]
                        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
                    if result.returncode != 0:
                        if os.name == "nt":
                            ("View error on app")
                        st.error("User Group does not exist on this HPC")
                        st.code(result.stderr)
                        st.stop()
                if os.name == "nt":
                    print(" \nGo back to app")

            col_names = locations_tbl.columns.tolist()
            if "using_ssh" in col_names:
                col_names.remove("using_ssh")
            new_values = list(updated_tier2_dict.values())
            store = get_db(tier2_db_path)
            query = (f'UPDATE {TIER_2_TABLE} SET ' + ", ".join(f'"{k}" = ?' for k in col_names))
            store.query(query, params=new_values)
            store.close()

            st.session_state.render_hpc_move_btn = True
            updated_tier2_dict["using_ssh"] = locations_tbl["using_ssh"].iloc[0]
            st.session_state.tier2_loc_dict = updated_tier2_dict
            st.session_state.local_to_staging_moved = False
            st.session_state.staging_to_campaign_moved = False
            st.rerun()



    # DSI MOVE PORTION
    else:
        st.divider()
        locations_dict: dict[str, str] = st.session_state.tier2_loc_dict
        local_data = locations_dict["local_data_path"]
        username = locations_dict["username"]
        hpc_name = locations_dict["hpc_system"]
        hpc_staging = locations_dict["hpc_staging_space"]
        hpc_campaign = locations_dict["hpc_campaign_space"]
        user_group = locations_dict["user_group"]
        access_permissions_code = locations_dict["access_permissions"]
        diana_endpoint = locations_dict["diana_endpoint"]
        contact_email = locations_dict["contact_email"]
        using_ssh = locations_dict["using_ssh"]

        back_col, other = st.columns([1, 4], width="stretch")
        with back_col:
            if st.button("⬅ Edit Data & HPC Info", width="stretch"):
                st.session_state.render_hpc_move_btn = False
                st.session_state.tier2_loc_dict = None
                st.session_state.ran_change_dialog = False
                st.session_state.local_to_staging_moved = False
                st.session_state.staging_to_campaign_moved = False
                st.rerun()

        if local_data.lower() == "n/a":
            st.subheader("Move data from HPC Staging ➡ Campaign space.")
        else:
            st.subheader("Move data from Local Machine ➡ HPC staging ➡ HPC campaign")
        st.space()
        dsi_move_btn = st.button("Move to HPC", key=f"dsi_move_{qid}", width="stretch", type="primary")

        if dsi_move_btn:
            temp_master_store = get_db(get_master_db_name())
            has_moved = temp_master_store.query(f"SELECT has_moved FROM {PROJECTS_TABLE} WHERE project_id = {qid}", True).iloc[0, 0]
            temp_master_store.close()

            if has_moved.lower() != "no" and not st.session_state.ran_change_dialog:
                confirm_unchanged_data_dialog(qid, has_moved)
                st.stop()

            error_output = lanl_kerberos_check()
            if error_output is not None:
                st.error(error_output)
                st.stop()

            # if local data has been moved in this session and user hasn't changed screens, then check for existing folders already happened earlier
            if not st.session_state.local_to_staging_moved:
                # if short_project_title is in campaign dir, force user to rename
                short_proj_name = get_tier1_db_path(qid, True)
                short_proj_name = short_proj_name.removesuffix("_tier1.db")
                if st.session_state.change_short_proj_title:
                    update_short_project_title_dialog(qid, short_proj_name, hpc_campaign)
                    st.stop()
                else:
                    if local_data.lower() == "n/a":
                        # find existing campaign dirs using if already on hpc
                        hpc_path = Path(hpc_campaign)
                        try:
                            curr_folders = {p.name: p.owner() for p in hpc_path.iterdir() if p.is_dir()}
                        except Exception:
                            st.error("HPC Campaign Directory does not exist. Go to previous screen and enter a valid path.")
                            st.stop()

                    else:
                        print(" \nChecking existing folders on Campaign")
                        spinner_msg = ""
                        if os.name == "nt":
                            if using_ssh.lower() == "putty":
                                spinner_msg = "- enter password in pop-up window"
                            else:
                                spinner_msg = "— check the terminal for 1 password prompt..."
                        with st.spinner(f"Checking HPC Campaign for projects {spinner_msg}"):
                            remote_script = (
                                'id -un && '
                                'if [ -f /etc/bashrc ]; then '
                                '    printf "/etc/bashrc\\n"; '
                                'elif [ -f /etc/bash.bashrc ]; then '
                                '    printf "/etc/bash.bashrc\\n"; '
                                'else '
                                '    printf "\\n"; '
                                'fi; '
                                f'find {shlex.quote(hpc_campaign)} '
                                '-mindepth 1 -maxdepth 1 -type d '
                                '-exec stat -c "%U %n" {} \\;'
                            )
                            remote_command = f"sh -c {shlex.quote(remote_script)}"
                            if using_ssh.lower() == "putty":
                                cmd = [plink, "-no-antispoof", "-load", hpc_name, remote_command]
                            else:
                                cmd = ["ssh", f"{username}@{hpc_name}", remote_command]
                            result = subprocess.run(cmd, capture_output=True, text=True, check=False)
                        if os.name == "nt":
                            print(" \nGo back to app")
                        if result.returncode != 0:
                            st.error("Error checking existing folders in HPC Campaign Directory")
                            st.code(result.stderr)
                            st.stop()

                        username1, _, remaining = result.stdout.partition("\n")
                        bashrc_path, _, directory_output = remaining.partition("\n")
                        bashrc_path = bashrc_path.strip() or None
                        if bashrc_path is None:
                            st.error("HPC does not have necessary bashrc structure to be able to move data")
                            st.stop()
                        st.session_state.bashrc_path = bashrc_path

                        if using_ssh.lower() == "putty":
                            username = username1.strip()

                        curr_folders = {PurePosixPath(path).name: owner for line in directory_output.splitlines() if line.strip()
                                    for owner, path in [line.split(" ", 1)]}

                    # check if short_proj_name is in campaign folder
                    if short_proj_name in curr_folders:
                        # if current username matches the username of person owning data on remote, notify them it will overwrite
                        #TODO?: maybe allow the user to not overwrite with a stop button
                        retrieved_username = curr_folders[short_proj_name]
                        if username == retrieved_username:
                            st.warning("A project with the same name exists on campaign, but it is owned by this user. This move will overwrite that data")
                        else:
                            st.session_state.change_short_proj_title = True
                            update_short_project_title_dialog(qid, short_proj_name, hpc_campaign)
                            st.stop()

            # change current current working dir to the maven_dir so all dbs can be loaded normally
            os.chdir(str(get_maven_dir()))

            # NOTE: for now running index on all data, but eventually will use filecrawled table in t2.db as the index

            # create duplicate of current t2 db without "_tier2" so only short_project.db is name -- move this db, not actual t2
            t2_db_name = get_tier2_db_path(qid, True)
            t1_db_name = get_tier1_db_path(qid, True)
            proj_name = t2_db_name.removesuffix("_tier2.db")
            temp_t2_db_name = proj_name + ".db"
            shutil.copy2(t2_db_name, temp_t2_db_name)

            t2_db_campaign_path = posixpath.join(hpc_campaign, proj_name, temp_t2_db_name)
            t1_store = get_db(t1_db_name)
            datasheet_df = t1_store.get_table(DATASHEET_TABLE, True)
            t1_store.close()

            # create datasheet pdf in local data loc (or hpc staging if already starting from there)
            full_name = to_snake_case(datasheet_df["project_name"].iloc[0].strip()) + DATASHEET_SUFFIX
            full_genesis_dc_name = to_snake_case(datasheet_df["project_name"].iloc[0].strip()) + DATACARD_SUFFIX
            if local_data.lower() == "n/a":
                # hpc_staging is where the datasheet should be stored
                new_datasheet_loc = os.path.join(hpc_staging, full_name)
                new_tier1_dc_loc = os.path.join(hpc_staging, full_genesis_dc_name)
                data_folder_name = Path(hpc_staging).name
            else:
                new_datasheet_loc = os.path.join(local_data, full_name)
                new_tier1_dc_loc = os.path.join(local_data, full_genesis_dc_name)
                data_folder_name = Path(local_data).name
            save_datasheet_pdf(datasheet_df, new_datasheet_loc)
            save_genesis_datacard(qid, new_tier1_dc_loc, hpc_name, posixpath.join(hpc_campaign, proj_name, data_folder_name))

            datasheet_campaign_path = posixpath.join(hpc_campaign, proj_name, data_folder_name, full_name)
            datacard_campaign_path = posixpath.join(hpc_campaign, proj_name, data_folder_name, full_genesis_dc_name)
            t1_store = get_db(t1_db_name)
            if FILE_POINTERS_TABLE in t1_store.list(True):
                t1_store.query(f"UPDATE {FILE_POINTERS_TABLE} SET datsheet_file = ?, datacard_file = ?, tier2_db_path = ?;", 
                               params=(datasheet_campaign_path, datacard_campaign_path, t2_db_campaign_path))
            else:
                file_pointers_dict = {"datsheet_file": datasheet_campaign_path, 
                                      "datacard_file": datacard_campaign_path, 
                                      "tier2_db_path": t2_db_campaign_path}
                t1_store.read(file_pointers_dict, "Collection", FILE_POINTERS_TABLE)
            t1_store.close()

            skip_index = st.session_state.unchanged_data

            # diana federation endpoint entry for this project
            fed_line = f"HPC,{hpc_name},{posixpath.join(hpc_campaign, proj_name, t1_db_name)},data,{username},{contact_email},{datetime.now(UTC).time()}"

            if local_data.lower() == "n/a":
                shell = os.environ.get("SHELL")
                pfcp_result = subprocess.run(["module avail marfs"], shell=True, executable=shell, capture_output=True)
                conduit_result = subprocess.run(["module avail conduit"], shell=True, executable=shell, capture_output=True)
                if "marfs-x86_64" in str(pfcp_result.stderr):
                    copy_tool = "pfcp"
                elif "conduit/conduit-x86_64" in str(conduit_result.stderr):
                    copy_tool = "conduit"
                else:
                    st.error("Data transfer not supported on this HPC system. Ensure you are on a transfer node, not head node.")
                    st.stop()

                scratch_move_error = None
                with st.spinner(f"Moving data to HPC campaign with `{copy_tool}`"):
                    try:
                        # TODO: Turn verbose off after done testing
                        s = Sync(temp_t2_db_name, isVerbose=True, skip_index=skip_index, add_dbs=[t1_db_name])
                        s.index(hpc_staging, hpc_campaign)
                        shutil.copy2(temp_t2_db_name, t2_db_name) # copying over federated/filesystem tables to local tier2 db

                        # delete data in t2 locations table on scratch before moving to campaign
                        store = get_db(temp_t2_db_name)
                        df = store.get_table(TIER_2_TABLE, True, True)
                        df.iloc[0, 1:] = None # delete all col data except the dsi_table_name col
                        store.update(df)
                        store.close()

                        s.copy(copy_tool)
                    except Exception as e:
                        scratch_move_error = e
                
                if scratch_move_error is not None:
                    st.error("Scratch to Campaign Move Error:")
                    lower_error_str = str(scratch_move_error).lower()
                    if "conduit get" in lower_error_str and( "no credentials" in lower_error_str or  "not authenticated" in lower_error_str):
                        st.code("Please run 'conduit get' in another terminal to move data on this HPC.")
                    else:
                        st.code(str(scratch_move_error))
                    st.stop()

                with st.spinner("Registering project in DIANA Catalog"):
                    # register project in diana endpoint
                    endpoint_txt_name = f"{proj_name}_endpoint.txt"
                    Path(endpoint_txt_name).write_text(fed_line, encoding="utf-8")
                    Path(endpoint_txt_name).chmod(0o644)

                    if copy_tool == "conduit":
                        result = subprocess.run(["bash", "-lc", "type conduit"], capture_output=True, text=True)
                        copy_command = str(result.stdout).split()
                        for idx, s in enumerate(copy_command):
                            if "/" in s:
                                copy_command = copy_command[idx:idx+3]
                                break
                        copy_command.extend(["cp", endpoint_txt_name, os.path.join(diana_endpoint, endpoint_txt_name)])
                    else:
                        copy_command = ["bash", "-lc", f"module load marfs && pfcp {endpoint_txt_name} {os.path.join(diana_endpoint, endpoint_txt_name)}"]
                    process = subprocess.Popen(copy_command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='latin-1')
                    stdout, stderr = process.communicate()

                if process.returncode != 0:
                    st.error("Registering this project in the DIANA catalog failed")
                    if any("SyntaxWarning: invalid escape sequence" in text for text in (stdout, stderr)):
                        st.code(f"Unable to move '{proj_name}' to {hpc_campaign}. Verify you have write permissions.")
                    else:
                        st.code(stderr)
                    st.stop()

            else:
                if not st.session_state.local_to_staging_moved:
                    local_move_error = None
                    spinner_msg = ""
                    if os.name == "nt":
                        if using_ssh.lower() == "putty":
                            spinner_msg = "- enter password in pop-up window"
                        else:
                            spinner_msg = "— check the terminal for 3-4 password prompts..."
                    with st.spinner(f"Moving local data to HPC Staging space (might take some time) {spinner_msg}"):
                        print(" \n \nMoving local data to HPC Staging space\n ")
                        try:
                            # TODO: Turn verbose off after done testing
                            s = Sync(temp_t2_db_name, isVerbose=True, skip_index=skip_index, add_dbs=[t1_db_name])
                            if using_ssh.lower() == "putty":
                                s.index(local_data, hpc_staging)
                            else:
                                s.index(local_data, f"{username}@{hpc_name}:{hpc_staging}")

                            # if on windows, close temp tier 2 db before copying it due to windows locking issue
                            if os.name == "nt":
                                fnull = open(os.devnull, 'w')
                                with redirect_stdout(fnull):
                                    s.t.unload_module('backend', s.backend_name, 'back-write')

                            shutil.copy2(temp_t2_db_name, t2_db_name) # copying over federated/filesystem tables to local tier2 db

                            # if on windows, need to reopen temp tier 2 db because closed it above
                            if os.name == "nt":
                                fnull = open(os.devnull, 'w')
                                with redirect_stdout(fnull):
                                    s.t.load_module('backend', s.backend_name, 'back-write', filename=s.full_db_name)

                            if using_ssh.lower() == "putty":
                                s.copy("putty", putty_session=hpc_name) # use putty command for windows-putty users
                            else:
                                if os.name == "nt":
                                    s.copy("scp") # windows does not have rsync
                                else:
                                    s.copy("rsync") # linux/mac supports rsync
                        except Exception as e:
                            local_move_error = e
                            if os.name == "nt":
                                print(" \nGo back to app")

                    if local_move_error is not None:
                        st.error("Local Data to HPC Staging Move Error:")
                        st.code(str(local_move_error))
                        st.stop()

                    st.session_state.local_to_staging_moved = True

                if not st.session_state.staging_to_campaign_moved:
                    # run remote script to move from scratch to campaign
                    script = REMOTE_MOVE_SCRIPT
                    full_staging_path = posixpath.join(hpc_staging, proj_name)
                    script = script.replace('00000', repr(full_staging_path)) # staging folder
                    script = script.replace('11111', repr(t1_db_name)) # t1 db name
                    script = script.replace('22222', repr(temp_t2_db_name)) # t2 db name
                    script = script.replace('33333', repr(str(Path(local_data).name))) # just name of data folder
                    script = script.replace('44444', repr(hpc_campaign)) # campaign folder
                    script = script.replace('55555', repr(TIER_2_TABLE)) # t2 locations table name

                    spinner_msg = ""
                    if os.name == "nt":
                        if using_ssh.lower() == "putty":
                            spinner_msg = "- enter password in pop-up window"
                        else:
                            spinner_msg = "— check the terminal for 1 password prompt..."
                    with st.spinner(f"Moving data from HPC Staging to HPC campaign (might take some time) {spinner_msg}"):
                        print(" \n \nMoving data from HPC Staging to HPC campaign")
                        remote_command = "bash -c " + shlex.quote(f"source {st.session_state.bashrc_path} && module load dsi && python3 -")
                        if using_ssh.lower() == "putty":
                            cmd = [plink, "-no-antispoof", "-load", hpc_name, remote_command]
                        else:
                            cmd = ["ssh", f"{username}@{hpc_name}", remote_command]
                        remote_run = subprocess.run(cmd, input=script, text=True, capture_output=True, check=False)
                    if remote_run.returncode != 0:
                        st.error("HPC Staging to Campaign Move Error:")
                        if remote_run.stderr:
                            output = remote_run.stdout.lower()
                            if "Add the DSI HPC module to your shell config file" in remote_run.stdout:
                                st.code("Add the DSI HPC module to your shell config file")
                            elif "Only testing on this HPC for now" in remote_run.stdout:
                                st.code("Data transfer not supported on this HPC system. Ensure you are on a transfer node, not head node.")
                            elif "conduit get" in output and ("no credentials" in output or "failed" in output):
                                st.code(f"In a new terminal session on '{hpc_name}', run 'conduit get' to enable data transfer to campaign.")
                            elif any("SyntaxWarning: invalid escape sequence" in text for text in (remote_run.stdout, remote_run.stderr)):
                                st.code(f"Unable to move '{proj_name}' to {hpc_campaign}. Verify you have write permissions.")
                            elif "bash: /etc/bashrc: No such file or directory" in remote_run.stderr:
                                if using_ssh.lower() == "putty":
                                    st.code(f"Please ensure your putty session '{hpc_name}' represents an HPC transfer node")
                                else:
                                    st.code(f"Please ensure '{hpc_name}' is an HPC transfer node")
                            else:
                                st.code(remote_run.stderr)
                        if os.name == "nt":
                            print(" \nGo back to app")
                        st.stop()

                    if "Only testing on this HPC for now" in remote_run.stdout:
                        st.error("Data transfer not supported on this HPC system. Ensure you are on a transfer node, not head node.")
                        st.stop()
                    elif "Add the DSI HPC module to your shell config file" in remote_run.stdout:
                        st.error("Add the DSI HPC module to your shell config file")
                        st.stop()

                    marker = "DSI HPC Staging to Campaign Move Error"
                    idx = remote_run.stdout.find(marker)
                    if idx != -1:
                        st.error("HPC Staging to Campaign Move Error")
                        output = remote_run.stdout.lower()
                        if "conduit get" in output and ("no credentials" in output or "failed" in output):
                            st.code(f"In a new terminal session on '{hpc_name}', run 'conduit get' to enable data transfer to campaign.")
                        elif any("SyntaxWarning: invalid escape sequence" in text for text in (remote_run.stdout, remote_run.stderr)):
                            st.code(f"Unable to move '{proj_name}' to {hpc_campaign}. Verify you have write permissions.")
                        else:
                            st.code(remote_run.stdout[idx + len(marker):])
                        st.stop()
                    
                    st.session_state.staging_to_campaign_moved = True

                endpoint_script = REMOTE_REGISTER_ENDPOINT_SCRIPT
                full_staging_path = posixpath.join(hpc_staging, proj_name)
                endpoint_script = endpoint_script.replace('00000', repr(full_staging_path)) # staging folder
                endpoint_script = endpoint_script.replace('11111', repr(fed_line))
                endpoint_script = endpoint_script.replace('22222', repr(proj_name))
                endpoint_script = endpoint_script.replace('33333', repr(diana_endpoint))

                spinner_msg = ""
                if os.name == "nt":
                    if using_ssh.lower() == "putty":
                        spinner_msg = "- enter password in pop-up window"
                    else:
                        spinner_msg = "— check the terminal for 1 password prompt..."
                with st.spinner(f"Registering project in DIANA Catalog {spinner_msg}"):
                    print(" \n \nRegistering project in DIANA Catalog")
                    remote_command = "bash -c " + shlex.quote(f"source {st.session_state.bashrc_path} && module load dsi && python3 -")
                    if using_ssh.lower() == "putty":
                        cmd = [plink, "-no-antispoof", "-load", hpc_name, remote_command]
                    else:
                        cmd = ["ssh", f"{username}@{hpc_name}", remote_command]
                    remote_endpoint_run = subprocess.run(cmd, input=endpoint_script, text=True, capture_output=True, check=False)

                if remote_endpoint_run.returncode != 0:
                    st.error("Error registering project in DIANA Catalog:")
                    if remote_endpoint_run.stderr:
                        output = remote_endpoint_run.stdout
                        if "Only testing on this HPC for now" in remote_endpoint_run.stdout:
                            st.code("Cannot register this project on this HPC system. Ensure you are on a transfer node, not head node.")
                        elif "Endpoint error" in remote_endpoint_run.stdout:
                            if "SyntaxWarning: invalid escape sequence" in remote_endpoint_run.stdout:
                                st.code(f"Unable to register '{proj_name}' in {diana_endpoint}. Verify you have write permissions.")
                            else:
                                st.code(remote_endpoint_run.stdout.split("Endpoint error", 1)[1])
                        elif "bash: /etc/bashrc: No such file or directory" in remote_endpoint_run.stderr:
                            if using_ssh.lower() == "putty":
                                st.code(f"Please ensure your putty session '{hpc_name}' represents an HPC transfer node")
                            else:
                                st.code(f"Please ensure '{hpc_name}' is an HPC transfer node")
                        else:
                            st.code(remote_endpoint_run.stderr)
                            st.code(output)
                    if os.name == "nt":
                        print(" \nGo back to app")
                    st.stop()                

            # set user group and access permissions after move
            full_campaign_path = posixpath.join(hpc_campaign, proj_name)
            if local_data.lower() == "n/a":
                if user_group:
                    with st.spinner("Updating user group on Campaign"):
                        cmd = ["chgrp", "-R", user_group, full_campaign_path]
                        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
                    if result.returncode != 0:
                        st.error("Error setting user group for data on Campaign")
                        st.code(result.stderr)
                        if os.name == "nt":
                            print(" \nGo back to app")
                        st.stop()

                if access_permissions_code is not None:
                    with st.spinner("Updating data access permissions on Campaign"):
                        cmd = ["chmod", "-R", access_permissions_code, full_campaign_path]
                        result = subprocess.run(cmd, capture_output=True, text=True, check=False)
                    if result.returncode != 0:
                        st.error("Error setting access permissions for data on Campaign")
                        st.code(result.stderr)
                        if os.name == "nt":
                            print(" \nGo back to app")
                        st.stop()
            else:
                if user_group and access_permissions_code:
                    print(" \nUpdating user group and data access permissions on HPC campaign")
                    spinner_msg = ""
                    if os.name == "nt":
                        if using_ssh.lower() == "putty":
                            spinner_msg = "- enter password in pop-up window"
                        else:
                            spinner_msg = "— check the terminal for 1 password prompt..."
                    with st.spinner(f"Updating data group and access permissions on HPC Campaign {spinner_msg}"):
                        change_cmd_string = ""
                        if user_group:
                            change_cmd_string = f"chgrp -R {user_group} {full_campaign_path}"
                        if access_permissions_code is not None:
                            if change_cmd_string == "":
                                change_cmd_string = f"chmod -R {access_permissions_code} {full_campaign_path}"
                            else:
                                change_cmd_string += f" && chmod -R {access_permissions_code} {full_campaign_path}"

                        if change_cmd_string != "":
                            if using_ssh.lower() == "putty":
                                cmd = [plink, "-load", hpc_name, change_cmd_string]
                            else:
                                cmd = ["ssh", f"{username}@{hpc_name}", change_cmd_string]
                            result = subprocess.run(cmd, capture_output=True, text=True, check=False)
                    if result.returncode != 0:
                        st.error("Error updating user group and data access permissions on HPC campaign")
                        st.code(result.stderr)
                        if os.name == "nt":
                            print(" \nGo back to app")
                        st.stop()

            if os.name == "nt":
                print(" \nGo back to app")

            # after move, delete the temp t1 & t2 dbs that were actually moved
            os.remove(temp_t2_db_name)

            # after successful move, set 'has_moved' col for this project in maven.db to be path to local data
            master_store = get_db(get_master_db_name())
            master_df = master_store.find(f"project_id = {qid}", True, True)
            master_df["has_moved"] = local_data if local_data.lower() != "n/a" else hpc_staging
            master_store.update(master_df)
            master_store.close()
            st.session_state.unchanged_data = False
            st.session_state.ran_change_dialog = False
            st.session_state.local_to_staging_moved = False
            st.session_state.staging_to_campaign_moved = False

            st.success(f"Successfully moved data with DSI to HPC campaign: {posixpath.join(hpc_campaign, proj_name)}/")
