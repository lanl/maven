"""
Configuration management for MAVEN.

Handles maven_dir, API keys, and environment setup.
No Streamlit dependencies.
"""

import os
from pathlib import Path
from typing import Optional

from ursa.agents.chat_agent import ChatAgent

try:
    from ursa.util.http import inject_truststore_into_ssl
    inject_truststore_into_ssl()
except ImportError:
    raise ImportError("Ensure you have ursa-ai>=0.15.8 downloaded from pypi")

from langchain.chat_models import init_chat_model


CONFIG_DIR = Path.home() / ".maven_config"
CONFIG_FILE = CONFIG_DIR / "files_location.txt"
API_KEYS_FILE = CONFIG_DIR / "ai_api_keys.txt"
MAVEN_FOLDER = "maven_files"

TEMP = 0.2  # LLM temperature


def get_maven_dir() -> Optional[Path]:
    """
    Get configured MAVEN directory from config file.

    Returns:
        Path to MAVEN directory or None if not configured or invalid
    """
    if not CONFIG_FILE.exists():
        return None

    path_str = CONFIG_FILE.read_text(encoding="utf-8").strip()
    if not path_str:
        return None

    path = Path(path_str).expanduser()

    if not path.is_dir() or not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        return None

    return path


def save_maven_dir(path_str: str) -> tuple[bool, Optional[str]]:
    """
    Save MAVEN directory to config file.

    Args:
        path_str: Path to MAVEN directory

    Returns:
        Tuple of (success, error_message)
    """
    path = Path(path_str).expanduser()

    if not path.is_dir():
        return False, "That path is not a valid directory or does not exist."

    if not path.is_absolute():
        return False, "Please provide an absolute directory path."

    if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        return False, "You do not have read/write/access permission for that directory."

    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(str(path), encoding="utf-8")
    return True, None


def load_env_keys() -> bool:
    """
    Load AI API keys from config file into environment variables.

    Returns:
        True if all required keys loaded successfully, False otherwise
    
    Sets: AI_API_KEY, AI_API_URL, AI_MODEL, AI_MODEL_MAX_TOKENS
    """
    if not API_KEYS_FILE.exists():
        return False
        
    with open(API_KEYS_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                os.environ[key.strip()] = value.strip()
                
    # Validate all required keys are present
    required_keys = ["AI_API_KEY", "AI_API_URL", "AI_MODEL", "AI_MODEL_MAX_TOKENS"]
    return all(os.environ.get(key) for key in required_keys) 


def save_api_keys(api_key: str, base_url: str, model: str = "gpt-4", max_tokens: int = 4096) -> None:
    """
    Save AI API configuration to file.

    Args:
        api_key: API key for LLM provider
        base_url: Base URL for API endpoint
        model: Model identifier
        max_tokens: Maximum tokens for model
    """
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)

    with open(API_KEYS_FILE, "w", encoding="utf-8") as f:
        f.write(f"AI_API_KEY={api_key}\n")
        f.write(f"AI_API_URL={base_url}\n")
        f.write(f"AI_MODEL={model}\n")
        f.write(f"AI_MODEL_MAX_TOKENS={max_tokens}\n")


def configure_chat_agent() -> ChatAgent:
    """
    Configure URSA ChatAgent with LLM and workspace.

    Returns:
        Configured ChatAgent instance

    Raises:
        ValueError: If maven_dir not configured or env vars missing
    """
    maven_dir = get_maven_dir()
    if maven_dir is None:
        raise ValueError("MAVEN directory not configured. Run 'maven init' first.")

    # Load API keys from config
    load_env_keys()

    # Validate required env vars
    required_vars = ["AI_API_KEY", "AI_API_URL", "AI_MODEL"]
    missing = [var for var in required_vars if not os.getenv(var)]
    if missing:
        raise ValueError(f"Missing environment variables: {', '.join(missing)}. Run 'maven init' first.")

    # Configure model
    llm = init_chat_model(
        model=os.getenv("AI_MODEL"),
        base_url=os.getenv("AI_API_URL"),
        api_key=os.getenv("AI_API_KEY"),
        temperature=TEMP,
        max_tokens=os.getenv("AI_MODEL_MAX_TOKENS")
    )

    # Setup workspace and thread for conversation persistence
    workspace = maven_dir / "ursa_workspace"
    workspace.mkdir(parents=True, exist_ok=True)

    # Create ChatAgent with conversation state
    chat_agent = ChatAgent(llm=llm, workspace=workspace, autosave_metrics=False)
    return chat_agent


def is_configured() -> tuple[bool, Optional[str]]:
    """
    Check if MAVEN is fully configured.

    Returns:
        Tuple of (is_configured, error_message)
    """
    maven_dir = get_maven_dir()
    if maven_dir is None:
        return False, "MAVEN directory not configured"

    load_env_keys()

    required_vars = ["AI_API_KEY", "AI_API_URL", "AI_MODEL"]
    missing = [var for var in required_vars if not os.getenv(var)]
    if missing:
        return False, f"Missing API configuration: {', '.join(missing)}"

    return True, None
