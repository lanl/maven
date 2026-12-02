# Provenance of the Genesis v2.0 breakdown

This folder records how each field of the official Genesis datacard v2.0 template became the breakdown file
MAVEN uses (`maven/metadata_template/genesis_v2.0_breakdown.yaml`). Every change is logged per field and per
round, labeled `scripted` (made by `generate_breakdown.py` from its config) or `human` (edited by hand), with a
one-sentence description, where it is written down, and why, when a source says why.

The point is to keep the reasoning behind the hand edits, which is not scriptable, so the next datacard
version can reuse it instead of asking the same people again.

## Files

| File | What it is |
|---|---|
| `genesis_v2.0_provenance.json` | **The log.** One entry per field per round: `description`, `documented_in` (checked quote of where the change is written down), `reason` (only if a source says why, else `"not recorded"`), `reason_source`, `decided_by`; for a reason nobody wrote down, `inferred_reason` with `evidence` and `confidence`. `reason_added_by` names the group of `reasons_v2.0.yaml` that added the reason. |
| `reasons_v2.0.yaml` | Reasons added after the LLM run: people's answers (recorded, quote checked) and inferred reasons (with evidence and confidence). |
| `vedant_answers_2026-12-02.md` | Vedant's answers to the four open questions, word for word (a source for `reasons_v2.0.yaml`). |
| `genesis_v2.0_diff.json` | The raw field-by-field diff the log is built from: `steps` (counts per round) and `fields` (path -> list of changes, with `step`, `label`, `by`, `commit`, `date`, and the attributes from -> to). |
| `versions_v2.0.yaml` | The chain of versions (v0 to v8, below) and which rounds are scripted or human. |
| `provenance_prompt.md` | The prompt given to the LLM to write the descriptions and reasons. |
| `questions_for_vedant_v2.0.md` | The changes no source explained, the questions asked about them, and the answers (closed). |

The scripts are one folder up, next to the generator they reuse: `build_provenance_diff.py`,
`annotate_provenance.py`, `test_provenance.py`. The original template is `../templates/genesis_datacard_v2.0.0_original.yaml`.

## The version chain

| Version | Source | Round into it |
|---|---|---|
| v0_genesis_original | official template, `data-cards-v2.0.0.zip` | |
| v1_vedant_template | Vedant's edited template (`b2ef047`) | human, Vedant: 7 fields |
| v2_handoff_1 | `5b6419e`, 2026-11-09 | scripted: 516 fields (380 converted, 130 removed, 6 added) |
| v3_handoff_2 | `fe84c6f`, 2026-11-09 (= generator output at `86cb0b6`) | scripted: 234 fields (mostly Vedant's review decisions, applied through the config) |
| v4_vedant_manual_1112 | `3ed9af6`, 2026-11-12 | human, Vedant: 8 |
| v5_vedant_manual_1123 | `f14346b`, 2026-11-23 | human, Vedant: 1 |
| v6_ryan_descriptions_1125 | `75c66f4`, 2026-11-25 | human, Ryan: 229 (descriptions rewritten) |
| v7_vedant_descriptions_1127 | `d9c60c7`, 2026-11-27 | human, Vedant: 40 |
| v8_final | `1477764`, 2026-11-27 | human, Vedant: 5 (`reusability.integrity` added back) |

`56fe00e` only renamed the file and is skipped. In total 516 fields changed, 1,040 changes.

## How to read an entry

Search the JSON for a field path, e.g. `reusability.integrity.checksum_available`. Each key is
`<field> | <from> -> <to>`; a field changed in several rounds has several entries. For the raw values, look up
the same field in `genesis_v2.0_diff.json`.

What the reasons look like in v2.0: 838 of the 1,040 changes have a checked `documented_in` quote. The LLM
found a written reason for only 29, all in the scripted rounds (config comments): the sources for the hand edits
say what was done, not why. After asking Vedant and adding Ryan's commit message, every hand edit (290) has a
reason: 253 recorded (282 in total with the scripted ones) and 37 inferred with high confidence. An inferred
reason is never put in `reason`.

Quotes are checked by code: a quote that is not found word for word in the named source is dropped, and so is a
"reason" that is only the field's own help text. The LLM is told never to infer a reason.

## How to rebuild it

From `tools/breakdown_gen/` (the LLM settings are MAVEN's, in `~/.maven_config/ai_api_keys.txt`):

```bash
python build_provenance_diff.py provenance/versions_v2.0.yaml          # -> provenance/genesis_v2.0_diff.json
python annotate_provenance.py provenance/genesis_v2.0_diff.json \
    --sources config_v2.0.yaml "Genesis Datacard changes.docx" v2.0_manual_decisions.md \
              provenance/vedant_answers_2026-12-02.md \
    --reasons provenance/reasons_v2.0.yaml
                                                                       # -> provenance/genesis_v2.0_provenance.json
python test_provenance.py
```

`Genesis Datacard changes.docx` (Vedant's notes on his edits) and `v2.0_manual_decisions.md` (Ryan's decision
notes) are not in the repository; ask Ryan or Vedant for them. The commit messages are read from git.

`annotate_provenance.py` skips entries already in the output and only re-applies the quote checks to them (no
LLM call), so an interrupted run resumes. New answers from people go into a sources file and a group in
`reasons_v2.0.yaml`; re-running applies them (no LLM call). To have the LLM redo some entries, delete their keys
from the JSON and run it again. `--dry-run` prints the
first prompt; `--step v8_final` limits the run to one round. The full v2.0 run is 42 LLM calls.

## How to use it for the next datacard version

1. **Scripted decisions carry over by themselves.** They live in `config_v2.0.yaml` (`exclude`, `hidden`,
   `overrides`, ...). Copy it to `config_<new>.yaml`, point it at the new template and run
   `generate_breakdown.py`; check its review report for fields the config no longer matches.
2. **Human decisions come from this log.** Give an LLM the generated breakdown for the new version and the
   `human` entries of `genesis_v2.0_provenance.json`, and ask it to propose the same edits where the field
   still exists and the reason still applies, quoting the entry it follows. A person reviews the proposals.
   Edits that keep coming back are better moved into the config, so they become scripted. (There is no script
   for this step yet; the prompt in `provenance_prompt.md` is a starting point.)
3. **Log the new round too.** Copy `versions_v2.0.yaml` to `versions_<new>.yaml`, list the new versions and
   rounds, and run the two scripts above, so the next version has its own provenance.
