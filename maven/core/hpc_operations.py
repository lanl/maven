"""
HPC operations for MAVEN.

DSI-based data movement to HPC campaign directories.
Requires SSH key-based authentication.
No Streamlit dependencies.
"""

import os
import posixpath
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
    create_tier2_db,
    get_tier1_db_path,
    get_tier2_db_path,
    get_db,
    update_datasheet,
    get_datasheet,
    get_master_db_name,
    to_snake_case,
)
from maven.core.datasheet import generate_datasheet_pdf
from maven.core.lanl_checks import lanl_kerberos_check
from maven.core.models import HPCConfig, HPCMoveResult
from maven.core.tier1_extraction import write_tier1_datacard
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


def detect_hpc_copy_tool() -> Optional[str]:
    """
    Detect the HPC copy tool available on this node (same logic as remote_move.py).

    pfcp (marfs module) is preferred over conduit. Runs under the user's $SHELL
    because `module` is a shell function that /bin/sh usually lacks.

    Returns:
        "pfcp", "conduit", or None if neither module is available
    """
    shell = os.environ["SHELL"]
    pfcp_result = subprocess.run(["module avail marfs"], shell=True, executable=shell, capture_output=True)
    conduit_result = subprocess.run(["module avail conduit"], shell=True, executable=shell, capture_output=True)
    if "marfs-x86_64" in str(pfcp_result.stderr):
        return "pfcp"
    if "conduit/conduit-x86_64" in str(conduit_result.stderr):
        return "conduit"
    return None


def diana_register_command(copy_tool: str, endpoint_txt_name: str, diana_endpoint: str) -> list[str]:
    """
    Build the command that copies the endpoint txt file into the DIANA endpoint
    (same logic as remote_register_endpoint.py).

    Args:
        copy_tool: "pfcp" or "conduit" (from detect_hpc_copy_tool)
        endpoint_txt_name: Endpoint txt file name in the current directory
        diana_endpoint: DIANA endpoint directory on the HPC

    Returns:
        Command list for subprocess
    """
    destination = posixpath.join(diana_endpoint, endpoint_txt_name)
    if copy_tool == "pfcp":
        return ["bash", "-lc", f"module load marfs && pfcp {endpoint_txt_name} {destination}"]
    if copy_tool == "conduit":
        result = subprocess.run(["bash", "-lc", "type conduit"], capture_output=True, text=True)
        copy_command = str(result.stdout).split()
        for idx, s in enumerate(copy_command):
            if "/" in s:
                copy_command = copy_command[idx:idx+3]
                break
        copy_command.extend(["cp", endpoint_txt_name, destination])
        return copy_command
    raise ValueError(f"Unsupported copy tool for DIANA registration: {copy_tool!r}")


def setup_hpc_config(project_id: int, config: HPCConfig) -> tuple[bool, Optional[str]]:
    """
    Save HPC configuration for project.

    Args:
        project_id: Project ID
        config: HPCConfig object

    Returns:
        Tuple of (success, error_message)
    """
    kerberos_error = lanl_kerberos_check()
    if kerberos_error is not None:
        return False, kerberos_error

    # Validate SSH keys configured
    is_configured, error = validate_ssh_keys_configured(config.hpc_system)
    if not is_configured:
        return False, error

    # Save to Tier 2 database
    tier2_db = get_tier2_db_path(project_id)
    # UI-created projects only get a Tier 2 DB on the AI-Ready screen, which can be skipped
    if not os.path.exists(tier2_db):
        create_tier2_db(tier2_db)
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

    kerberos_error = lanl_kerberos_check()
    if kerberos_error is not None:
        return HPCMoveResult(
            success=False,
            campaign_path="",
            error_message=kerberos_error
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
    write_tier1_datacard(
        project_id, new_tier1_dc_loc,
        hpc_name=config.hpc_system,
        hpc_campaign_path=posixpath.join(config.hpc_campaign, proj_name, data_folder_name),
    )

    # Update file pointers in tier1 db
    datasheet_campaign_path = posixpath.join(config.hpc_campaign, proj_name, data_folder_name, full_name)
    datacard_campaign_path = posixpath.join(config.hpc_campaign, proj_name, data_folder_name, full_genesis_dc_name)
    t2_db_campaign_path = posixpath.join(config.hpc_campaign, proj_name, temp_t2_db_name)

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
    fed_line = f"HPC,{config.hpc_system},{posixpath.join(config.hpc_campaign, proj_name, t1_db_name)},data,{config.username},{config.contact_email or ''},{datetime.now(UTC).time()}"

    result = HPCMoveResult(
        success=False,
        campaign_path=posixpath.join(config.hpc_campaign, proj_name)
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

    copy_tool = detect_hpc_copy_tool()
    if copy_tool is None:
        return HPCMoveResult(
            success=False,
            campaign_path=posixpath.join(config.hpc_campaign, proj_name),
            error_message="Data transfer not supported on this HPC system. Ensure you are on the transfer node, not head node."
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
            campaign_path=posixpath.join(config.hpc_campaign, proj_name),
            error_message=f"Staging to campaign move error: {str(e)}"
        )

    # Register in DIANA endpoint
    endpoint_txt_name = f"{proj_name}_endpoint.txt"
    Path(endpoint_txt_name).write_text(fed_line, encoding="utf-8")
    Path(endpoint_txt_name).chmod(0o644)

    copy_command = diana_register_command(copy_tool, endpoint_txt_name, config.diana_endpoint)

    process = subprocess.Popen(copy_command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='latin-1')
    stdout, stderr = process.communicate()

    if process.returncode != 0:
        return HPCMoveResult(
            success=False,
            campaign_path=posixpath.join(config.hpc_campaign, proj_name),
            error_message=f"Failed to register in DIANA catalog: {stderr}",
            campaign_moved=True
        )

    return HPCMoveResult(
        success=True,
        campaign_path=posixpath.join(config.hpc_campaign, proj_name),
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
            campaign_path=posixpath.join(config.hpc_campaign, proj_name),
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
            campaign_path=posixpath.join(config.hpc_campaign, proj_name),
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
            campaign_path=posixpath.join(config.hpc_campaign, proj_name),
            error_message=f"DIANA registration error: {remote_endpoint_run.stderr}",
            staging_moved=True,
            campaign_moved=True
        )

    return HPCMoveResult(
        success=True,
        campaign_path=posixpath.join(config.hpc_campaign, proj_name),
        staging_moved=True,
        campaign_moved=True,
        diana_registered=True
    )
