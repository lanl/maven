"""
Validation utilities for MAVEN.

ROSY validation, path checks, schema validation.
No Streamlit dependencies.
"""

from pathlib import Path
from typing import Optional
import requests
import urllib3
import pandas as pd

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def validate_rosy(rosy_id: str, rosy_z_num: int, base_url: str, verify_ssl: bool = False) -> tuple[bool, Optional[str]]:
    """
    Validate ROSY ID against ROSY API.

    Args:
        rosy_id: ROSY ID to validate
        rosy_z_num: ROSY Z number
        base_url: ROSY API base URL
        verify_ssl: Whether to verify SSL certificates

    Returns:
        Tuple of (is_valid, error_message)
    """
    try:
        response = requests.get(
            f"{base_url}/api/dataset/{rosy_id}",
            verify=verify_ssl,
            timeout=10
        )

        if response.status_code == 404:
            return False, "ROSY ID not found"

        if response.status_code != 200:
            return False, f"ROSY API error: {response.status_code}"

        data = response.json()

        # Check if reviewed
        if not data.get("reviewed"):
            return False, "ROSY ID not reviewed yet"

        # Check Z number match
        if data.get("z_number") != rosy_z_num:
            return False, f"Z number mismatch (expected {rosy_z_num}, got {data.get('z_number')})"

        return True, None

    except requests.exceptions.ConnectionError:
        return False, f"Cannot connect to {base_url}. Ensure you are on an approved network."
    except requests.exceptions.Timeout:
        return False, f"Timeout connecting to {base_url}"
    except Exception as e:
        return False, f"Validation error: {str(e)}"


def validate_hpc_paths(
    hpc_system: str,
    username: str,
    staging_path: str,
    campaign_path: str,
    diana_endpoint: str,
    using_ssh: str = "openssh"
) -> tuple[bool, Optional[str]]:
    """
    Validate HPC paths are accessible via SSH.

    Requires SSH key-based authentication configured in ~/.ssh/config.

    Args:
        hpc_system: HPC system name (must match ~/.ssh/config Host)
        username: HPC username
        staging_path: Staging directory path
        campaign_path: Campaign directory path
        diana_endpoint: DIANA catalog endpoint path
        using_ssh: "openssh" or "putty"

    Returns:
        Tuple of (all_valid, error_message)
    """
    import subprocess
    import shlex

    # Check SSH config exists
    ssh_config = Path.home() / ".ssh" / "config"
    if not ssh_config.exists():
        return False, "SSH config not found at ~/.ssh/config. See docs/SSH_SETUP.md"

    # Test SSH connection
    if using_ssh.lower() == "putty":
        cmd = ["plink", "-load", hpc_system, "echo test"]
    else:
        cmd = ["ssh", f"{username}@{hpc_system}", "echo test"]

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)

    if result.returncode != 0:
        return False, f"SSH connection failed. Check ~/.ssh/config for Host '{hpc_system}'"

    # Validate paths
    for path_name, path in [("staging", staging_path), ("campaign", campaign_path), ("endpoint", diana_endpoint)]:
        if using_ssh.lower() == "putty":
            cmd = ["plink", "-load", hpc_system, f'cd "{path}" && pwd']
        else:
            cmd = ["ssh", f"{username}@{hpc_system}", f'cd "{path}" && pwd']

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)

        if result.returncode != 0:
            return False, f"{path_name.capitalize()} directory does not exist or is not accessible: {path}"

    return True, None


def validate_ssh_keys_configured(hpc_system: str) -> tuple[bool, Optional[str]]:
    """
    Check if SSH keys are configured for HPC system.

    Args:
        hpc_system: HPC system name

    Returns:
        Tuple of (is_configured, error_message)
    """
    ssh_config = Path.home() / ".ssh" / "config"

    if not ssh_config.exists():
        return False, "SSH config not found at ~/.ssh/config. See docs/SSH_SETUP.md for setup instructions."

    # Read config and check for Host entry
    config_text = ssh_config.read_text()
    if f"Host {hpc_system}" not in config_text:
        return False, f"Host '{hpc_system}' not found in ~/.ssh/config. See docs/SSH_SETUP.md"

    # TODO: Could parse config and verify IdentityFile is set
    return True, None


def is_v1_2_database(datasheet_df: pd.DataFrame) -> bool:
    """
    Detect if a datasheet database uses Genesis DC v1.2 schema.

    Checks for v1.2-specific fields that don't exist in v2.0.

    Args:
        datasheet_df: Datasheet DataFrame

    Returns:
        True if v1.2 schema detected, False otherwise
    """
    # v1.2-specific fields that were removed or renamed in v2.0
    v1_2_indicators = [
        "westBoundLongitude",
        "eastBoundLongitude",
        "northBoundLatitude",
        "southBoundLatitude",
        "_repository",  # Removed in v2.0
    ]

    columns = set(datasheet_df.columns)

    # If any v1.2 indicator is present, it's a v1.2 database
    for indicator in v1_2_indicators:
        if indicator in columns:
            return True

    return False


def requires_v2_migration(project_id: str, tier1_db_path: str) -> tuple[bool, Optional[str]]:
    """
    Check if a project requires migration from v1.2 to v2.0.

    Args:
        project_id: Project ID
        tier1_db_path: Path to tier 1 database

    Returns:
        Tuple of (needs_migration, reason_message)
    """
    from maven.core.config import DATASHEET_TABLE
    from maven.core.database import get_db

    if not Path(tier1_db_path).exists():
        return False, None  # No database to migrate

    try:
        store = get_db(tier1_db_path)
        datasheet_df = store.query(DATASHEET_TABLE)

        if is_v1_2_database(datasheet_df):
            return True, "Project uses Genesis DC v1.2 schema. Run 'maven tier1 extract' to migrate to v2.0"

        return False, None

    except Exception as e:
        return False, f"Could not check schema version: {str(e)}"


def validate_dropdown_value(value: any, valid_options: list[str], field_type: str) -> str:
    """
    Validate dropdown field value against valid options.

    Handles None, empty lists, invalid values by converting to empty string.

    Args:
        value: Value from model output
        valid_options: List of valid option strings
        field_type: Field type (e.g., "dropdown", "radio")

    Returns:
        Validated value (empty string if invalid)
    """
    # Handle None
    if value is None:
        return ""

    # Handle empty list
    if isinstance(value, list):
        if len(value) == 0:
            return ""
        # If list with items, take first item
        value = value[0] if len(value) > 0 else ""

    # Convert to string
    value_str = str(value).strip() if value else ""

    # If no valid options provided, return value as-is
    if not valid_options:
        return value_str

    # Check if value is in valid options
    if value_str in valid_options:
        return value_str

    # Value not in valid options - return empty string
    return ""


def validate_model_output(output: dict[str, any], field_schema: dict[str, dict]) -> dict[str, any]:
    """
    Validate model output against field schema.

    Handles None values, invalid dropdown values, type mismatches.

    Args:
        output: Raw model output dictionary
        field_schema: Field schema with type, options, visible, required info

    Returns:
        Validated output dictionary with sanitized values
    """
    validated = {}

    for field_path, value in output.items():
        # Get field metadata from schema
        field_meta = field_schema.get(field_path, {})
        field_type = field_meta.get("type", "string")
        field_visible = field_meta.get("visible", True)
        field_options = field_meta.get("options", None)

        # Handle None values - convert to empty string
        if value is None:
            validated[field_path] = ""
            continue

        # Validate dropdown/radio fields (only if visible)
        if field_type in ["dropdown", "radio"] and field_visible and field_options:
            validated[field_path] = validate_dropdown_value(value, field_options, field_type)
        else:
            # For other field types, convert None to empty string, keep value otherwise
            validated[field_path] = value if value is not None else ""

    # Add any fields from schema that weren't in output (set to empty string)
    for field_path in field_schema:
        if field_path not in validated:
            validated[field_path] = ""

    return validated
