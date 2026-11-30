"""
MCP Server for MAVEN.

Exposes MAVEN operations as MCP tools for agent workflows.
Runs via stdio protocol (per-request invocation).
"""

import json
import sys
from typing import Any

from mcp.server import Server
from mcp.types import Tool, TextContent

from maven.core import config, database, autofill, file_parsers, tier1_extraction, hpc_operations
from maven.core.models import HPCConfig


# Initialize MCP server
app = Server("maven")


# ============================================================================
# Tool Definitions
# ============================================================================

TOOLS = [
    Tool(
        name="maven_create_project",
        description="Create a new MAVEN project with metadata collection",
        inputSchema={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short project title"},
                "long_title": {"type": "string", "description": "Long descriptive title"},
                "description": {"type": "string", "description": "Project description"},
                "context_files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of file paths for context"
                }
            },
            "required": ["title", "long_title", "description"]
        }
    ),
    Tool(
        name="maven_run_autofill",
        description="Run URSA AI autofill for metadata fields (non-interactive mode)",
        inputSchema={
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Project ID"},
                "context_files": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional additional context files"
                }
            },
            "required": ["project_id"]
        }
    ),
    Tool(
        name="maven_get_datasheet",
        description="Get datasheet data for a project",
        inputSchema={
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Project ID"},
                "field": {"type": "string", "description": "Optional specific field to retrieve"}
            },
            "required": ["project_id"]
        }
    ),
    Tool(
        name="maven_update_datasheet",
        description="Update datasheet fields for a project",
        inputSchema={
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Project ID"},
                "updates": {
                    "type": "object",
                    "description": "Dictionary of field_name: value updates"
                }
            },
            "required": ["project_id", "updates"]
        }
    ),
    Tool(
        name="maven_extract_tier1",
        description="Extract Tier 1 Genesis DC metadata from datasheet",
        inputSchema={
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Project ID"}
            },
            "required": ["project_id"]
        }
    ),
    Tool(
        name="maven_get_tier1_metadata",
        description="Get existing Tier 1 metadata",
        inputSchema={
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Project ID"},
                "format": {
                    "type": "string",
                    "enum": ["yaml", "markdown"],
                    "description": "Output format",
                    "default": "yaml"
                }
            },
            "required": ["project_id"]
        }
    ),
    Tool(
        name="maven_setup_hpc",
        description="Configure HPC settings for data movement (requires SSH keys configured)",
        inputSchema={
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Project ID"},
                "hpc_config": {
                    "type": "object",
                    "properties": {
                        "hpc_system": {"type": "string", "description": "HPC system name (must match ~/.ssh/config Host)"},
                        "username": {"type": "string", "description": "HPC username"},
                        "hpc_staging": {"type": "string", "description": "Staging directory path"},
                        "hpc_campaign": {"type": "string", "description": "Campaign directory path"},
                        "diana_endpoint": {"type": "string", "description": "DIANA catalog endpoint path"},
                        "local_data_path": {"type": "string", "description": "Local data path", "default": "n/a"},
                        "user_group": {"type": "string", "description": "Optional HPC user group"},
                        "access_permissions": {"type": "string", "description": "Optional access permissions code"},
                        "contact_email": {"type": "string", "description": "Optional contact email"}
                    },
                    "required": ["hpc_system", "username", "hpc_staging", "hpc_campaign", "diana_endpoint"]
                }
            },
            "required": ["project_id", "hpc_config"]
        }
    ),
    Tool(
        name="maven_move_to_hpc",
        description="Move data to HPC campaign directory (requires SSH keys, non-interactive)",
        inputSchema={
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Project ID"},
                "skip_index": {
                    "type": "boolean",
                    "description": "Skip re-indexing data (faster if unchanged)",
                    "default": False
                }
            },
            "required": ["project_id"]
        }
    ),
    Tool(
        name="maven_get_project_status",
        description="Get project status and completion information",
        inputSchema={
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "Project ID"}
            },
            "required": ["project_id"]
        }
    ),
    Tool(
        name="maven_list_projects",
        description="List all MAVEN projects",
        inputSchema={
            "type": "object",
            "properties": {}
        }
    ),
]


@app.list_tools()
async def list_tools() -> list[Tool]:
    """List available MCP tools."""
    return TOOLS


# ============================================================================
# Tool Implementations
# ============================================================================

@app.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
    """Handle tool calls."""
    try:
        # Check configuration for all tools except list_projects
        if name != "maven_list_projects":
            is_configured, error = config.is_configured()
            if not is_configured:
                return [TextContent(type="text", text=f"Error: {error}. Run 'maven init' first.")]

        # Route to appropriate handler
        if name == "maven_create_project":
            return await _create_project(arguments)
        elif name == "maven_run_autofill":
            return await _run_autofill(arguments)
        elif name == "maven_get_datasheet":
            return await _get_datasheet(arguments)
        elif name == "maven_update_datasheet":
            return await _update_datasheet(arguments)
        elif name == "maven_extract_tier1":
            return await _extract_tier1(arguments)
        elif name == "maven_get_tier1_metadata":
            return await _get_tier1_metadata(arguments)
        elif name == "maven_setup_hpc":
            return await _setup_hpc(arguments)
        elif name == "maven_move_to_hpc":
            return await _move_to_hpc(arguments)
        elif name == "maven_get_project_status":
            return await _get_project_status(arguments)
        elif name == "maven_list_projects":
            return await _list_projects(arguments)
        else:
            return [TextContent(type="text", text=f"Unknown tool: {name}")]

    except Exception as e:
        return [TextContent(type="text", text=f"Error: {str(e)}")]


async def _create_project(args: dict[str, Any]) -> list[TextContent]:
    """Create new project."""
    from maven.app import SECTIONS

    # Parse context files if provided
    context_text = ""
    if args.get("context_files"):
        context_text, warnings = file_parsers.parse_context_files(args["context_files"])

    # Create project
    project_id = database.create_project(
        short_title=args["title"],
        long_title=args["long_title"],
        description=args["description"],
        sections=SECTIONS,
        context_text=context_text
    )

    result = {
        "project_id": project_id,
        "title": args["title"],
        "long_title": args["long_title"],
        "status": "created"
    }

    return [TextContent(type="text", text=json.dumps(result, indent=2))]


async def _run_autofill(args: dict[str, Any]) -> list[TextContent]:
    """Run autofill (non-interactive)."""
    from maven.app import SECTIONS

    project_id = args["project_id"]

    # Add context files if provided
    if args.get("context_files"):
        context_text, _ = file_parsers.parse_context_files(args["context_files"])
        existing = database.get_datasheet(project_id, df_return=False)
        existing_context = existing.get('context_files_text', '')
        combined = existing_context + "\n\n" + context_text if existing_context else context_text
        database.update_datasheet(project_id, {'context_files_text': combined})

    # Run autofill in non-interactive mode
    result = autofill.run_initial_autofill(project_id, SECTIONS, interactive=False)

    response = {
        "project_id": project_id,
        "status": result.status,
        "confidence_summary": result.confidence_summary,
        "message": "Autofill complete (non-interactive mode, no clarifications)"
    }

    return [TextContent(type="text", text=json.dumps(response, indent=2))]


async def _get_datasheet(args: dict[str, Any]) -> list[TextContent]:
    """Get datasheet data."""
    data = database.get_datasheet(args["project_id"], df_return=False)

    if args.get("field"):
        field = args["field"]
        if field in data:
            result = {args["field"]: data[field]}
        else:
            return [TextContent(type="text", text=f"Error: Field '{field}' not found")]
    else:
        result = data

    return [TextContent(type="text", text=json.dumps(result, indent=2))]


async def _update_datasheet(args: dict[str, Any]) -> list[TextContent]:
    """Update datasheet fields."""
    database.update_datasheet(args["project_id"], args["updates"])

    result = {
        "project_id": args["project_id"],
        "updated_fields": len(args["updates"]),
        "status": "success"
    }

    return [TextContent(type="text", text=json.dumps(result, indent=2))]


async def _extract_tier1(args: dict[str, Any]) -> list[TextContent]:
    """Extract Tier 1 metadata."""
    result = tier1_extraction.extract_tier1_metadata(args["project_id"])

    response = {
        "project_id": args["project_id"],
        "tables_created": len(result.tables),
        "status": "complete",
        "message": "Tier 1 Genesis DC metadata extracted"
    }

    return [TextContent(type="text", text=json.dumps(response, indent=2))]


async def _get_tier1_metadata(args: dict[str, Any]) -> list[TextContent]:
    """Get Tier 1 metadata."""
    format = args.get("format", "yaml")
    content = tier1_extraction.get_tier1_metadata(args["project_id"], format)

    if format == "yaml":
        import yaml
        text = yaml.dump(content, default_flow_style=False)
    else:
        text = content

    return [TextContent(type="text", text=text)]


async def _setup_hpc(args: dict[str, Any]) -> list[TextContent]:
    """Setup HPC configuration."""
    hpc_config = HPCConfig(**args["hpc_config"])

    success, error = hpc_operations.setup_hpc_config(args["project_id"], hpc_config)

    if not success:
        return [TextContent(type="text", text=f"Error: {error}")]

    result = {
        "project_id": args["project_id"],
        "hpc_system": hpc_config.hpc_system,
        "status": "configured"
    }

    return [TextContent(type="text", text=json.dumps(result, indent=2))]


async def _move_to_hpc(args: dict[str, Any]) -> list[TextContent]:
    """Move data to HPC."""
    result = hpc_operations.move_to_hpc(
        project_id=args["project_id"],
        non_interactive=True,  # Always non-interactive for MCP
        skip_index=args.get("skip_index", False)
    )

    if not result.success:
        return [TextContent(type="text", text=f"Error: {result.error_message}")]

    response = {
        "project_id": args["project_id"],
        "success": result.success,
        "campaign_path": result.campaign_path,
        "staging_moved": result.staging_moved,
        "campaign_moved": result.campaign_moved,
        "diana_registered": result.diana_registered
    }

    return [TextContent(type="text", text=json.dumps(response, indent=2))]


async def _get_project_status(args: dict[str, Any]) -> list[TextContent]:
    """Get project status."""
    info = database.get_project_info(args["project_id"])

    result = {
        "project_id": info.project_id,
        "short_title": info.short_title,
        "long_title": info.long_title,
        "tier1_complete": info.tier1_complete,
        "tier2_complete": info.tier2_complete,
        "has_moved": info.has_moved != "no",
        "campaign_path": info.has_moved if info.has_moved != "no" else None
    }

    return [TextContent(type="text", text=json.dumps(result, indent=2))]


async def _list_projects(args: dict[str, Any]) -> list[TextContent]:
    """List all projects."""
    projects_df = database.list_projects()

    if projects_df.empty:
        result = {"projects": [], "count": 0}
    else:
        projects = projects_df.to_dict('records')
        result = {"projects": projects, "count": len(projects)}

    return [TextContent(type="text", text=json.dumps(result, indent=2))]


# ============================================================================
# Server Entry Point
# ============================================================================

def main():
    """Run MCP server via stdio."""
    import asyncio
    from mcp.server.stdio import stdio_server

    async def run():
        async with stdio_server() as (read_stream, write_stream):
            await app.run(
                read_stream,
                write_stream,
                app.create_initialization_options()
            )

    asyncio.run(run())


if __name__ == "__main__":
    main()
