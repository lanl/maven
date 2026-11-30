"""
CLI commands for MAVEN.

Command-line interface using Click for programmatic access to MAVEN operations.
"""

import json
import sys
from pathlib import Path
from typing import Optional

import click
import pandas as pd
import yaml

from maven.core import config, database, autofill, file_parsers, tier1_extraction, hpc_operations
from maven.core.models import HPCConfig
from maven.core.datasheet import get_sections

@click.group()
def cli():
    """MAVEN - Metadata Acquisition and Validation ENgine"""
    pass


@cli.command()
@click.option('--maven-dir', prompt='MAVEN directory', help='Directory for MAVEN databases')
@click.option('--api-key', prompt='AI API Key', help='API key for LLM provider')
@click.option('--base-url', prompt='AI Base URL', help='Base URL for LLM API')
@click.option('--model', default='gpt-4', help='Model identifier')
@click.option('--max-tokens', default=4096, help='Maximum tokens for model')
def init(maven_dir: str, api_key: str, base_url: str, model: str, max_tokens: int):
    """Initialize MAVEN configuration."""
    # Save maven directory
    success, error = config.save_maven_dir(maven_dir)
    if not success:
        click.echo(f"Error: {error}", err=True)
        sys.exit(1)

    # Save API keys
    config.save_api_keys(api_key, base_url, model, max_tokens)

    # Create master database
    database.create_master_db()

    click.echo(f"✓ MAVEN initialized at {maven_dir}")
    click.echo(f"✓ Configuration saved to {config.CONFIG_DIR}")


# ============================================================================
# Project commands
# ============================================================================

@cli.group()
def project():
    """Manage MAVEN projects."""
    pass


@project.command('create')
@click.option('--title', required=True, help='Short project title')
@click.option('--long-title', required=True, help='Long project title')
@click.option('--description', required=True, help='Project description')
@click.option('--context-file', multiple=True, help='Context file paths (can specify multiple)')
def project_create(title: str, long_title: str, description: str, context_file: tuple):
    """Create a new project."""
    _check_configured()

    # Load datasheet sections
    SECTIONS = get_sections()

    # Parse context files
    context_text = ""
    if context_file:
        context_text, warnings = file_parsers.parse_context_files(list(context_file))
        for warning in warnings:
            click.echo(f"Warning: {warning}", err=True)

    # Create project
    project_id = database.create_project(title, long_title, description, SECTIONS, context_text)

    click.echo(f"✓ Project created with ID: {project_id}")
    click.echo(f"  Short title: {title}")
    click.echo(f"  Long title: {long_title}")


@project.command('list')
@click.option('--format', type=click.Choice(['table', 'json']), default='table', help='Output format')
def project_list(format: str):
    """List all projects."""
    _check_configured()

    projects_df = database.list_projects()

    if format == 'json':
        click.echo(projects_df.to_json(orient='records', indent=2))
    else:
        if projects_df.empty:
            click.echo("No projects found.")
        else:
            click.echo(projects_df.to_string(index=False))


@project.command('status')
@click.argument('project_id', type=int)
def project_status(project_id: int):
    """Show project status."""
    _check_configured()

    try:
        info = database.get_project_info(project_id)

        click.echo(f"Project {info.project_id}: {info.long_title}")
        click.echo(f"  Short title: {info.short_title}")
        click.echo(f"  Tier 1 complete: {'✓' if info.tier1_complete else '✗'}")
        click.echo(f"  Tier 2 complete: {'✓' if info.tier2_complete else '✗'}")
        click.echo(f"  Moved to HPC: {'✓ ' + info.has_moved if info.has_moved != 'no' else '✗'}")

    except ValueError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


@project.command('delete')
@click.argument('project_id', type=int)
@click.confirmation_option(prompt='Are you sure you want to delete this project?')
def project_delete(project_id: int):
    """Delete a project."""
    _check_configured()

    try:
        database.delete_project(project_id)
        click.echo(f"✓ Project {project_id} deleted")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


# ============================================================================
# Autofill commands
# ============================================================================

@cli.group()
def autofill_group():
    """Run URSA autofill operations."""
    pass


# Rename to avoid conflict with module
cli.add_command(autofill_group, name='autofill')


@autofill_group.command('run')
@click.argument('project_id', type=int)
@click.option('--non-interactive', is_flag=True, help='Skip clarification rounds')
@click.option('--context-file', multiple=True, help='Additional context files')
def autofill_run(project_id: int, non_interactive: bool, context_file: tuple):
    """Run initial autofill for project."""
    _check_configured()

    SECTIONS = get_sections()

    # Add additional context if provided
    if context_file:
        context_text, warnings = file_parsers.parse_context_files(list(context_file))
        for warning in warnings:
            click.echo(f"Warning: {warning}", err=True)

        # Update datasheet with additional context
        existing = database.get_datasheet(project_id, df_return=False)
        existing_context = existing.get('context_files_text', '')
        combined_context = existing_context + "\n\n" + context_text if existing_context else context_text
        database.update_datasheet(project_id, {'context_files_text': combined_context})

    # Run autofill
    click.echo("Running URSA autofill...")
    result = autofill.run_initial_autofill(project_id, SECTIONS, interactive=not non_interactive)

    click.echo(f"✓ Autofill complete (status: {result.status})")
    click.echo(f"  Fields filled: {result.confidence_summary['filled']}")
    click.echo(f"  Low confidence: {result.confidence_summary['low_confidence']}")
    click.echo(f"  Needs user input: {result.confidence_summary['needs_user']}")

    if result.followup_questions:
        click.echo(f"\n{len(result.followup_questions)} clarification questions generated:")
        for i, q in enumerate(result.followup_questions[:3], 1):
            click.echo(f"  {i}. {q}")
        click.echo("\nProvide answers with: maven autofill clarify <project_id> --answer '<question>:<answer>'")


@autofill_group.command('clarify')
@click.argument('project_id', type=int)
@click.option('--answer', multiple=True, help='Clarification answers in format "question:answer"')
@click.option('--answers-file', type=click.Path(exists=True), help='JSON file with answers')
def autofill_clarify(project_id: int, answer: tuple, answers_file: Optional[str]):
    """Provide clarifications for autofill."""
    _check_configured()

    SECTIONS = get_sections()

    # Parse answers
    clarifications = {}

    if answers_file:
        with open(answers_file) as f:
            clarifications = json.load(f)

    for ans in answer:
        if ':' not in ans:
            click.echo(f"Error: Answer must be in format 'question:answer', got: {ans}", err=True)
            sys.exit(1)
        q, a = ans.split(':', 1)
        clarifications[q.strip()] = a.strip()

    if not clarifications:
        click.echo("Error: No clarifications provided. Use --answer or --answers-file", err=True)
        sys.exit(1)

    # Run followup autofill
    click.echo("Running followup autofill with clarifications...")
    result = autofill.run_followup_autofill(project_id, clarifications, SECTIONS)

    click.echo(f"✓ Followup autofill complete (status: {result.status})")
    click.echo(f"  Fields filled: {result.confidence_summary['filled']}")
    click.echo(f"  Low confidence: {result.confidence_summary['low_confidence']}")

    if result.followup_questions:
        click.echo(f"\n{len(result.followup_questions)} additional questions generated")


# ============================================================================
# Datasheet commands
# ============================================================================

@cli.group()
def datasheet():
    """Manage datasheet data."""
    pass


@datasheet.command('get')
@click.argument('project_id', type=int)
@click.option('--format', type=click.Choice(['json', 'yaml']), default='json', help='Output format')
@click.option('--field', help='Get specific field value')
def datasheet_get(project_id: int, format: str, field: Optional[str]):
    """Get datasheet data."""
    _check_configured()

    data = database.get_datasheet(project_id, df_return=False)

    if field:
        if field in data:
            click.echo(data[field])
        else:
            click.echo(f"Error: Field '{field}' not found", err=True)
            sys.exit(1)
    else:
        if format == 'yaml':
            click.echo(yaml.dump(data, default_flow_style=False))
        else:
            click.echo(json.dumps(data, indent=2))


@datasheet.command('update')
@click.argument('project_id', type=int)
@click.option('--field', multiple=True, help='Field updates in format "field=value"')
@click.option('--batch', type=click.Path(exists=True), help='JSON file with field updates')
def datasheet_update(project_id: int, field: tuple, batch: Optional[str]):
    """Update datasheet fields."""
    _check_configured()

    updates = {}

    if batch:
        with open(batch) as f:
            updates = json.load(f)

    for f in field:
        if '=' not in f:
            click.echo(f"Error: Field must be in format 'field=value', got: {f}", err=True)
            sys.exit(1)
        key, value = f.split('=', 1)
        updates[key.strip()] = value.strip()

    if not updates:
        click.echo("Error: No updates provided. Use --field or --batch", err=True)
        sys.exit(1)

    database.update_datasheet(project_id, updates)
    click.echo(f"✓ Updated {len(updates)} fields")


# ============================================================================
# Tier 1 commands
# ============================================================================

@cli.group()
def tier1():
    """Manage Tier 1 Genesis DC metadata."""
    pass


@tier1.command('extract')
@click.argument('project_id', type=int)
def tier1_extract(project_id: int):
    """Extract Tier 1 metadata from datasheet (non-interactive, saves immediately)."""
    _check_configured()

    click.echo("Extracting Tier 1 Genesis DC metadata...")
    result = tier1_extraction.extract_tier1_metadata(project_id)

    # Save results to database tables (match app.py format)
    tier1_db = database.get_tier1_db_path(project_id)
    store = database.get_db(tier1_db)

    # Save YAML result - yaml_output is a dict with flattened field keys
    store.read(result.yaml_output, "Collection", "datacard_yaml")

    # Save Markdown result - wrap in dict for consistency
    md_dict = {"markdown_output": result.markdown_output}
    store.read(md_dict, "Collection", "datacard_markdown")
    store.close()

    # Save results to files
    maven_dir = config.get_maven_dir()
    if maven_dir:
        tier1_db_name = database.get_tier1_db_path(project_id, only_name=True)
        base_name = tier1_db_name.replace("_tier1.db", "")

        # Save YAML
        yaml_path = maven_dir / f"{base_name}.yaml"
        yaml_path.write_text(yaml.dump(result.yaml_output, default_flow_style=False), encoding="utf-8")

        # Save Markdown
        md_path = maven_dir / f"{base_name}_genesis_datacard_v1.2.md"
        md_path.write_text(result.markdown_output, encoding="utf-8")

        click.echo("✓ Tier 1 extraction complete")
        click.echo(f"  YAML saved: {yaml_path}")
        click.echo(f"  Markdown saved: {md_path}")
        click.echo(f"  Database tables updated")
    else:
        click.echo("✗ Error: MAVEN directory not found", err=True)
        sys.exit(1)


@tier1.command('get')
@click.argument('project_id', type=int)
@click.option('--format', type=click.Choice(['yaml', 'markdown']), default='yaml', help='Output format')
def tier1_get(project_id: int, format: str):
    """Get Tier 1 metadata."""
    _check_configured()

    try:
        content = tier1_extraction.get_tier1_metadata(project_id, format)

        if format == 'yaml':
            click.echo(yaml.dump(content, default_flow_style=False))
        else:
            click.echo(content)

    except ValueError as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)


# ============================================================================
# HPC commands
# ============================================================================

@cli.group()
def hpc():
    """Manage HPC operations."""
    pass


@hpc.command('setup')
@click.argument('project_id', type=int)
@click.option('--config-file', type=click.Path(exists=True), help='JSON config file')
@click.option('--hpc-system', help='HPC system name (must match ~/.ssh/config Host)')
@click.option('--username', help='HPC username')
@click.option('--staging', help='HPC staging path')
@click.option('--campaign', help='HPC campaign path')
@click.option('--endpoint', help='DIANA endpoint path')
@click.option('--local-data', default='n/a', help='Local data path')
@click.option('--user-group', help='HPC user group')
@click.option('--permissions', help='Access permissions code')
@click.option('--contact-email', help='Contact email')
def hpc_setup(project_id: int, config_file: Optional[str], **kwargs):
    """Configure HPC settings for project."""
    _check_configured()

    if config_file:
        with open(config_file) as f:
            config_data = json.load(f)
    else:
        # Use command-line options
        required = ['hpc_system', 'username', 'staging', 'campaign', 'endpoint']
        missing = [k for k in required if not kwargs.get(k)]
        if missing:
            click.echo(f"Error: Missing required options: {', '.join(missing)}", err=True)
            click.echo("Provide via command-line options or --config-file", err=True)
            sys.exit(1)

        config_data = {
            'hpc_system': kwargs['hpc_system'],
            'username': kwargs['username'],
            'hpc_staging': kwargs['staging'],
            'hpc_campaign': kwargs['campaign'],
            'diana_endpoint': kwargs['endpoint'],
            'local_data_path': kwargs['local_data'],
            'user_group': kwargs.get('user_group'),
            'access_permissions': kwargs.get('permissions'),
            'contact_email': kwargs.get('contact_email'),
        }

    hpc_config = HPCConfig(**config_data)

    success, error = hpc_operations.setup_hpc_config(project_id, hpc_config)

    if not success:
        click.echo(f"Error: {error}", err=True)
        sys.exit(1)

    click.echo("✓ HPC configuration saved")
    click.echo(f"  System: {hpc_config.hpc_system}")
    click.echo(f"  Staging: {hpc_config.hpc_staging}")
    click.echo(f"  Campaign: {hpc_config.hpc_campaign}")


@hpc.command('move')
@click.argument('project_id', type=int)
@click.option('--non-interactive', is_flag=True, help='Fail if password prompts needed')
@click.option('--skip-index', is_flag=True, help='Skip re-indexing data (faster if unchanged)')
def hpc_move(project_id: int, non_interactive: bool, skip_index: bool):
    """Move data to HPC campaign directory."""
    _check_configured()

    if non_interactive:
        click.echo("Running in non-interactive mode (requires SSH keys configured)")

    click.echo("Moving data to HPC...")
    result = hpc_operations.move_to_hpc(project_id, non_interactive, skip_index)

    if not result.success:
        click.echo(f"✗ Move failed: {result.error_message}", err=True)
        sys.exit(1)

    click.echo("✓ Data successfully moved to HPC")
    click.echo(f"  Campaign path: {result.campaign_path}")
    click.echo(f"  Staging moved: {'✓' if result.staging_moved else '✗'}")
    click.echo(f"  Campaign moved: {'✓' if result.campaign_moved else '✗'}")
    click.echo(f"  DIANA registered: {'✓' if result.diana_registered else '✗'}")


# ============================================================================
# Utility functions
# ============================================================================

def _check_configured():
    """Check if MAVEN is configured, exit if not."""
    is_configured, error = config.is_configured()
    if not is_configured:
        click.echo(f"Error: {error}", err=True)
        click.echo("Run 'maven init' to configure MAVEN first", err=True)
        sys.exit(1)


if __name__ == '__main__':
    cli()
