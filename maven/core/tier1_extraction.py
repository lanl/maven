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

from maven.ursa_utils import run_ursa_agent
from maven.core.config import configure_chat_agent, get_maven_dir
from maven.core.database import get_datasheet, get_tier1_db_path, get_db, DATASHEET_TABLE
from maven.core.models import Tier1Result


def _flattened_tier1_fields(yaml_dict: dict) -> dict:
    """
    Flatten nested Genesis DC field structure into dot notation.

    Returns dict mapping field paths to required status.
    """
    def get_children(field):
        value = field.get("value")
        if isinstance(value, dict):
            return value
        if isinstance(value, list):
            children = {}
            for item in value:
                if isinstance(item, dict):
                    children.update(item)
            return children
        return {}

    def walk(field, path, result, in_conditional_block=False):
        children = get_children(field)

        if not children:
            # Leaf field - store required status
            result[path] = field.get("required", False)
            return

        # Check if conditional alternative
        conditional_context = field.get("conditional_context")
        is_conditional = conditional_context == "one_of_alternatives"

        # Recurse into children
        for child_key, child_field in children.items():
            child_path = f"{path}.{child_key}" if path else child_key
            walk(child_field, child_path, result, in_conditional_block or is_conditional)

    result = {}
    walk(yaml_dict, "", result)
    return result


def load_tier1_templates() -> tuple[dict, dict[str, str], dict]:
    """
    Load Tier 1 Genesis DC templates and field definitions.

    Returns:
        Tuple of (flattened_fields, tier1_cards, datacard_dict)
    """
    # Get metadata template directory
    files_dir = Path(__file__).parent.parent / "metadata_template"

    # Load datacard breakdown (v2.0)
    breakdown_file = files_dir / "genesis_v2.0_breakdown.yaml"
    datacard_dict = yaml.safe_load(breakdown_file.read_text(encoding="utf-8"))

    # Flatten fields for validation
    flattened_fields = _flattened_tier1_fields(datacard_dict)

    # Load templates (v2.0)
    tier1_cards = {}
    tier1_cards["card_reference"] = (files_dir / "genesis_v2.0_reference_guide.md").read_text(encoding="utf-8")

    return flattened_fields, tier1_cards, datacard_dict


def yaml_card_prompt(datasheet_text: str,
                        datacard_dict: dict,
                        flattened_fields: dict,
                        reference_guide: str
                    ) -> str:
    """Build prompt for YAML datacard extraction."""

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

    prompt = f'''
        You are an expert agent designed to extract technical information about a dataset and complete associated fields with precise, structured entries.
        The input context string is essentially a table of relevant dataset information with additional intermediate meta logs from previous URSA output.
        The additional yaml input and context dictionary contains all fields that need to be completed with description and if they are required.

        # Inputs
        ### **CONTEXT_INFORMATION** (from previous URSA output)
        {datasheet_text}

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
                   datacard_dict: dict[str, dict[str, str]],
                   tier1_cards: dict[dict[str, str], str],
                   flattened_fields: dict) -> dict[str, dict[str, str]]:
    """
    Extract Tier 1 YAML metadata from datasheet.

    Args:
        chat_agent: URSA ChatAgent
        datasheet: Datasheet DataFrame
        datacard_dict: Datacard structure dictionary
        tier1_cards: Tier 1 card templates
        flattened_fields: Flattened field definitions

    Returns:
        Dict with datacard_yaml key containing extracted metadata
    """
    datasheet_string = datasheet.to_string(index=False)

    yaml_prompt = yaml_card_prompt(
        datasheet_string,
        datacard_dict,
        flattened_fields,
        tier1_cards["card_reference"]
    )
    yaml_payload = run_ursa_agent(chat_agent, yaml_prompt)

    return {"datacard_yaml": yaml_payload}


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

    return {"datacard_markdown": {"markdown_output": markdown_payload}}


def extract_tier1_metadata(
    project_id: int,
    datacard_dict: Optional[dict[str, dict[str, str]]] = None,
    tier1_cards: Optional[dict[dict[str, str], str]] = None,
    flattened_fields: Optional[dict] = None,
    chat_agent: Optional[ChatAgent] = None
) -> Tier1Result:
    """
    Extract Tier 1 Genesis DC metadata from datasheet.

    Args:
        project_id: Project ID
        datacard_dict: Optional datacard structure (loaded if None)
        tier1_cards: Optional Tier 1 card templates (loaded if None)
        flattened_fields: Optional flattened fields (computed if None)
        chat_agent: Optional pre-configured ChatAgent

    Returns:
        Tier1Result with YAML and Markdown outputs
    """
    # Load templates if not provided (CLI mode)
    if datacard_dict is None or tier1_cards is None or flattened_fields is None:
        flattened_fields, tier1_cards, datacard_dict = load_tier1_templates()

    if chat_agent is None:
        chat_agent = configure_chat_agent()

    # Get datasheet
    tier1_db = get_tier1_db_path(project_id)
    store = get_db(tier1_db)
    df = store.get_table(DATASHEET_TABLE, True)
    store.close()

    # Remove agent metadata columns (not needed for extraction - reduces prompt size by 50%)
    # agent_meta contains autofill conversation logs, user_clarifications contains followup Q&A
    meta_cols = ['agent_meta', 'user_clarifications']
    df = df.drop(columns=[col for col in meta_cols if col in df.columns], errors='ignore')

    # Run Tier 1 extraction
    yaml_result = run_tier1_yaml(
        chat_agent, df, datacard_dict, tier1_cards, flattened_fields
    )
    yaml_output = yaml_result["datacard_yaml"]

    # Convert to DataFrame for markdown generation
    yaml_df = pd.DataFrame([yaml_output])

    markdown_result = run_tier1_markdown(chat_agent, yaml_df, tier1_cards)
    markdown_output = markdown_result["datacard_markdown"]["markdown_output"]

    return Tier1Result(
        yaml_output=yaml_output,
        markdown_output=markdown_output,
        tables={}
    )


def get_tier1_metadata(
    project_id: int,
    format: str = "yaml"
) -> str | dict[str, Any]:
    """
    Get existing Tier 1 metadata.

    Args:
        project_id: Project ID
        format: "yaml" or "markdown"

    Returns:
        Metadata content
    """
    maven_dir = get_maven_dir()
    if maven_dir is None:
        raise ValueError("MAVEN directory not configured")

    tier1_db_name = get_tier1_db_path(project_id, only_name=True)
    base_name = tier1_db_name.replace("_tier1.db", "")

    if format == "yaml":
        yaml_path = maven_dir / f"{base_name}.yaml"
        if not yaml_path.exists():
            raise ValueError(f"Tier 1 YAML not found for project {project_id}")
        return yaml.safe_load(yaml_path.read_text(encoding="utf-8"))

    elif format == "markdown":
        md_path = maven_dir / f"{base_name}_genesis_datacard_v1.2.md"
        if not md_path.exists():
            raise ValueError(f"Tier 1 Markdown not found for project {project_id}")
        return md_path.read_text(encoding="utf-8")

    else:
        raise ValueError(f"Invalid format: {format} (must be 'yaml' or 'markdown')")
