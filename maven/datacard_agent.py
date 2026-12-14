"""LLM support for user-supplied findability datacard templates.

The template is flattened before it reaches this module so that a response can
be stored in a database table without making assumptions about its YAML shape.
"""

from typing import Any

import pandas as pd

from maven.ursa_utils import run_ursa_agent
from ursa.agents.chat_agent import ChatAgent


def input_datacard_prompt(
    datasheet: pd.DataFrame,
    datasheet_questions: dict[str, str],
    flattened_template: dict[str, Any],
    reference_guide: str,
    agent_details: str,
) -> str:
    """Build the schema-agnostic prompt used for an uploaded template."""
    return f"""
You are completing a user-supplied findability datacard from a MAVEN
datasheet.  Return only a JSON object.

## Datasheet context
{datasheet.to_string(index=False)}

## Datasheet questions
{datasheet_questions}

## Datacard template, flattened to dotted leaf paths
{flattened_template}

## Reference guide for template fields
{reference_guide}

## Task
{agent_details}

Output should be a JSON with {len(flattened_template)} keys, one for each dotted path in the flattened template.
"""


def run_input_datacard(
    chat_agent: ChatAgent,
    datasheet: pd.DataFrame,
    datasheet_questions: dict[str, str],
    flattened_template: dict[str, Any],
    reference_guide: str,
    agent_details: str,
) -> dict[str, Any]:
    """Ask the configured agent to complete an arbitrary YAML/JSON template."""
    return run_ursa_agent(
        chat_agent,
        input_datacard_prompt(
            datasheet,
            datasheet_questions,
            flattened_template,
            reference_guide,
            agent_details,
        ),
    )
