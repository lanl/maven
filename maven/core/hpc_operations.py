"""
HPC operations for MAVEN.

DSI-based data movement to HPC campaign directories.
Requires SSH key-based authentication.
No Streamlit dependencies.
"""

import os
import shutil
import subprocess
import shlex
import threading
import time
import sys
from pathlib import Path, PurePosixPath
from datetime import UTC, datetime
from typing import Optional

from dsi.dsi import DSI
from dsi.sync import Sync

from maven.core.config import (
    DATACARD_SUFFIX,
    DATASHEET_SUFFIX,
    FILE_POINTERS_TABLE,
    REMOTE_MOVE_SCRIPT,
    REMOTE_REGISTER_ENDPOINT_SCRIPT,
    TIER2_DB_SUFFIX,
    TIER_2_TABLE,
    get_maven_dir,
)
from maven.core.database import (
    get_tier1_db_path,
    get_tier2_db_path,
    get_db,
    update_datasheet,
    get_datasheet,
    get_master_db_name,
)
from maven.core.models import HPCConfig, HPCMoveResult
from maven.core.validation import validate_ssh_keys_configured


class ServerHeartbeat:
    """
    Heartbeat mechanism to prevent SSH server timeouts during long operations.

    Sends periodic empty print statements to keep the connection alive.
    """

    def __init__(self, interval: int = 300):
        """
        Initialize heartbeat.

        Args:
            interval: Heartbeat interval in seconds (default 300 = 5 minutes)
        """
        self.interval = interval
        self.stop_event = threading.Event()
        self.thread = None

    def _heartbeat_loop(self):
        """Background thread that prints heartbeat."""
        while not self.stop_event.is_set():
            # Print empty line to stdout (keeps SSH connection alive)
            print(".", end="", flush=True)
            time.sleep(self.interval)

    def start(self):
        """Start heartbeat thread."""
        if self.thread is None or not self.thread.is_alive():
            self.stop_event.clear()
            self.thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
            self.thread.start()

    def stop(self):
        """Stop heartbeat thread."""
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=1)


def safe_db_copy(src_path: str, dst_path: str, unload_before: bool = True) -> None:
    """
    Safely copy database file, handling Windows file locking issues.

    On Windows, open database handles can prevent file operations.
    This function ensures all handles are closed before copying.

    Args:
        src_path: Source database path
        dst_path: Destination database path
        unload_before: If True, explicitly unload/reload database (Windows workaround)
    """
    import platform

    # On Windows, add small delay to ensure file handles released
    if platform.system() == "Windows" and unload_before:
        # Give OS time to release file handles
        time.sleep(0.5)

    # Perform copy
    shutil.copy2(src_path, dst_path)

    # On Windows, another small delay after copy
    if platform.system() == "Windows":
        time.sleep(0.2)


def setup_hpc_config(project_id: int, config: HPCConfig) -> tuple[bool, Optional[str]]:
    """
    Save HPC configuration for project.

    Args:
        project_id: Project ID
        config: HPCConfig object

    Returns:
        Tuple of (success, error_message)
    """
    # Validate SSH keys configured
    is_configured, error = validate_ssh_keys_configured(config.hpc_system)
    if not is_configured:
        return False, error

    # Save to Tier 2 database
    tier2_db = get_tier2_db_path(project_id)
    store = get_db(tier2_db)

    tier2_data = {
        "local_data_path": config.local_data_path,
        "username": config.username,
        "hpc_system": config.hpc_system,
        "hpc_staging_space": config.hpc_staging,
        "hpc_campaign_space": config.hpc_campaign,
        "user_group": config.user_group or "",
        "access_permissions": config.access_permissions or "",
        "diana_endpoint": config.diana_endpoint,
        "contact_email": config.contact_email or "",
        "using_ssh": config.using_ssh
    }

    # Update tier 2 table
    query = f'UPDATE {TIER_2_TABLE} SET ' + ", ".join(f'"{k}" = ?' for k in tier2_data)
    store.query(query, params=list(tier2_data.values()))
    store.close()

    return True, None


def get_hpc_config(project_id: int) -> Optional[HPCConfig]:
    """
    Get HPC configuration for project.

    Args:
        project_id: Project ID

    Returns:
        HPCConfig or None if not configured
    """
    tier2_db = get_tier2_db_path(project_id)
    store = get_db(tier2_db)
    df = store.get_table(TIER_2_TABLE, True)
    store.close()

    if df.empty or not df["hpc_system"].iloc[0]:
        return None

    row = df.iloc[0]
    return HPCConfig(
        hpc_system=row["hpc_system"],
        username=row["username"],
        hpc_staging=row["hpc_staging_space"],
        hpc_campaign=row["hpc_campaign_space"],
        diana_endpoint=row["diana_endpoint"],
        local_data_path=row["local_data_path"],
        user_group=row["user_group"] if row["user_group"] else None,
        access_permissions=row["access_permissions"] if row["access_permissions"] else None,
        contact_email=row["contact_email"] if row["contact_email"] else None,
        using_ssh=row["using_ssh"]
    )


def move_to_hpc(
    project_id: int,
    non_interactive: bool = False,
    skip_index: bool = False
) -> HPCMoveResult:
    """
    Move data to HPC campaign directory.

    Requires SSH key-based authentication configured in ~/.ssh/config.

    Args:
        project_id: Project ID
        non_interactive: If True, fail on any prompts (no password prompts)
        skip_index: If True, skip re-indexing data (faster if data unchanged)

    Returns:
        HPCMoveResult with success status and details
    """
    # Get HPC config
    config = get_hpc_config(project_id)
    if config is None:
        return HPCMoveResult(
            success=False,
            campaign_path="",
            error_message="HPC not configured for this project. Run 'maven hpc setup' first."
        )

    # Validate SSH keys
    if non_interactive:
        is_configured, error = validate_ssh_keys_configured(config.hpc_system)
        if not is_configured:
            return HPCMoveResult(
                success=False,
                campaign_path="",
                error_message=f"SSH keys not configured: {error}"
            )

    # Change to maven_dir
    maven_dir = get_maven_dir()
    if maven_dir is None:
        return HPCMoveResult(
            success=False,
            campaign_path="",
            error_message="MAVEN directory not configured"
        )
    os.chdir(str(maven_dir))

    # Get database paths
    t1_db_name = get_tier1_db_path(project_id, only_name=True)
    t2_db_name = get_tier2_db_path(project_id, only_name=True)
    proj_name = t2_db_name.removesuffix(TIER2_DB_SUFFIX)

    # Create temporary t2 db (without "_tier2" suffix for move)
    temp_t2_db_name = proj_name + ".db"
    safe_db_copy(t2_db_name, temp_t2_db_name, unload_before=True)

    # Generate datasheet PDF and datacard
    from maven.app import generate_datasheet_pdf, generate_tier1_datacard, to_snake_case

    datasheet_df = get_datasheet(project_id, df_return=True)
    full_name = to_snake_case(datasheet_df["project_name"].iloc[0].strip()) + DATASHEET_SUFFIX
    full_genesis_dc_name = to_snake_case(datasheet_df["project_name"].iloc[0].strip()) + DATACARD_SUFFIX

    # Determine data location
    local_data = config.local_data_path
    if local_data.lower() == "n/a":
        # Already on HPC staging
        new_datasheet_loc = os.path.join(config.hpc_staging, full_name)
        new_tier1_dc_loc = os.path.join(config.hpc_staging, full_genesis_dc_name)
        data_folder_name = Path(config.hpc_staging).name
    else:
        # Local data
        new_datasheet_loc = os.path.join(local_data, full_name)
        new_tier1_dc_loc = os.path.join(local_data, full_genesis_dc_name)
        data_folder_name = Path(local_data).name

    generate_datasheet_pdf(datasheet_df, new_datasheet_loc)
    campaign_data_path = config.hpc_system + ":" + os.path.join(config.hpc_campaign, proj_name, data_folder_name)
    generate_tier1_datacard(project_id, new_tier1_dc_loc, campaign_data_path)

    # Update file pointers in tier1 db
    datasheet_campaign_path = os.path.join(config.hpc_campaign, proj_name, data_folder_name, full_name)
    datacard_campaign_path = os.path.join(config.hpc_campaign, proj_name, data_folder_name, full_genesis_dc_name)
    t2_db_campaign_path = os.path.join(config.hpc_campaign, proj_name, temp_t2_db_name)

    t1_store = get_db(t1_db_name)
    if FILE_POINTERS_TABLE in t1_store.list(True):
        t1_store.query(
            f"UPDATE {FILE_POINTERS_TABLE} SET datsheet_file = ?, datacard_file = ?, tier2_db_path = ?;",
            params=(datasheet_campaign_path, datacard_campaign_path, t2_db_campaign_path)
        )
    else:
        file_pointers_dict = {
            "datsheet_file": datasheet_campaign_path,
            "datacard_file": datacard_campaign_path,
            "tier2_db_path": t2_db_campaign_path
        }
        t1_store.read(file_pointers_dict, "Collection", FILE_POINTERS_TABLE)
    t1_store.close()

    # Prepare DIANA federation endpoint entry
    fed_line = f"HPC,{config.hpc_system},{os.path.join(config.hpc_campaign, proj_name, t1_db_name)},data,{config.username},{config.contact_email or ''},{datetime.now(UTC).time()}"

    result = HPCMoveResult(
        success=False,
        campaign_path=os.path.join(config.hpc_campaign, proj_name)
    )

    # Start heartbeat to prevent SSH timeout during long operations
    heartbeat = ServerHeartbeat(interval=300)  # Every 5 minutes
    heartbeat.start()

    try:
        if local_data.lower() == "n/a":
            # Already on HPC - move from staging to campaign
            result = _move_staging_to_campaign(
                project_id,
                config,
                temp_t2_db_name,
                t1_db_name,
                t2_db_name,
                proj_name,
                data_folder_name,
                fed_line,
                skip_index,
                non_interactive
            )
        else:
            # Move from local to staging, then staging to campaign
            result = _move_local_to_hpc(
                project_id,
                config,
                temp_t2_db_name,
                t1_db_name,
                t2_db_name,
                proj_name,
                local_data,
                data_folder_name,
                fed_line,
                skip_index,
                non_interactive
            )

        # Update master DB on success
        if result.success:
            master_store = get_db(get_master_db_name())
            master_df = master_store.find(f"project_id = {project_id}", True, True)
            master_df["has_moved"] = local_data if local_data.lower() != "n/a" else config.hpc_staging
            master_store.update(master_df)
            master_store.close()

    finally:
        # Stop heartbeat
        heartbeat.stop()

        # Cleanup temp DB
        if os.path.exists(temp_t2_db_name):
            os.remove(temp_t2_db_name)

    return result


def _move_staging_to_campaign(
    project_id: int,
    config: HPCConfig,
    temp_t2_db_name: str,
    t1_db_name: str,
    t2_db_name: str,
    proj_name: str,
    data_folder_name: str,
    fed_line: str,
    skip_index: bool,
    non_interactive: bool
) -> HPCMoveResult:
    """Move data from HPC staging to campaign (already on HPC)."""

    # Determine copy tool
    result = subprocess.run(["module", "avail", "conduit"], shell=True, executable="/bin/bash", capture_output=True)
    if "conduit/conduit-x86_64" in str(result.stderr):
        copy_tool = "conduit"
    elif shutil.which("pfcp"):
        copy_tool = "pfcp"
    else:
        return HPCMoveResult(
            success=False,
            campaign_path=os.path.join(config.hpc_campaign, proj_name),
            error_message="Data transfer not supported on this HPC system. Ensure you are on a transfer node."
        )

    # Move data with DSI
    try:
        s = Sync(temp_t2_db_name, isVerbose=True, skip_index=skip_index, add_dbs=[t1_db_name])
        s.index(config.hpc_staging, config.hpc_campaign)
        safe_db_copy(temp_t2_db_name, t2_db_name, unload_before=True)

        # Delete tier 2 locations table data before move
        store = get_db(temp_t2_db_name)
        df = store.get_table(TIER_2_TABLE, True, True)
        df.iloc[0, 1:] = None
        store.update(df)
        store.close()

        s.copy(copy_tool)
    except Exception as e:
        return HPCMoveResult(
            success=False,
            campaign_path=os.path.join(config.hpc_campaign, proj_name),
            error_message=f"Staging to campaign move error: {str(e)}"
        )

    # Register in DIANA endpoint
    endpoint_file = f"{proj_name}_endpoint.txt"
    Path(endpoint_file).write_text(fed_line, encoding="utf-8")
    Path(endpoint_file).chmod(0o644)

    if copy_tool == "conduit":
        result = subprocess.run(["bash", "-lc", "type conduit"], capture_output=True, text=True)
        copy_command = str(result.stdout).split()
        for idx, s in enumerate(copy_command):
            if "/" in s:
                copy_command = copy_command[idx:idx+3]
                break
        copy_command.extend(["cp", endpoint_file, os.path.join(config.diana_endpoint, endpoint_file)])
    else:
        copy_command = ["pfcp", endpoint_file, os.path.join(config.diana_endpoint, endpoint_file)]

    process = subprocess.Popen(copy_command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='latin-1')
    stdout, stderr = process.communicate()

    if process.returncode != 0:
        return HPCMoveResult(
            success=False,
            campaign_path=os.path.join(config.hpc_campaign, proj_name),
            error_message=f"Failed to register in DIANA catalog: {stderr}",
            campaign_moved=True
        )

    return HPCMoveResult(
        success=True,
        campaign_path=os.path.join(config.hpc_campaign, proj_name),
        staging_moved=True,
        campaign_moved=True,
        diana_registered=True
    )


def _move_local_to_hpc(
    project_id: int,
    config: HPCConfig,
    temp_t2_db_name: str,
    t1_db_name: str,
    t2_db_name: str,
    proj_name: str,
    local_data: str,
    data_folder_name: str,
    fed_line: str,
    skip_index: bool,
    non_interactive: bool
) -> HPCMoveResult:
    """Move data from local machine to HPC (via staging to campaign)."""
    import posixpath

    # Move local to staging
    try:
        s = Sync(temp_t2_db_name, isVerbose=True, skip_index=skip_index, add_dbs=[t1_db_name])
        if config.using_ssh.lower() == "putty":
            s.index(local_data, config.hpc_staging)
        else:
            s.index(local_data, f"{config.username}@{config.hpc_system}:{config.hpc_staging}")
        safe_db_copy(temp_t2_db_name, t2_db_name, unload_before=True)

        if config.using_ssh.lower() == "putty":
            s.copy("putty", putty_session=config.hpc_system)
        else:
            if os.name == "nt":
                s.copy("scp")
            else:
                s.copy("rsync")
    except Exception as e:
        return HPCMoveResult(
            success=False,
            campaign_path=os.path.join(config.hpc_campaign, proj_name),
            error_message=f"Local to staging move error: {str(e)}"
        )

    # Move staging to campaign (via remote script)
    script = REMOTE_MOVE_SCRIPT

    full_staging_path = posixpath.join(config.hpc_staging, proj_name)
    script = script.replace('00000', repr(full_staging_path))
    script = script.replace('11111', repr(t1_db_name))
    script = script.replace('22222', repr(temp_t2_db_name))
    script = script.replace('33333', repr(str(Path(local_data).name)))
    script = script.replace('44444', repr(config.hpc_campaign))
    script = script.replace('55555', repr(TIER_2_TABLE))

    # Execute remote script
    remote_command = "bash -c python3 -"
    if config.using_ssh.lower() == "putty":
        cmd = ["plink", "-load", config.hpc_system, remote_command]
    else:
        cmd = ["ssh", f"{config.username}@{config.hpc_system}", remote_command]

    remote_run = subprocess.run(cmd, input=script, text=True, capture_output=True, check=False)

    if remote_run.returncode != 0:
        return HPCMoveResult(
            success=False,
            campaign_path=os.path.join(config.hpc_campaign, proj_name),
            error_message=f"Staging to campaign move error: {remote_run.stderr}",
            staging_moved=True
        )

    # Register in DIANA endpoint (via remote script)
    endpoint_script = REMOTE_REGISTER_ENDPOINT_SCRIPT

    endpoint_script = endpoint_script.replace('00000', repr(full_staging_path))
    endpoint_script = endpoint_script.replace('11111', repr(fed_line))
    endpoint_script = endpoint_script.replace('22222', repr(proj_name))
    endpoint_script = endpoint_script.replace('33333', repr(config.diana_endpoint))

    remote_endpoint_run = subprocess.run(cmd, input=endpoint_script, text=True, capture_output=True, check=False)

    if remote_endpoint_run.returncode != 0:
        return HPCMoveResult(
            success=False,
            campaign_path=os.path.join(config.hpc_campaign, proj_name),
            error_message=f"DIANA registration error: {remote_endpoint_run.stderr}",
            staging_moved=True,
            campaign_moved=True
        )

    return HPCMoveResult(
        success=True,
        campaign_path=os.path.join(config.hpc_campaign, proj_name),
        staging_moved=True,
        campaign_moved=True,
        diana_registered=True
    )


def complete_optional_fields(
    project_id: int,
    datacard_path: str,
    config: HPCConfig,
    campaign_path: str
) -> None:
    """
    Fill optional v2.0 fields after HPC data move.

    Updates compliance fields (DoE, OSTI, IRB) and HPC-specific fields
    in the saved YAML datacard.

    Args:
        project_id: Project ID
        datacard_path: Path to saved YAML datacard file
        config: HPC configuration
        campaign_path: Final campaign directory path
    """
    import yaml
    from pathlib import Path

    # Load existing datacard
    datacard_file = Path(datacard_path)
    if not datacard_file.exists():
        return  # No datacard to update

    with open(datacard_file, 'r', encoding='utf-8') as f:
        datacard_data = yaml.safe_load(f)

    # Get datasheet to check for compliance fields
    from maven.core.database import get_datasheet

    datasheet_df = get_datasheet(project_id)

    # DoE Data Management Plan detection (from s2.3 - funding)
    funding_col = "s2.3"
    if funding_col in datasheet_df.columns:
        funding_text = str(datasheet_df[funding_col].iloc[0]).lower()
        if "department of energy" in funding_text or "doe" in funding_text:
            datacard_data["governed_use.compliance.doe_data_management_plan"] = "Yes"
        elif funding_text and funding_text != "nan":
            datacard_data["governed_use.compliance.doe_data_management_plan"] = "not_applicable"
        else:
            datacard_data["governed_use.compliance.doe_data_management_plan"] = "unknown"

    # IRB approval detection (from s4.8-s4.14 - human subjects)
    human_subjects_cols = ["s4.8", "s4.10", "s4.11", "s4.12", "s4.13", "s4.14"]
    human_subjects_text = ""
    for col in human_subjects_cols:
        if col in datasheet_df.columns:
            val = str(datasheet_df[col].iloc[0])
            if val and val != "nan":
                human_subjects_text += val + " "

    if human_subjects_text:
        human_subjects_text = human_subjects_text.lower()
        if ("consent" in human_subjects_text or "irb" in human_subjects_text) and \
           ("yes" in human_subjects_text or "approved" in human_subjects_text):
            datacard_data["governed_use.compliance.irb_approved"] = "Yes"
        elif "human" in human_subjects_text:
            datacard_data["governed_use.compliance.irb_approved"] = "No"
        else:
            datacard_data["governed_use.compliance.irb_approved"] = "not_applicable"
    else:
        datacard_data["governed_use.compliance.irb_approved"] = "not_applicable"

    # HPC-specific fields
    datacard_data["accessibility.hpc_system"] = config.hpc_system
    datacard_data["accessibility.campaign_path"] = campaign_path
    datacard_data["accessibility.diana_endpoint"] = config.diana_endpoint

    # DSI version
    try:
        import dsi
        datacard_data["accessibility.dsi_version"] = dsi.__version__
    except (ImportError, AttributeError):
        pass

    # Update supports flags based on completed sections
    datacard_data["supports_accessibility"] = "true"
    if any(key.startswith("governed_use.") for key in datacard_data if datacard_data.get(key)):
        datacard_data["supports_governed_use"] = "true"

    # Save updated datacard
    with open(datacard_file, 'w', encoding='utf-8') as f:
        yaml.dump(datacard_data, f, default_flow_style=False, allow_unicode=True)
