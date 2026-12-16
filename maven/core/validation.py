"""
Validation utilities for MAVEN.

ROSY validation, path checks, schema validation.
No Streamlit dependencies.
"""

from pathlib import Path
from typing import Any, Optional
import requests
import urllib3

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


def validate_model_output(output: Any, field_schema: dict[str, dict]) -> dict[str, Any]:
    """
    Check raw Tier 1 model output has exactly the breakdown's leaf keys.

    Same checks as origin/main app.generate_tier1_yaml (st.error/st.stop -> ValueError).
    Value cleanup (lists, dropdowns, breakdown defaults) is done afterwards by
    tier1_extraction.complete_preset_datacard_values.

    Args:
        output: Raw model output
        field_schema: Flattened breakdown, dot-path -> leaf field dict
            (database.flattened_tier1_fields)

    Returns:
        output, unchanged
    """
    if output is None or output == {}:
        raise ValueError("The AI model returned an empty response. "
                         "Try a different model or verify your API key and connection.")
    if not isinstance(output, dict):
        raise ValueError("Unexpected response from AI model. "
                         "Try a different model or verify your API key and connection.")
    if output.keys() != field_schema.keys():
        missing = sorted(set(field_schema) - set(output))
        unknown = sorted(set(output) - set(field_schema))
        raise ValueError(f"AI model returned incomplete output for datacard "
                         f"({len(missing)} missing keys: {missing}; {len(unknown)} unknown keys: {unknown}). "
                         f"Re-run Tier 1 extraction or select a different model.")
    return output
