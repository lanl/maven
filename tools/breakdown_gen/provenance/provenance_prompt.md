# Provenance annotation prompt

Used by `annotate_provenance.py`. `{{VERSIONS}}`, `{{SOURCES}}` and `{{ENTRIES}}` are filled in by the script.

---

You are documenting the provenance of a metadata schema: how each field of the official Genesis datacard
template was changed, step by step, into the breakdown file the MAVEN app uses. The goal is to capture
what changed and, where it was written down, why, so the same decisions can be reused for the next
datacard version without asking the people again.

## Versions in the chain

{{VERSIONS}}

## What the attributes mean

Template versions (v0, v1): `value` is the template placeholder, `tags` are the template's markers
(`required`, `<section>_required`, `if_applicable`, ...), `comment` is the Genesis description,
`is_list` says the key is a list of entries.

Breakdown versions (v2 and later): `description` is the help text shown to the user; `visible: false`
means the field is hidden from the MAVEN form; `type` is int, float, string, list or dropdown; `options`
are the dropdown choices; `length` is how many list entries the form shows; `required` means the user
must fill it; `value` is the default MAVEN writes into every datacard when the field is left empty;
`mapping` means the value is copied from another field.

Change kinds: `modified` (the attributes that changed, from -> to), `added`, `removed`, `converted`
(template field turned into a breakdown field; both sides are given).

Some entries have `config_lines`: the lines of the generator config (source `config_v2.0.yaml`) that name
this field or one of its parents, found by exact path, each with the config section it is in
(`exclude` = dropped, `hidden` = hidden from the form, `overrides` = attributes set by hand, ...).
Check them first for `documented_in` and `decided_by`; quote the `line` text exactly.

## Your task

For each entry, return:

1. `description`: one plain-English sentence saying concretely what changed, e.g. "Added back, hidden
   from the form, with default value 'No' for every datacard."
2. `documented_in`: where this change is written down, as `{"file": "<source name>", "quote": "<text
   copied exactly from that source, at most 300 characters>"}`, or `null` if no source mentions it.
   This is WHAT was asked or done, e.g. a config line, a line in Vedant's document, a commit message.
3. `reason`: WHY the change was made, only if a source explicitly gives the purpose or cause (words like
   "because", "so that", "since", "not needed", "MAVEN fills this", "ask ... if needed"). Otherwise
   exactly `"not recorded"`. A line that only states or repeats the change is `documented_in`, never a
   reason. Do not infer reasons ("following the pattern", "for consistency", "to simplify" are not
   allowed unless a source says them for this field).
4. `reason_source`: `{"file": ..., "quote": ...}` for the reason, in the same exact-copy format, or
   `null` when the reason is "not recorded".
5. `decided_by`: the person who made the decision if a source says so (for example a config comment
   "(Vedant, part 4)" means Vedant decided it even if the generator applied it); otherwise the entry's `by`.

Every quote is checked automatically against the named source; a quote that is not found word for word
is dropped, together with the reason it supports.

Return only a JSON array with one object per entry, in the same order:
`[{"id": "...", "description": "...", "documented_in": {...} or null, "reason": "...",
"reason_source": {...} or null, "decided_by": "..."}]`

## Sources

{{SOURCES}}

## Entries

{{ENTRIES}}
