# MAVEN CLI and MCP Guide

## Overview

MAVEN now supports three interaction modes:
1. **Streamlit UI** - Interactive web interface (original)
2. **CLI** - Command-line interface for scripting and automation
3. **MCP** - Model Context Protocol server for agent workflows

All modes share a common core library (`maven/core/`) with no UI dependencies.

## Installation

```bash
pip install -e .
```

New dependencies:
- `pydantic>=2.0` - Data validation
- `click>=8.1` - CLI framework
- `mcp>=1.0` - MCP server
- `pytest>=8.0` - Testing

## Usage

### 1. Streamlit UI (Default)

```bash
maven
```

Opens web interface at `localhost:8505` (original behavior)

### 2. CLI Commands

#### Initialize MAVEN

```bash
maven init \
  --maven-dir /path/to/maven_files \
  --api-key your-api-key \
  --base-url https://api.openai.com/v1 \
  --model gpt-4
```

#### Project Management

```bash
# Create project
maven project create \
  --title "Dataset X" \
  --long-title "X-ray Crystallography Dataset" \
  --description "High-resolution protein structures" \
  --context-file /path/to/paper.pdf \
  --context-file /path/to/methods.docx

# List projects
maven project list
maven project list --format json

# Get project status
maven project status 1

# Delete project
maven project delete 1
```

#### Autofill Operations

```bash
# Run autofill (non-interactive - skips clarifications)
maven autofill run 1 --non-interactive

# Add additional context
maven autofill run 1 --non-interactive --context-file /path/to/extra.pdf

# Provide clarifications (for interactive mode)
maven autofill clarify 1 \
  --answer "Q1:Answer here" \
  --answer "Q2:Another answer"

# Or use JSON file
maven autofill clarify 1 --answers-file answers.json
```

**answers.json example:**
```json
{
  "What is the primary data modality?": "X-ray diffraction",
  "What is the temporal resolution?": "Static structures"
}
```

#### Datasheet Operations

```bash
# Get datasheet as JSON
maven datasheet get 1
maven datasheet get 1 --format yaml

# Get specific field
maven datasheet get 1 --field s1.1

# Update fields
maven datasheet update 1 --field s1.1="New value" --field s1.2="Another value"

# Batch update from JSON
maven datasheet update 1 --batch updates.json
```

**updates.json example:**
```json
{
  "s1.1": "Dataset title",
  "s1.2": "Dataset description",
  "s2.1": "Primary purpose"
}
```

#### Tier 1 Metadata

```bash
# Extract Tier 1 Genesis DC metadata
maven tier1 extract 1

# Get existing Tier 1 metadata
maven tier1 get 1 --format yaml
```

#### HPC Operations

**Prerequisites:** SSH keys must be configured (see `docs/SSH_SETUP.md`)

```bash
# Configure HPC settings
maven hpc setup 1 \
  --hpc-system my-hpc \
  --username cwj \
  --staging /staging/path \
  --campaign /campaign/path \
  --endpoint /diana/endpoint \
  --local-data /path/to/local/data \
  --user-group mygroup \
  --permissions 755 \
  --contact-email cwj@lanl.gov

# Or use config file
maven hpc setup 1 --config-file hpc_config.json

# Move data to HPC (non-interactive)
maven hpc move 1 --non-interactive

# Skip re-indexing if data unchanged
maven hpc move 1 --non-interactive --skip-index
```

**hpc_config.json example:**
```json
{
  "hpc_system": "my-hpc",
  "username": "cwj",
  "hpc_staging": "/turquoise/users/cwj/staging",
  "hpc_campaign": "/turquoise/campaign/datasets",
  "diana_endpoint": "/turquoise/diana/catalog",
  "local_data_path": "/Users/cwj/data/xray_structures",
  "user_group": "xray-team",
  "access_permissions": "755",
  "contact_email": "cwj@lanl.gov"
}
```

### 3. MCP Server

#### Start Server (Stdio Mode)

```bash
maven mcp-server
```

Server runs stdio protocol for per-request invocation by MCP clients.

#### Configure Claude Desktop

Create or edit `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "maven": {
      "command": "maven",
      "args": ["mcp-server"],
      "env": {
        "MAVEN_DIR": "/Users/cwj/maven_files",
        "AI_API_KEY": "sk-...",
        "AI_API_URL": "https://api.openai.com/v1",
        "AI_MODEL": "gpt-4",
        "AI_MODEL_MAX_TOKENS": "4096"
      }
    }
  }
}
```

Restart Claude Desktop to load the MCP server.

#### Available MCP Tools

1. **maven_create_project** - Create new project
2. **maven_run_autofill** - Run autofill (non-interactive)
3. **maven_get_datasheet** - Get datasheet data
4. **maven_update_datasheet** - Update datasheet fields
5. **maven_extract_tier1** - Extract Tier 1 metadata
6. **maven_get_tier1_metadata** - Get Tier 1 metadata
7. **maven_setup_hpc** - Configure HPC settings
8. **maven_move_to_hpc** - Move data to HPC
9. **maven_get_project_status** - Get project status
10. **maven_list_projects** - List all projects

#### Example Agent Workflow

Ask Claude in Desktop:

```
Use MAVEN to create a project for my X-ray crystallography dataset.
The dataset is described in /path/to/paper.pdf.
After creating the project, run autofill and extract Tier 1 metadata.
Then move the data to HPC using the configuration in hpc_config.json.
```

Claude will:
1. Call `maven_create_project`
2. Call `maven_run_autofill` (skips clarifications)
3. Call `maven_extract_tier1`
4. Call `maven_setup_hpc` (reads config)
5. Call `maven_move_to_hpc` (requires SSH keys)
6. Report final status

## SSH Key Setup (Required for HPC Operations)

See `docs/SSH_SETUP.md` for detailed setup instructions.

**Quick setup:**

```bash
# Generate key
ssh-keygen -t ed25519 -C "cwj@lanl.gov"

# Copy to HPC
ssh-copy-id cwj@hpc-hostname

# Configure ~/.ssh/config
cat >> ~/.ssh/config <<EOF
Host my-hpc
    HostName actual.hostname.gov
    User cwj
    IdentityFile ~/.ssh/id_ed25519
EOF

# Test
ssh my-hpc "echo 'SSH keys working'"
```

**Important:** CLI and MCP modes require passwordless SSH. Operations fail immediately if SSH keys are not configured.

## Non-Interactive Mode

### CLI

All CLI commands support `--non-interactive` flag:
- **Autofill**: Skips followup clarifications (accepts initial results)
- **HPC move**: Fails if password prompts needed (requires SSH keys)

### MCP

All MCP tools run in non-interactive mode by default:
- No password prompts
- No clarification rounds
- No HITL dialogs
- Fast, deterministic execution

**Quality tradeoff:**
- Interactive mode: Higher quality metadata (2-3 clarification rounds)
- Non-interactive mode: Faster (1 URSA call), may have lower confidence

## Architecture

### Core Library (`maven/core/`)

Pure Python business logic with no UI dependencies:

```
maven/core/
├── __init__.py
├── config.py           # Configuration management
├── database.py         # DSI operations
├── autofill.py         # URSA autofill orchestration
├── file_parsers.py     # PDF/DOCX/PPTX extraction
├── tier1_extraction.py # Genesis DC YAML/MD generation
├── hpc_operations.py   # DSI Sync, remote moves
├── validation.py       # ROSY, path checks
└── models.py           # Pydantic data models
```

All functions accept `interactive: bool` parameter:
- `interactive=True` → UI mode (review screens, clarifications)
- `interactive=False` → CLI/MCP mode (skip all HITL)

### Entry Points

- `maven` → Streamlit UI (if no args)
- `maven <command>` → CLI commands
- `maven mcp-server` → MCP server (stdio)

## Error Handling

### CLI

Errors exit with non-zero status codes:

```bash
maven project create --title "Test" || echo "Failed: $?"
```

### MCP

Errors returned as text content with "Error:" prefix:

```json
{
  "type": "text",
  "text": "Error: SSH keys not configured. See docs/SSH_SETUP.md"
}
```

## Debugging

### CLI Verbose Mode

```bash
# Set environment variable for verbose output
DEBUG=1 maven autofill run 1 --non-interactive
```

### MCP Server Logs

MCP server logs to stderr (visible in Claude Desktop console):

```bash
# Test MCP server manually
echo '{"jsonrpc":"2.0","method":"tools/list","id":1}' | maven mcp-server
```

### Check Configuration

```bash
# Verify MAVEN is configured
ls ~/.maven_config/
cat ~/.maven_config/files_location.txt
cat ~/.maven_config/ai_api_keys.txt

# Verify SSH keys
ssh-add -l
cat ~/.ssh/config
```

## Troubleshooting

### "MAVEN directory not configured"

```bash
maven init --maven-dir /path/to/maven_files --api-key ... --base-url ...
```

### "SSH keys not configured"

See `docs/SSH_SETUP.md` for complete setup guide.

Quick fix:
```bash
ssh-copy-id username@hpc-hostname
```

### "Project not found"

```bash
maven project list  # Check project IDs
```

### "Module 'mcp' not found"

```bash
pip install mcp>=1.0
```

### Streamlit UI still works?

Yes! Original UI is unchanged:
```bash
maven  # (no arguments)
```

## Examples

### Batch Processing

```bash
#!/bin/bash
# Process multiple datasets

for dataset in dataset1 dataset2 dataset3; do
  # Create project
  id=$(maven project create \
    --title "$dataset" \
    --long-title "Analysis of $dataset" \
    --description "Automated processing" \
    --format json | jq -r '.project_id')
  
  # Run autofill
  maven autofill run $id --non-interactive
  
  # Extract Tier 1
  maven tier1 extract $id
  
  echo "Processed $dataset (ID: $id)"
done
```

### Programmatic Access (Python)

```python
from maven.core import database, autofill, tier1_extraction
from maven.app import SECTIONS

# Create project
project_id = database.create_project(
    short_title="Dataset X",
    long_title="X-ray Dataset",
    description="...",
    sections=SECTIONS
)

# Run autofill (non-interactive)
result = autofill.run_initial_autofill(
    project_id,
    SECTIONS,
    interactive=False
)

# Extract Tier 1
tier1_result = tier1_extraction.extract_tier1_metadata(project_id)

print(f"Project {project_id} complete")
```

## Migration Notes

### For Existing Users

- **UI unchanged**: `maven` still launches Streamlit UI
- **Databases compatible**: CLI/MCP use same `.db` files
- **No data migration needed**: Existing projects work with CLI/MCP

### For Developers

- **Import from `maven.core`**: Business logic now in core modules
- **No Streamlit in core**: Core library has zero UI dependencies
- **Pydantic models**: Type-safe data structures in `maven.core.models`

## Support

- **CLI help**: `maven --help`, `maven project --help`
- **SSH setup**: `docs/SSH_SETUP.md`
- **MCP example**: `examples/mcp_client_config.json`
- **Issues**: https://github.com/lanl/maven/issues
