"""
Tier 1 Genesis DC metadata extraction.

LLM-driven YAML and Markdown datacard generation.
No Streamlit dependencies - pure business logic.
"""

from typing import Any, Optional
from pathlib import Path
import yaml
import pandas as pd

from ursa.agents.chat_agent import ChatAgent

from maven._version import __version__
from maven.ursa_utils import run_ursa_agent
from maven.core.config import (
    AGENT_META_COLUMNS,
    DATACARD_SUFFIX,
    DATASHEET_TABLE,
    GENESIS_DATACARD_BREAKDOWN_V2,
    GENESIS_DATACARD_REFERENCE_V2,
    OLD_TIER1_MARKDOWN_TABLE,
    TIER1_YAML_TABLE,
    configure_chat_agent,
    get_maven_dir,
)
from maven.core.database import (
    flattened_tier1_fields,
    get_datasheet,
    get_db,
    get_project_info,
    get_tier1_db_path,
    to_snake_case,
)
from maven.core.models import Tier1Result
from maven.core.validation import validate_model_output


def load_tier1_templates() -> tuple[dict, dict[str, str], dict]:
    """
    Load Tier 1 Genesis DC templates and field definitions.

    Returns:
        Tuple of (flattened_fields, tier1_cards, datacard_dict)
    """
    datacard_dict = yaml.safe_load(GENESIS_DATACARD_BREAKDOWN_V2.read_text(encoding="utf-8"))

    # Flatten fields for validation
    flattened_fields = flattened_tier1_fields(datacard_dict)

    tier1_cards = {}
    tier1_cards["card_reference"] = GENESIS_DATACARD_REFERENCE_V2.read_text(encoding="utf-8")

    return flattened_fields, tier1_cards, datacard_dict


def yaml_card_prompt(datasheet_text: str,
                        datasheet_questions: dict[str, str],
                        datacard_dict: dict,
                        flattened_fields: dict,
                        reference_guide: str,
                        old_datacard_dict: Optional[dict[str, Any]] = None
                    ) -> str:
    """
    Build prompt for YAML datacard extraction.

    Args:
        datasheet_text: Datasheet DataFrame as string
        datasheet_questions: Mapping of question ID to full question text
        datacard_dict: Datacard structure dictionary
        flattened_fields: Flattened field definitions
        reference_guide: v2.0 reference guide text
        old_datacard_dict: Optional v1.2 datacard for field preservation

    Returns:
        Prompt string for URSA agent
    """

    example_input = '''
        {
            "Field_A": {
                        "required": true,
                        "description": "this field is used for ....",
                        "value": {
                            "field_B": {
                                "required": true,
                                "description": "this field is used for ....",
                                "value": {
                                    "field_C": {
                                        "required": false,
                                        "description": "this field is used for ....",
                                        "value: "C_Placeholder"
                                    }
                                }
                            },
                            "field_D": {
                                "required": true,
                                "description": "this field is used for ....",
                                "value: "D_Placeholder"
                            },
                            .....
                        }
                    },
            "Field_E": {
                "required": true,
                "description": "this field is used for ....",
                "value: "E_Placeholder"
            }
        }
        '''

    example_output = '''
    {
        "Field_A.field_B.field_C": "extracted_for_field_C",
        "Field_A.field_D": "extracted_for_field_D",
        "Field_E": "extracted_for_field_E",
    }
    '''

    # Build OLD_DATACARD_CONTEXT section if migration data provided
    old_context_section = ""
    if old_datacard_dict:
        old_context_section = f'''
        ### **OLD_DATACARD_CONTEXT** (v1.2 fields to preserve)
        {old_datacard_dict}

        **Migration Instructions:**
        - The following fields appear in both OLD_DATACARD_CONTEXT (v1.2) and FLATTENED_FIELDS_OUTPUT (v2.0).
        - For these fields, preserve the existing values from OLD_DATACARD_CONTEXT when populating v2.0:
          - All `provenance.source_data.*` fields (e.g., source_data.title, source_data.url, source_data.doi)
          - `accessibility.dataset_scale.compressed_bytes`
          - `accessibility.dataset_scale.uncompressed_bytes`
        - If a field has a matching v1.2 value, use it as the answer for the v2.0 field.
        - For fields not in OLD_DATACARD_CONTEXT, extract from CONTEXT_INFORMATION as normal.
        '''

    prompt = f'''
        You are an expert agent designed to extract technical information about a dataset and complete associated fields with precise, structured entries.
        The input CONTEXT_INFORMATION is a table of relevant dataset information with additional intermediate meta logs from previous URSA output.
        The CONTEXT_INFORMATION_QUESTIONS provides the full question text for each column ID in the table.
        The YAML_INPUT_WITH_CONTEXT dictionary contains all fields that need to be completed with description and required status.

        # Inputs
        ### **CONTEXT_INFORMATION** (tabular datasheet with agent_meta logs)
        {datasheet_text}

        ### **CONTEXT_INFORMATION_QUESTIONS** (question ID → full question text mapping)
        {datasheet_questions}

        **Purpose:** This mapping helps you understand what each column in CONTEXT_INFORMATION represents.
        For example, if you see column "s2.3" in the table, check CONTEXT_INFORMATION_QUESTIONS to see:
        "s2.3: Who funded the creation of the dataset? If there is an associated grant, please provide..."
        {old_context_section}
        ## **YAML_INPUT_WITH_CONTEXT**
        {datacard_dict}

        ### **REFERENCE_GUIDE**
        {reference_guide}

        ## **FLATTENED_FIELDS_OUTPUT**
        {flattened_fields}

        # TASK:
        Complete metadata fields with precise, structured entries that follow the output format in **FLATTENED_FIELDS_OUTPUT** using the dataset info
        in **CONTEXT_INFORMATION**, **YAML_INPUT_WITH_CONTEXT** (which contains all YAML fields and a short description for each), and the detailed
        reference guide described in **REFERENCE_GUIDE**

        # INSTRUCTIONS:
        - For each key in **YAML_INPUT_WITH_CONTEXT** whose value is not a nested dictionary, extract info to complete its value.
          Pre-existing text for a key's value is only a placeholder, and must be overwritten with an extracted value, even if that extracted value is empty.
        - Use a key's "description" field as reference for what information must be extracted. Many fields have more description in the **REFERENCE_GUIDE**
        - **REFERENCE_GUIDE takes precedence** for understanding conditional requirements and "one-of" relationships.
        - Extract the **most specific yet complete value** present using the **CONTEXT_INFORMATION** with only necessary info and concise.
        - At minimum, extract values for all fields that that have a `required` field which is True.

        # HANDLING CONDITIONAL REQUIREMENTS (CRITICAL):
        - When a field has `conditional_context: "one_of_alternatives"`, this means it's part of a mutually exclusive choice.
        - The `condition_discriminator` field (e.g., "type", "agent_type") determines which alternative to use.
        - **Process these fields as follows:**
          1. First, determine the value of the discriminator field from CONTEXT_INFORMATION
          2. Consult the REFERENCE_GUIDE for guidance on which alternative matches that discriminator value
          3. Populate ONLY the matching alternative block (e.g., if type="person", populate person block only)
          4. Within the selected alternative, treat all `required: true` fields as REQUIRED
          5. Completely ignore and leave empty all other alternative blocks
        - **Example:** If authors.type = "person", then:
          - Populate authors.person.given_name (required: true means required in this context)
          - Leave authors.organization completely empty (it's the non-selected alternative)

        - **REMEMBER:** None, NA, and Not provided mean different things:
            --`None` implies that no entries are present for the field (usually specified in the text);
            --`Not provided` implies that the entry for this field probably exists but is not provided in the given text;
            --`NA` implies the field itself is not applicable in the context of the particular dataset.
        - **DO NOT HALLUCINATE**. Return only values that are present in the text. If no matching value, leave that column/field value empty.
        - Return your output in **structured JSON** described below.
        - **DO NOT** include ANY verbose commentary, explanations, or text not corresponding to a field value.
        - Strictly follow one standard in terms of capitalization or choices for a categorical variable or value. DO NOT change structure of a key's name.
        - Certain keys in **YAML_INPUT_WITH_CONTEXT** have additional keys in its nested dictionary, type (either radio or dropdown) and options (a list of valid answers for that key).
          If options is present, then ensure that the completed/filled-in value for the key is one of the choices in the list.
          If the value for that key cannot be filled in, select No/None/Unknown/Other/Not_applicable, or a choice from the options list that best matches an empty value.

        # CRITICAL NOTES:
        - EACH ANSWER MUST BE UNIQUE: Every field should have a distinct answer tailored to that question.
          If multiple questions relate to similar themes, rephrase and focus each answer appropriately.

        # EXTRA TASK: Hidden Fields (visible=False but must be filled)

        The following fields are marked as hidden (visible=False) in the schema but MUST still be populated with values:

        **1. `governed_use.compliance.doe_data_management_plan`**
        - Check column `s2.3` (funding information) in CONTEXT_INFORMATION
        - Use CONTEXT_INFORMATION_QUESTIONS to understand what s2.3 represents
        - Logic:
          - If s2.3 mentions "Department of Energy" or "DoE" → set to `"Yes"`
          - If s2.3 is not empty but doesn't mention DoE → set to `"not_applicable"`
          - If s2.3 is empty → set to `"unknown"`
        - This field MUST have a value

        **2. `governed_use.compliance.irb_approved`**
        - Check columns `s4.8`, `s4.10`, `s4.11`, `s4.12`, `s4.13`, `s4.14` (human subjects section)
        - Use CONTEXT_INFORMATION_QUESTIONS to understand what these columns represent
        - Logic:
          - If combined values indicate human subjects present AND consent obtained → set to `"Yes"`
          - If human subjects present but consent unclear → set to `"No"`
          - If empty or no human subjects → set to `"not_applicable"`
        - This field MUST have a value

        **3-6. `reusability.integrity.*` fields (all set to defaults)**
        - `reusability.integrity.checksum_available` → set to `"No"`
        - `reusability.integrity.checksum_type` → set to `""` (empty string)
        - `reusability.integrity.checksum_value` → set to `""` (empty string)
        - `reusability.integrity.fixity_policy` → set to `""` (empty string)

        **Important:** These hidden fields must be included in your output JSON even though they are marked as visible=False.

        ### Example Input (JSON):
        {example_input}

        OUTPUT FORMAT:
        Output should be a valid JSON that follows the exact keys that are in **FLATTENED_FIELDS_OUTPUT**.
        Overwrite the existing values assigned to it with the extracted value.

        For all nested keys, the keys in this JSON should be a dot notation to represent the actual structure.
        That is how **FLATTENED_FIELDS_OUTPUT** is structured.
        Ex: if field_C is under field_B which is under field_A, field_C in the JSON will be "field_A.field_B.field_C" : value_for_field_C

        Each key should be in dot notation format with the value a string representation of the extracted info. If no value, then should be empty string.

        ### Example Output (JSON):
        {example_output}
        '''
    return prompt


def markdown_card_prompt(tier1_yaml: str, markdown_template: str, reference_guide: str) -> str:
    """Build prompt for Markdown datacard generation."""
    prompt = f'''
        You are an expert agent designed to extract technical information about a dataset.
        Using previous context about this dataset, complete entries for a markdown template.

        # Inputs
        ### **CONTEXT_INFORMATION** (from previous URSA output)
        {tier1_yaml}

        ## **MARKDOWN_TEMPLATE**
        {markdown_template}

        ### **REFERENCE_GUIDE**
        {reference_guide}

        # TASK:
        Complete associated fields with precise, structured entries following the format shown in **MARKDOWN_TEMPLATE** with detailed reference guide
        described in **REFERENCE_GUIDE** and dataset information in **CONTEXT_INFORMATION**.

        # INSTRUCTIONS:
        - Read the instructions in the top of MARKDOWN_TEMPLATE.
        - The CONTEXT_INFORMATION contains the necessary dataset information to parse and complete the MARKDOWN_TEMPLATE.
        - When completing the MARKDOWN_TEMPLATE extract the **most specific yet complete value** present based on the text.
        - Do not extract unnecessary phrases, keep the fields as concise as possible.
        - At minimum, extract values for all fields that are in each table with a `required` True bool.
        - **REMEMBER:** Follow all guidance in REFERENCE_GUIDE
        - **REMEMBER:** None, NA, and Not provided mean different things:
            --`None` implies that no entries are present for the field (usually specified in the text);
            --`Not provided` implies that the entry for this field probably exists but is not provided in the given text;
            --`NA` implies the field itself is not applicable in the context of the particular dataset.
        - **DO NOT HALLUCINATE**. Return only values that are present in the text. If no matching value, then follow the REFERENCE_GUIDE.

        # OUTPUT:
        - Return the autocompleted MARKDOWN_TEMPLATE as a string with all **[!TODO] <REPLACE:** replaced with the correct values.
        - The output string should be a direct copy of MARKDOWN_TEMPLATE that is edited for the [!TODO] <REPLACE: entries.
        - Follow any formatting guidance that is in the description following [!TODO] <REPLACE:
        - Exclude the INSTRUCTIONS sections at the top the MARKDOWN_TEMPLATE.
        - **DO NOT** include ANY verbose commentary, explanations, or text not corresponding to a field value.
        - DO NOT return empty values for the MARKDOWN_TEMPLATE.
    '''
    return prompt


def run_tier1_yaml(chat_agent: ChatAgent,
                   datasheet: pd.DataFrame,
                   datasheet_questions: dict[str, str],
                   datacard_dict: dict[str, dict[str, str]],
                   tier1_cards: dict[dict[str, str], str],
                   flattened_fields: dict,
                   old_datacard_dict: Optional[dict[str, Any]] = None) -> dict[str, dict[str, str]]:
    """
    Extract Tier 1 YAML metadata from datasheet.

    Args:
        chat_agent: URSA ChatAgent
        datasheet: Datasheet DataFrame
        datasheet_questions: Mapping of question ID to full question text
        datacard_dict: Datacard structure dictionary
        tier1_cards: Tier 1 card templates
        flattened_fields: Flattened field definitions
        old_datacard_dict: Optional v1.2 datacard for field preservation

    Returns:
        Dict with datacard_yaml key containing extracted metadata
    """
    datasheet_string = datasheet.to_string(index=False)

    yaml_prompt = yaml_card_prompt(
        datasheet_string,
        datasheet_questions,
        datacard_dict,
        flattened_fields,
        tier1_cards["card_reference"],
        old_datacard_dict
    )
    yaml_payload = run_ursa_agent(chat_agent, yaml_prompt)

    # Validate model output - handle None values, invalid dropdowns, etc.
    if yaml_payload is not None and isinstance(yaml_payload, dict):
        yaml_payload = validate_model_output(yaml_payload, flattened_fields)
    elif yaml_payload is None:
        # If model returned None, return empty dict
        yaml_payload = {}

    return {TIER1_YAML_TABLE: yaml_payload}


def run_tier1_markdown(chat_agent: ChatAgent,
                       tier1_yaml: pd.DataFrame,
                       tier1_cards: dict[dict[str, str], str]) -> dict[str, dict[str, str]]:
    """
    Generate Tier 1 Markdown datacard from YAML.

    Args:
        chat_agent: URSA ChatAgent
        tier1_yaml: Tier 1 YAML DataFrame
        tier1_cards: Tier 1 card templates

    Returns:
        Dict with datacard_markdown key containing generated markdown
    """
    tier1_yaml_string = tier1_yaml.to_string(index=False)

    markdown_prompt = markdown_card_prompt(
        tier1_yaml_string,
        tier1_cards["markdown_template"],
        tier1_cards["card_reference"]
    )
    markdown_payload = run_ursa_agent(chat_agent, markdown_prompt, extract_json=False)

    return {OLD_TIER1_MARKDOWN_TABLE: {"markdown_output": markdown_payload}}


def complete_preset_datacard_values(
    datacard_data: dict[str, Any],
    project_id: int,
    short_title: str,
    flattened_fields: dict
) -> dict[str, Any]:
    """
    Fill v2.0 default values for new required fields and MAVEN-specific metadata.

    Args:
        datacard_data: Extracted datacard data from agent
        project_id: Project ID
        short_title: Project short title
        flattened_fields: Flattened field definitions from breakdown YAML

    Returns:
        Updated datacard data with preset values
    """
    import os
    from datetime import datetime, UTC

    # Get current timestamp
    now = datetime.now(UTC).isoformat()

    # MAVEN-specific metadata
    maven_meta = {
        "discoverability.datacard.filename": f"{short_title}{DATACARD_SUFFIX}",
        "discoverability.datacard.id": f"maven-{project_id}",
        "discoverability.datacard.created": now,
        "discoverability.datacard.last_modified": now,
        "discoverability.datacard.tool.name": "MAVEN",
        "discoverability.datacard.tool.version": __version__,
    }

    # AI model info (from environment)
    ai_model = os.environ.get("AI_MODEL", "unknown")
    if ai_model != "unknown":
        maven_meta["discoverability.datacard.ai_model"] = ai_model

    # URSA version
    try:
        import ursa
        maven_meta["discoverability.datacard.ursa_version"] = ursa.__version__
    except (ImportError, AttributeError):
        pass

    # Required v2.0 fields with defaults
    v2_defaults = {
        "xCard.card_type": "dataset",
        "supports_discoverability": "true",
        "supports_accessibility": "false",
        "supports_interoperability": "false",
        "supports_reusability": "false",
        "supports_governed_use": "false",
        "supports_ai_usability": "false",
    }

    # Hidden fields with defaults (reusability.integrity)
    integrity_defaults = {
        "reusability.integrity.checksum_available": "No",
        "reusability.integrity.checksum_type": "",
        "reusability.integrity.checksum_value": "",
        "reusability.integrity.fixity_policy": "",
    }

    # Merge all preset values
    preset_values = {**maven_meta, **v2_defaults, **integrity_defaults}

    # Apply to datacard_data
    for field_path, value in preset_values.items():
        if field_path not in datacard_data or not datacard_data[field_path]:
            datacard_data[field_path] = value

    # Handle list field padding (up to max length)
    for field_path, field_meta in flattened_fields.items():
        if field_path in datacard_data:
            value = datacard_data[field_path]
            # Check if field has max length constraint
            if isinstance(field_meta, dict) and "length" in field_meta:
                max_length = field_meta["length"]
                # If value is single item and should be list, convert to list
                if not isinstance(value, list) and max_length > 1:
                    datacard_data[field_path] = [value] if value else []

    return datacard_data


def extract_tier1_metadata(
    project_id: int,
    datacard_dict: Optional[dict[str, dict[str, str]]] = None,
    tier1_cards: Optional[dict[dict[str, str], str]] = None,
    flattened_fields: Optional[dict] = None,
    chat_agent: Optional[ChatAgent] = None,
    old_datacard_dict: Optional[dict[str, Any]] = None
) -> Tier1Result:
    """
    Extract Tier 1 Genesis DC metadata from datasheet.

    Args:
        project_id: Project ID
        datacard_dict: Optional datacard structure (loaded if None)
        tier1_cards: Optional Tier 1 card templates (loaded if None)
        flattened_fields: Optional flattened fields (computed if None)
        chat_agent: Optional pre-configured ChatAgent
        old_datacard_dict: Optional v1.2 datacard for migration (preserves field values)

    Returns:
        Tier1Result with YAML and Markdown outputs
    """
    # Load templates if not provided (CLI mode)
    if datacard_dict is None or tier1_cards is None or flattened_fields is None:
        flattened_fields, tier1_cards, datacard_dict = load_tier1_templates()

    if chat_agent is None:
        chat_agent = configure_chat_agent()

    # Get datasheet and project info
    from maven.core.datasheet import get_all_questions_dict

    tier1_db = get_tier1_db_path(project_id)
    store = get_db(tier1_db)
    df = store.get_table(DATASHEET_TABLE, True)
    store.close()

    project_info = get_project_info(project_id)
    short_title = project_info.short_title if project_info else str(project_id)

    # Load question context (ID → full question text)
    datasheet_questions = get_all_questions_dict()

    # Remove agent metadata columns (not needed for extraction - reduces prompt size by 50%)
    # agent_meta contains autofill conversation logs, user_clarifications contains followup Q&A
    df = df.drop(columns=[col for col in AGENT_META_COLUMNS if col in df.columns], errors='ignore')

    # Run Tier 1 extraction with question context and optional v1.2 migration data
    yaml_result = run_tier1_yaml(
        chat_agent, df, datasheet_questions, datacard_dict, tier1_cards, flattened_fields, old_datacard_dict
    )
    yaml_output = yaml_result[TIER1_YAML_TABLE]

    # Complete preset values for v2.0
    yaml_output = complete_preset_datacard_values(
        yaml_output, project_id, short_title, flattened_fields
    )

    # Convert to DataFrame for markdown generation (v2.0 uses YAML only, but keep for compatibility)
    yaml_df = pd.DataFrame([yaml_output])

    # Markdown generation removed in v2.0 - only YAML datacard
    markdown_output = ""  # Empty for v2.0

    return Tier1Result(
        yaml_output=yaml_output,
        markdown_output=markdown_output,
        tables={}
    )


def get_datacard_path(project_id: int) -> Path:
    """
    Path of the project's v2.0 datacard YAML file.

    Same naming convention as hpc_operations.move_to_hpc and database.delete_project,
    so files written here are the ones moved to HPC and cleaned up on delete.

    Args:
        project_id: Project ID

    Returns:
        maven_dir / (snake_case project name + DATACARD_SUFFIX)
    """
    maven_dir = get_maven_dir()
    if maven_dir is None:
        raise ValueError("MAVEN directory not configured")

    project_info = get_project_info(project_id)
    return maven_dir / (to_snake_case(project_info.long_title) + DATACARD_SUFFIX)


def get_tier1_metadata(project_id: int) -> dict[str, Any]:
    """
    Get existing Tier 1 v2.0 datacard.

    Args:
        project_id: Project ID

    Returns:
        Datacard content parsed from YAML
    """
    datacard_path = get_datacard_path(project_id)
    if not datacard_path.exists():
        raise ValueError(f"Tier 1 datacard not found for project {project_id}: {datacard_path}")
    return yaml.safe_load(datacard_path.read_text(encoding="utf-8"))
