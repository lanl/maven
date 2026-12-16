"""
Tier 1 Genesis DC v2.0 metadata extraction.

LLM-driven YAML datacard generation, completion, and writing.
No Streamlit dependencies - pure business logic.
"""

import os
import re
from datetime import date
from importlib.metadata import version
from typing import Any, Optional
from pathlib import Path
import yaml
import pandas as pd

from ursa.agents.chat_agent import ChatAgent

from maven.ursa_utils import run_ursa_agent
from maven.core.config import (
    AGENT_META_COLUMNS,
    DATACARD_SUFFIX,
    DATASHEET_TABLE,
    GENESIS_DATACARD_BREAKDOWN_V2,
    GENESIS_DATACARD_REFERENCE_V2,
    TIER1_YAML_TABLE,
    configure_chat_agent,
    get_maven_dir,
)
from maven.core.database import (
    archive_old_tier1_tables,
    flattened_tier1_fields,
    get_db,
    get_old_tier1_dict,
    get_project_info,
    get_tier1_db_path,
    get_tier1_dict,
    save_tier1_dict,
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
        old_datacard_dict: Optional previous datacard row (database.get_old_tier1_dict) used as
            OLD_DATACARD_CONTEXT when regenerating a project that still has OLD_TIER1_YAML_TABLE

    Returns:
        Prompt string for URSA agent; body copied verbatim from origin/main genesis_dc_agent.yaml_card_prompt
    """

    example_input = '''
        {
            "Field_A": {
                        "description": "this field is used for ....",
                        "visible": true,
                        "value": {
                            "field_B": {
                                "description": "this field is used for ....",
                                "visible": true,
                                "value": {
                                    "field_C": {
                                        "description": "this field is used for ....",
                                        "visible": true,
                                        "required": false,
                                        "mapping": null
                                        "type": string
                                        "options": null
                                        "length": null
                                        "required": false
                                        "value": ''
                                    },
                                    "field_D": {
                                        "description": "this field is used for ....",
                                        "visible": false,
                                        "required": false,
                                        "mapping": null
                                        "type": string
                                        "options": null
                                        "length": null
                                        "required": false
                                        "value": ''
                                    }
                                }
                            },
                            "field_E": {
                                "description": "this field is used for ....",
                                "visible": true,
                                "required": false,
                                "mapping": null
                                "type": int
                                "options": null
                                "length": null
                                "required": false
                                "value": ''
                            },
                            .....
                        }
                    },
            "Field_F": {
                "description": "this field is used for ....",
                "visible": false,
                "required": false,
                "mapping": null
                "type": int
                "options": null
                "length": null
                "required": false
                "value": ''
            }
        }
        '''

    example_output = '''
    {
        "Field_A.field_B.field_C": "extracted_for_field_C",
        "Field_A.field_B.field_D": "",
        "Field_A.field_E": number_value_for_field_E,
        "Field_F": "",
    }
    '''

    if old_datacard_dict is None:
        old_datacard_dict = {}
    if old_datacard_dict:
        input_datacard_string = f'''
        ### **OLD_DATACARD_CONTEXT** (previous datacard version)
        {old_datacard_dict}
        '''

        input_context_string = '''
        **OLD_DATACARD_CONTEXT** is a dict of fields and values from a previous datacard version. 
        These values can be useful if the field keys match the keys in **FLATTENED_FIELDS_INPUT**

        Specifically, the fields starting with 'provenance.source_data' appear in both **OLD_DATACARD_CONTEXT** and **FLATTENED_FIELDS_INPUT**.
        If there is a value for those fields in **OLD_DATACARD_CONTEXT**, use those in **FLATTENED_FIELDS_INPUT**.

        Same thing with 'accessibility.dataset_scale.compressed_bytes' and 'accessibility.dataset_scale.uncompressed_bytes' which appear in 
        **OLD_DATACARD_CONTEXT** and **FLATTENED_FIELDS_INPUT**. If they have values in **OLD_DATACARD_CONTEXT**, use them in **FLATTENED_FIELDS_INPUT**.
        '''

    prompt = f'''
        You are an expert agent designed to extract technical information about a dataset and complete associated fields with precise, structured entries.
        The input context string is essentially a table of relevant dataset information with additional intermediate meta logs from previous URSA output.
        The additional yaml input and context dictionary contains all fields that need to be completed with description and if they are required.
        
        # INPUTS
        ### **CONTEXT_INFORMATION** (from previous URSA output)
        {datasheet_text}

        ### **CONTEXT_INFORMATION_QUESTIONS**
        {datasheet_questions}

        {input_datacard_string if old_datacard_dict else ""}

        ## **YAML_INPUT_WITH_CONTEXT**
        {datacard_dict}

        ### **REFERENCE_GUIDE**
        {reference_guide}

        ## **FLATTENED_FIELDS_INPUT**
        {flattened_fields}

        # INPUT INFORMATION:
        **CONTEXT_INFORMATION** is a string of dataset info in a tabular format.

        **CONTEXT_INFORMATION_QUESTIONS** is a dict mapping certain columns from **CONTEXT_INFORMATION** to their actual questions for better context.

        **YAML_INPUT_WITH_CONTEXT** is a nested dict of all YAML fields in a machine readable format. All fields have a description, visible, and value sub-fields. 
        Only leaf nodes (the most nested fields who actually have a scalar or list value) have additional sub-fields such as mapping, type, options, length, and required.
        The parent fields (non-leaf nodes) can be identified by their value sub-field being a dict -- indicating a child node. 

        **REFERENCE_GUIDE** is a large string with detailed descriptions of each field and provides more context on the YAML structure.

        **FLATTENED_FIELDS_INPUT** is a dict of all leaf-node fields from **YAML_INPUT_WITH_CONTEXT**. 
        Each leaf node's value is a nested dict with 2 keys: required and visible.
        Each of their respective value is a bool of true/false. Ex: fieldA: {{required: true, visible: false}}

        {input_context_string if old_datacard_dict else ""}

        # TASK
        Complete values for all YAML leaf-node fields from **YAML_INPUT_WITH_CONTEXT** with precise, structured answers. 
        Only generate the value for leaf-node fields whose sub-field 'visible'=True. DO NOT generate value for fields whose sub-field 'visible'=False.

        Use the **CONTEXT_INFORMATION** {"and **OLD_DATACARD_CONTEXT**" if old_datacard_dict else ""} as dataset info context. 
        Use **REFERENCE_GUIDE** and each field's 'description' sub-field for more information about that field.

        # INSTRUCTIONS:
        - For each key in **YAML_INPUT_WITH_CONTEXT** whose value is not a nested dictionary (leaf node field), extract info to complete its value.
        - Use a key's "description" sub-field as reference for what information must be extracted. Many fields have more description in the **REFERENCE_GUIDE**
        - If a key's 'visible' sub-field is set to false, DO NOT generate an answer for its value. Just leave that field's value empty in the output JSON.
        - **REFERENCE_GUIDE takes precedence** for understanding conditional requirements and "one-of" relationships.
        - Extract the **most specific yet complete value** present using the **CONTEXT_INFORMATION** {"and **OLD_DATACARD_CONTEXT**" if old_datacard_dict else ""} 
          with only necessary info and be concise.
        - At minimum, extract values for all fields that whose `required` sub-field is True.
        - **REMEMBER:** None, NA, and Not provided mean different things:

            --`None` implies that no entries are present for the field (usually specified in the text);
            --`Not provided` implies that the entry for this field probably exists but is not provided in the given text;
            --`NA` implies the field itself is not applicable in the context of the particular dataset.
        - **DO NOT HALLUCINATE**. ONLY fill in values that are present in the context. If no matching value, leave that field value empty.
        - Return your output in **structured JSON** described below.
        - **DO NOT** include ANY verbose commentary, explanations, or text not corresponding to a field value.
        - Strictly follow one standard in terms of capitalization or choices for a categorical variable or value. DO NOT change structure of a key's name.
        - If the sub-field type=dropdown for a leaf-node key in **YAML_INPUT_WITH_CONTEXT**, its generated value MUST come from the list in the sub-field 'options'.
          'options' is the list of valid answers for that key. 
          If 'options' is not null, ensure that the completed/filled-in value for the key is one of the choices in the list.
          If the value for that key cannot be filled in, select No/None/Unknown/Other/Not_applicable, or a choice from the options list that best matches an empty value.
        
        # EXTRA TASK
        - The field 'governed_use.compliance.doe_data_management_plan' has visible=False, but generate an answer using the 's2.3' column in **CONTEXT_INFORMATION**.
          If the value in 's2.3' mentions the Department of Energy or DoE, then set this field's answer to 'Yes'. 
          If 's2.3' is not empty and does NOT mention the Department of Energy or DoE, set this field's answer to 'not_applicable'. 
          If 's2.3' is empty, set this field's answer to 'unknown'. The field MUST have a value.
        - The field 'governed_use.compliance.irb_approved' has visible=False, but generate an answer using the 's4.8', 's4.10', 's4.11', 's4.12', 's4.13', 's4.14'
          columns from **CONTEXT_INFORMATION**. If the combined values for all those columns indicate there were human subjects in this dataset and consent was 
          obtained, set this field's answer to 'Yes'. If there were human subjects but consent was unclear, set this field's answer to 'No'. If empty or no human
          subjects, set this field's answer to 'not_applicable'.

        # CRITICAL NOTES:
        - EACH ANSWER MUST BE UNIQUE: Every field should have a distinct answer tailored to that question.
          If multiple questions relate to similar themes, rephrase and focus each answer appropriately.
        
        # Example Input (JSON)
        - Example note: field_A.field_B.field_D has visible=False, so its value in the final output JSON should be empty.
        {example_input}

        OUTPUT FORMAT:
        Output should be a valid JSON that has the EXACT SAME keys in **FLATTENED_FIELDS_INPUT**. 
        IF A FIELD DOES NOT HAVE AN EXTRACTED VALUE OR HAS VISIBLE=FALSE in **FLATTENED_FIELDS_INPUT** IT SHOULD STILL BE A KEY IN THE OUTPUT JSON.
        Keys/leaf nodes who have an extracted info (only if visible=True) should have a filled value. Otherwise, the value should be an empty string.

        NOTE: For leaf node fields with extracted values, ensure the generated value's python type matches that field's 'type' sub-field. 
        
        - If type=string, the value MUST be a string. 
        - If type=dropdown, the value MUST be a string. NOT a list. ONLY ONE CHOICE from the 'options' sub-field list should be the value.
          Ex: if field_G is type=dropdown and options=["hello", "world", "okay"] the value can be "hello". NOT ["hello", world"]. NOT ["hello"]
        - If type=int, the value should be a number. 
        - If type=list, the value should be a list of strings where the list length CANNOT exceed the number in sub-field 'length'.
          ex: if field_G is type=list and length=3 and info could be extracted to fill it in, the list MUST NOT be longer than 3 elements. 

        For all nested keys, the keys in this JSON should use dot notation to represent the actual structure. 
        That is how **FLATTENED_FIELDS_INPUT** is structured.
        Ex: if field_C is under field_B which is under field_A, field_C in the JSON will be "field_A.field_B.field_C" : value_for_field_C

        Each key should be in dot notation format with the value a representation of the extracted info. If no value, then should be empty string.

        **FLATTENED_FIELDS_INPUT** has {len(flattened_fields)} keys so the output JSON MUST have {len(flattened_fields)} keys too.

        ### Example Output (JSON):
        {example_output}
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
        old_datacard_dict: Optional previous datacard row (database.get_old_tier1_dict)

    Returns:
        Dict with TIER1_YAML_TABLE key containing the validated model output
    """
    datasheet_string = datasheet.to_string(index=False)

    # Prompt only needs required/visible per field; the full leaf dicts would duplicate
    # YAML_INPUT_WITH_CONTEXT and bloat the prompt. Validation below needs the full dicts.
    flattened_fields_no_value = {
        field_name: {
            key: value
            for key, value in field_config.items()
            if key in ["required", "visible"]
        }
        for field_name, field_config in flattened_fields.items()
    }

    yaml_prompt = yaml_card_prompt(
        datasheet_string,
        datasheet_questions,
        datacard_dict,
        flattened_fields_no_value,
        tier1_cards["card_reference"],
        old_datacard_dict
    )
    yaml_payload = run_ursa_agent(chat_agent, yaml_prompt)

    # raises ValueError on an empty/non-dict response or any key mismatch (origin/main behavior)
    yaml_payload = validate_model_output(yaml_payload, flattened_fields)

    return {TIER1_YAML_TABLE: yaml_payload}


def complete_preset_datacard_values(
    datacard_dict: dict,
    flattened_fields: dict[str, dict[str, Any]],
    tier1_dict: dict[str, Any],
    project_id: int
) -> dict[str, Any]:
    """
    Fill breakdown defaults, MAVEN run metadata, and list shapes into validated model output.

    Port of origin/main app.complete_preset_datacard_values (st.error/st.stop -> ValueError).

    Args:
        datacard_dict: Parsed genesis_v2.0_breakdown.yaml
        flattened_fields: database.flattened_tier1_fields(datacard_dict)
        tier1_dict: Validated model output (validate_model_output), one key per flattened field
        project_id: Project ID

    Returns:
        tier1_dict with defaults filled, list leaves holding only non-empty items (no padding;
        the UI form adds/removes items), and every field under a list-type parent section
        (length > 1) wrapped as a one-item list
    """
    # first fill default values for any dataset
    for field_name, flattened_dict in flattened_fields.items():
        leaf_value = flattened_dict["value"]
        # identify which leaf nodes are lists and clean them up
        if flattened_dict["type"] == "list":
            if tier1_dict[field_name] in ("", None):
                tier1_dict[field_name] = []
            elif isinstance(tier1_dict[field_name], list):
                tier1_dict[field_name] = [x for x in tier1_dict[field_name] if x not in (None, "")]
            else:
                raise ValueError(f"{field_name} value in AI model output must be empty string or list, "
                                 f"got {tier1_dict[field_name]!r}. Re-run Tier 1 extraction.")
        elif flattened_dict["type"] == "dropdown" and tier1_dict[field_name] not in ("", None) and flattened_dict["visible"]:
            val = tier1_dict[field_name]
            if isinstance(val, list):
                val = val[0] if val else ""
            tier1_dict[field_name] = val if val in flattened_dict["options"] else ""
        elif tier1_dict[field_name] in ("", None):
            tier1_dict[field_name] = leaf_value

    # now fill values specific to this maven run with this dataset
    datacard_filename = to_snake_case(get_project_info(project_id).long_title) + DATACARD_SUFFIX
    today_date = date.today().isoformat()
    if "AI_MODEL" not in os.environ:
        raise ValueError("AI_MODEL is not set; configure MAVEN AI settings before Tier 1 extraction")
    ai_model_name = os.environ["AI_MODEL"].removeprefix("openai:")
    match = re.search(r"\d.*", ai_model_name[5:])
    model_version = match.group() if match else ""
    ursa_version = version("ursa-ai")
    dataset_specific_values = {
        "discoverability.datacard.filename": datacard_filename,
        "discoverability.datacard.id.value": datacard_filename,
        "discoverability.datacard.created_date": today_date,
        "discoverability.datacard.updated_date": today_date,
        "discoverability.datacard.change_log.change_date": today_date,
        "discoverability.datacard.created_by.contribution_date": today_date,
        "discoverability.datacard.created_by.creator.ai_model.name": ai_model_name,
        "discoverability.datacard.created_by.creator.ai_model.version": model_version,
        "discoverability.datacard.created_by.creator.ai_model.accessed_date": today_date,
        "discoverability.datacard.created_by.creator.software.version": ursa_version,
    }
    for field_name, new_value in dataset_specific_values.items():
        if field_name not in tier1_dict:
            raise ValueError(f"{field_name} not in AI model generated output. Re-run Tier 1 extraction.")
        tier1_dict[field_name] = new_value

    # now identify which parent fields are lists and make all their children lists too
    list_parents = flattened_tier1_fields(datacard_dict, parent_lists=True)
    for key, value in tier1_dict.items():
        for parent_name in list_parents:
            if key.startswith(parent_name + "."):
                tier1_dict[key] = [value]
                break
    return tier1_dict


def complete_optional_fields(
    flattened_yaml_dict: dict[str, Any],
    project_id: int,
    hpc_move: bool = False,
    hpc_campaign_path: Optional[str] = None,
    hpc_name: Optional[str] = None
) -> dict[str, Any]:
    """
    Fill optional fields left empty by the user, plus HPC location fields when moving data.

    Port of origin/datacard_v2_final app.complete_optional_fields (st.error/st.stop -> ValueError).

    Args:
        flattened_yaml_dict: Flattened datacard dict
        project_id: Project ID
        hpc_move: If True, also fill HPC campaign location / DSI repository fields
        hpc_campaign_path: Campaign data path (required when hpc_move)
        hpc_name: HPC system name (required when hpc_move)

    Returns:
        flattened_yaml_dict with values filled where the user left them empty
    """
    dataset_specific_values = {
        "governed_use.compliance.doe_data_management_plan": "",
        "governed_use.compliance.osti_elink2_metadata_compliant": "",
        "governed_use.compliance.irb_approved": "",
    }

    if hpc_move:
        if hpc_campaign_path is None or hpc_name is None:
            raise ValueError("hpc_campaign_path and hpc_name are required when hpc_move=True")
        today_date = date.today().isoformat()
        dsi_py_version = version("dsi-workflow")
        dataset_specific_values = {
            **dataset_specific_values,
            "accessibility.access.current_location": hpc_campaign_path,
            "accessibility.access.intended_repositories.name": f"DIANA {hpc_name} Campaign",
            "accessibility.access.intended_repositories.access_level": "Controlled",
            "accessibility.access.intended_repositories.is_primary": "Yes",
            "accessibility.access.intended_repositories.date_deposited": today_date,
            "accessibility.access.intended_repositories.data_services.name": "DSI",
            "accessibility.access.intended_repositories.data_services.endpoint": "pip install dsi-workflow",
            "accessibility.access.intended_repositories.data_services.authentication": "Certificate",
            "accessibility.access.intended_repositories.data_services.version": dsi_py_version,
        }

        # update datacard file name in the datacard itself
        datacard_filename = to_snake_case(get_project_info(project_id).long_title) + DATACARD_SUFFIX
        flattened_yaml_dict["discoverability.datacard.filename"] = datacard_filename
        flattened_yaml_dict["discoverability.datacard.id.value"] = datacard_filename

    for key, value in dataset_specific_values.items():
        if key not in flattened_yaml_dict:
            raise ValueError(f"{key} not in Tier 1 datacard. Re-run Tier 1 extraction.")
        # only overwrite if user left empty
        if flattened_yaml_dict[key] is None or flattened_yaml_dict[key] in ("", []):
            flattened_yaml_dict[key] = value

    return flattened_yaml_dict


def apply_field_mappings(tier1_dict: dict[str, Any], flattened_fields: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """
    Copy values into fields whose breakdown "mapping" points at another field
    (e.g. datacard.sensitivity.* mirrors discoverability.sensitivity.*).

    Args:
        tier1_dict: Flattened datacard dict
        flattened_fields: database.flattened_tier1_fields(datacard_dict)

    Returns:
        tier1_dict with mapped fields overwritten
    """
    for field_name, field_val_dict in flattened_fields.items():
        if field_val_dict["mapping"] is not None:
            tier1_dict[field_name] = tier1_dict[field_val_dict["mapping"]]
    return tier1_dict


def move_into_group(data: dict[str, Any], original_key: str, group_key: str) -> None:
    """
    Move a list-valued field under a list-type parent into a list of per-item dicts, in place.

    "a.authors.person.given_name": [x, y] with group "a.authors.person" becomes
    "a.authors.person": [{"given_name": x}, {"given_name": y}]. The path below the group is
    kept nested ("affiliation.name" -> {"affiliation": {"name": ...}}); v2_final kept only
    the last segment, which dropped "affiliation" from the written YAML.

    Args:
        data: Flattened datacard dict (modified in place; group inserted at the first child's position)
        original_key: Dot-path of the child field
        group_key: Dot-path of its list-type parent
    """
    value = data[original_key]
    relative_path = original_key[len(group_key) + 1:].split(".")

    def set_nested(item, val):
        for part in relative_path[:-1]:
            item = item.setdefault(part, {})
        item[relative_path[-1]] = val

    if group_key in data:
        # Group already exists.
        for index, val in enumerate(value):
            set_nested(data[group_key][index], val)
        data.pop(original_key)
        return

    # Create the group at the original key's current position.
    rebuilt = {}
    for key, current_value in data.items():
        if key == original_key:
            rebuilt[group_key] = [{} for _ in range(len(current_value))]
            for index, val in enumerate(current_value):
                set_nested(rebuilt[group_key][index], val)
        else:
            rebuilt[key] = current_value

    data.clear()
    data.update(rebuilt)


class LeafListDumper(yaml.SafeDumper):
    """Dump lists of scalars in flow style ([a, b]) and lists of dicts in block style."""


LeafListDumper.add_representer(
    list,
    lambda dumper, value: dumper.represent_sequence(
        "tag:yaml.org,2002:seq",
        value,
        flow_style=all(
            not isinstance(item, (dict, list, tuple))
            for item in value
        ),
    ),
)


def write_tier1_datacard(
    project_id: int,
    output_file: str,
    hpc_name: Optional[str] = None,
    hpc_campaign_path: Optional[str] = None
) -> None:
    """
    Write the Tier 1 v2.0 datacard YAML from the project's datacard table.

    Port of origin/datacard_v2_final app.generate_tier1_datacard. HPC args are passed to
    complete_optional_fields by keyword; v2_final passed them positionally in swapped order.

    Args:
        project_id: Project ID
        output_file: Destination YAML path
        hpc_name: HPC system name; when set, HPC location fields and ResourceURI are added
        hpc_campaign_path: Campaign data path (required with hpc_name)
    """
    flattened_fields_dict = get_tier1_dict(project_id)
    if not flattened_fields_dict:
        raise ValueError(f"Tier 1 datacard table not found for project {project_id}. Run Tier 1 extraction first.")

    if hpc_name is not None:
        flattened_fields_dict = complete_optional_fields(
            flattened_fields_dict, project_id, hpc_move=True,
            hpc_campaign_path=hpc_campaign_path, hpc_name=hpc_name
        )

    # reformat leaf nodes that are in parent list
    datacard_dict = yaml.safe_load(GENESIS_DATACARD_BREAKDOWN_V2.read_text(encoding="utf-8"))
    list_parents = flattened_tier1_fields(datacard_dict, parent_lists=True)
    for original_key in list(flattened_fields_dict.keys()):
        for parent_name in list_parents:
            if original_key.startswith(parent_name + "."):
                move_into_group(flattened_fields_dict, original_key, parent_name)
                break

    yaml_portion = {}
    for flattened_key, value in flattened_fields_dict.items():
        keys = flattened_key.split(".")
        current = yaml_portion

        for key in keys[:-1]:
            current = current.setdefault(key, {})

        current[keys[-1]] = value

    front_matter = {
        **({"ResourceURI": f"{hpc_name}:{hpc_campaign_path}"} if hpc_name is not None else {}),
        **yaml_portion,
    }

    with open(output_file, "w", encoding="utf-8") as f:
        yaml.dump(front_matter, f, Dumper=LeafListDumper, default_flow_style=False, sort_keys=False)


def save_tier1_metadata(
    project_id: int,
    tier1_dict: dict[str, Any],
    flattened_fields: dict[str, dict[str, Any]]
) -> Path:
    """
    Persist a Tier 1 datacard: apply mappings and optional defaults, save the table, write the YAML file.

    Same steps as the UI form save in origin/datacard_v2_final; shared by UI, CLI and MCP.

    Args:
        project_id: Project ID
        tier1_dict: Flattened datacard dict
        flattened_fields: database.flattened_tier1_fields(datacard_dict)

    Returns:
        Path of the written datacard YAML (get_datacard_path)
    """
    tier1_dict = apply_field_mappings(tier1_dict, flattened_fields)
    tier1_dict = complete_optional_fields(tier1_dict, project_id)
    save_tier1_dict(project_id, tier1_dict)

    datacard_path = get_datacard_path(project_id)
    write_tier1_datacard(project_id, str(datacard_path))
    return datacard_path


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
        old_datacard_dict: Optional previous datacard row (database.get_old_tier1_dict) for migration

    Returns:
        Tier1Result whose yaml_output is the completed flattened datacard dict (not yet persisted;
        see save_tier1_metadata / database.save_tier1_dict)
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

    # Load question context (ID → full question text)
    datasheet_questions = get_all_questions_dict()

    # Remove agent metadata columns (not needed for extraction - reduces prompt size by 50%)
    # agent_meta contains autofill conversation logs, user_clarifications contains followup Q&A
    df = df.drop(columns=[col for col in AGENT_META_COLUMNS if col in df.columns], errors='ignore')

    # Run Tier 1 extraction with question context and optional old datacard (migration)
    yaml_result = run_tier1_yaml(
        chat_agent, df, datasheet_questions, datacard_dict, tier1_cards, flattened_fields, old_datacard_dict
    )
    yaml_output = yaml_result[TIER1_YAML_TABLE]

    yaml_output = complete_preset_datacard_values(datacard_dict, flattened_fields, yaml_output, project_id)

    return Tier1Result(
        yaml_output=yaml_output,
        markdown_output="",  # v2.0 datacard is YAML only
        tables={}
    )


def extract_and_save_tier1_metadata(project_id: int) -> Path:
    """
    Extract and persist the Tier 1 datacard (CLI `tier1 extract`, MCP maven_extract_tier1).

    A project that still has OLD_TIER1_YAML_TABLE is regenerated with that row as
    OLD_DATACARD_CONTEXT; the old tables are archived only after the new datacard is saved,
    so a failed run migrates again next time (origin/main migration).

    Args:
        project_id: Project ID

    Returns:
        Path of the written datacard YAML
    """
    flattened_fields, tier1_cards, datacard_dict = load_tier1_templates()
    old_datacard_dict = get_old_tier1_dict(project_id)

    result = extract_tier1_metadata(project_id, datacard_dict, tier1_cards, flattened_fields,
                                    old_datacard_dict=old_datacard_dict or None)
    datacard_path = save_tier1_metadata(project_id, result.yaml_output, flattened_fields)

    if old_datacard_dict:
        archive_old_tier1_tables(project_id)
    return datacard_path


def get_datacard_path(project_id: int) -> Path:
    """
    Path of the project's v2.0 datacard YAML file.

    Same naming convention as hpc_operations.move_to_hpc (which writes its own copy into the
    data folder) and database.delete_project (which removes this file).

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
