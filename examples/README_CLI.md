# MAVEN CLI Examples

This directory contains example scripts and configurations for using MAVEN via CLI and MCP interfaces.

## Files

### `example_workflow.sh` ⭐
**Complete end-to-end workflow demonstration**

Shows how to use MAVEN CLI commands to:
1. Initialize configuration
2. Create a project with context files
3. Run URSA autofill
4. Review and update datasheet fields
5. Extract Tier 1 Genesis DC metadata
6. Check project status

**Usage:**
```bash
# Run with a context file (PDF, DOCX, PPTX)
./example_workflow.sh path/to/paper.pdf

# Run without context file
./example_workflow.sh
```

**Example with DAS project:**
```bash
./example_workflow.sh Johnson_GRL_2025.pdf
```

### `test_cli.sh`
**CLI functionality test suite**

Verifies that MAVEN CLI installation is working correctly:
- Command availability
- Configuration status
- Core library imports
- MCP server startup

**Usage:**
```bash
./test_cli.sh
```

### `mcp_client_config.json`
**Claude Desktop MCP server configuration**

Example configuration for integrating MAVEN as an MCP server with Claude Desktop or other MCP clients.

**Setup:**
1. Copy configuration to Claude Desktop settings:
   - macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
   - Windows: `%APPDATA%\Claude\claude_desktop_config.json`
   - Linux: `~/.config/Claude/claude_desktop_config.json`

2. Update paths in the config:
   ```json
   {
     "mcpServers": {
       "maven": {
         "command": "maven",
         "args": ["mcp-server"],
         "env": {
           "MAVEN_DIR": "/path/to/maven_files",
           "AI_API_KEY": "your-api-key",
           "AI_API_URL": "https://api.openai.com/v1"
         }
       }
     }
   }
   ```

3. Restart Claude Desktop

## Quick Start

### First Time Setup

```bash
# 1. Install MAVEN
pip install -e .

# 2. Run test suite
./examples/test_cli.sh

# 3. Initialize MAVEN
maven init
# Follow prompts to set:
#   - Maven directory (where databases are stored)
#   - AI API key
#   - AI Base URL
#   - Model name
#   - Max tokens

# 4. Run complete workflow example
./examples/example_workflow.sh
```

### Common CLI Commands

**Project Management:**
```bash
# Create project
maven project create \
  --title "my_project" \
  --long-title "My Research Project" \
  --description "Project description" \
  --context-file paper.pdf

# List all projects
maven project list

# Check project status
maven project status <project_id>

# Delete project
maven project delete <project_id>
```

**Autofill Operations:**
```bash
# Run autofill (non-interactive, skip clarifications)
maven autofill run <project_id> --non-interactive

# Run autofill (interactive, generates clarification questions)
maven autofill run <project_id>

# Provide clarifications
maven autofill clarify <project_id> \
  --answer "Question 1: Answer here" \
  --answer "Question 2: Another answer"

# Provide clarifications from JSON file
maven autofill clarify <project_id> --answers-file answers.json
```

**Datasheet Operations:**
```bash
# Get entire datasheet as JSON
maven datasheet get <project_id>

# Get specific field
maven datasheet get <project_id> --field project_name

# Update fields
maven datasheet update <project_id> \
  --field classification="Unclassified" \
  --field primary_contact="John Doe"

# Batch update from JSON file
maven datasheet update <project_id> --batch updates.json
```

**Tier 1 Metadata:**
```bash
# Extract Tier 1 Genesis DC metadata
maven tier1 extract <project_id>

# Get YAML output
maven tier1 get <project_id> --format yaml

# Get Markdown datacard
maven tier1 get <project_id> --format markdown
```

**HPC Operations:**
```bash
# Setup HPC configuration
maven hpc setup <project_id> \
  --hpc-system "hpc-name" \
  --username "user" \
  --staging "/staging/path" \
  --campaign "/campaign/path" \
  --endpoint "/diana/endpoint"

# Or use config file
maven hpc setup <project_id> --config-file hpc_config.json

# Move data to HPC (requires SSH keys configured)
maven hpc move <project_id> --non-interactive
```

## Non-Interactive Mode

All MAVEN CLI commands are designed to work without user interaction, making them suitable for:
- Automated workflows
- CI/CD pipelines
- Agent/LLM-driven automation
- Batch processing

**Key flags:**
- `--non-interactive` - Skip clarification rounds in autofill
- `--skip-index` - Skip data re-indexing during HPC moves
- `--batch` - Provide updates via JSON file instead of interactive prompts

## SSH Key Setup for HPC Operations

HPC operations in non-interactive mode require SSH key-based authentication.

**Setup:**

1. Generate SSH key (if you don't have one):
   ```bash
   ssh-keygen -t ed25519 -C "your_email@example.com"
   ```

2. Copy key to HPC:
   ```bash
   ssh-copy-id username@hpc-hostname
   ```

3. Configure `~/.ssh/config`:
   ```
   Host my-hpc
       HostName actual.hostname.gov
       User username
       IdentityFile ~/.ssh/id_ed25519
   ```

4. Test connection:
   ```bash
   ssh my-hpc "echo 'Success'"
   ```

5. Use the Host name in MAVEN commands:
   ```bash
   maven hpc setup <id> --hpc-system "my-hpc" ...
   ```

See `docs/SSH_SETUP.md` for detailed instructions.

## MCP Agent Workflow Example

Using MAVEN tools from an MCP-enabled agent:

```python
# 1. Create project
result = maven_create_project(
    title="dataset_x",
    long_title="X-ray Crystallography Dataset",
    description="High-resolution protein structures",
    context_files=["/path/to/paper.pdf"]
)
project_id = result["project_id"]

# 2. Run autofill (non-interactive)
maven_run_autofill(project_id, interactive=False)

# 3. Extract Tier 1 metadata
maven_extract_tier1(project_id)

# 4. Get metadata
yaml_output = maven_get_tier1_metadata(project_id, format="yaml")

# 5. Setup HPC
maven_setup_hpc(project_id, {
    "hpc_system": "my-hpc",
    "username": "user",
    "hpc_staging": "/staging/path",
    "hpc_campaign": "/campaign/path",
    "diana_endpoint": "/diana/endpoint",
    "local_data_path": "/local/data"
})

# 6. Move to HPC
maven_move_to_hpc(project_id, non_interactive=True)

# 7. Check status
status = maven_get_project_status(project_id)
```

## Troubleshooting

**"maven: command not found"**
- Install MAVEN: `pip install -e .`
- Or activate conda environment: `conda activate maven_env`

**"MAVEN not configured"**
- Run initialization: `maven init`
- Set MAVEN_DIR environment variable

**"SSH password prompt in non-interactive mode"**
- Configure SSH keys (see SSH Key Setup above)
- Ensure ~/.ssh/config has correct Host entry
- Test with: `ssh <host> "echo test"`

**Streamlit warnings in CLI output**
- These are safe to ignore
- They appear because app.py uses Streamlit, but CLI doesn't initialize it
- Filter with: `command 2>&1 | grep -v "WARNING streamlit"`

## Getting Help

```bash
# General help
maven --help

# Command-specific help
maven project --help
maven autofill --help
maven datasheet --help
maven tier1 --help
maven hpc --help

# Subcommand help
maven project create --help
maven autofill run --help
```

## Additional Resources

- Main documentation: `../CLAUDE.md`
- CLI/MCP guide: `../CLI_AND_MCP_GUIDE.md`
- SSH setup guide: `../docs/SSH_SETUP.md`
- Architecture review: `../ARCHITECTURE_REVIEW.md`
