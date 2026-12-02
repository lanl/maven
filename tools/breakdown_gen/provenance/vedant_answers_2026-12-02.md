# Vedant's answers on the v2.0 breakdown changes (2026-12-02)

Questions sent by Ryan on 2026-12-01; answers copied word for word. Used as a source by
`reasons_v2.0.yaml`.

Q1. Lists made single entries: in your template edit, seven list blocks became a single entry: change_log,
created_by, contact, identification.additional_ids, access.intended_repositories,
intended_repositories.data_services, and provenance.source_data. Why one entry instead of a list? Is it the
same reason for all seven (e.g. MAVEN only creates the first version of a datacard)?

A1 (Vedant): Yes

Q2. "Required if you add …" removed: on 11-27 you removed this prefix from the sub-field descriptions of
additional_contacts.person, facilities.name, related_resources.software, related_resources.ai_models and
rights_release_records.agreement_type. Was it too long or confusing, or was it because MAVEN can't actually
enforce "required once an entry is added"?

A2 (Vedant): Yes

Q3. Length 2: related_resources.software and ai_models now show 2 entries instead of 3. Why 2?

A3 (Vedant): The list lengths are just different based on the actual field. There probably won't be 3
software/ai models used for example

Q4. reusability.integrity: it was on your list of fields to drop, then on 11-27 you added it back, hidden,
with checksum_available = No in every datacard. Why add it back, and is "No" because MAVEN doesn't compute
checksums?

A4 (Vedant): Martha Dix asked to add it back as a hidden field with a default value of No. Maven doesn't
compute check sums, but once the tier 2 metadata extraction code is integrated, it will be able to do that
