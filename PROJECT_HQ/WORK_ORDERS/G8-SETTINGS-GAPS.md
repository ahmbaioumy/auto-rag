# G8 settings gaps and display proposals (UNTESTED)

No concrete default value or recommended value is supplied for these 13 settings. These proposed page texts do not change the schema.

- app.today_override — Missing default correct: Yes; testing only, so normal use leaves it empty. Proposed recommendation text: “Leave empty in normal use; only set for testing.”
- network.client_token — Missing default correct: Yes; generated at install. Proposed recommendation text: “Generated at install; no administrator recommendation.”
- sources.documents_watch_folder — Missing default correct: Yes; the shared folder depends on the customer. Proposed recommendation text: “Choose the shared folder the app should watch.”
- documents.authoritative_folder — Missing default correct: Yes; the official definitions folder depends on the customer. Proposed recommendation text: “Choose the folder containing official definitions; limit write access.”
- auto_build.report_sql_folder — Missing default correct: Yes; optional and customer-specific. Proposed recommendation text: “Optional; choose a folder only when existing report queries should be used.”
- knowledge.business_profile — Missing default correct: Yes; supplied during setup. Proposed recommendation text: “Complete the industry and short business summary during setup.”
- model.model_file — Missing default correct: Yes; imported by the owner. Proposed recommendation text: “Choose an imported local model file when using the bundled runner.”
- model.endpoint_address — Missing default correct: Yes; only when another local model server is selected. Proposed recommendation text: “Set only when using another local model server.”
- model.company_api_url — Missing default correct: Yes; only when a company model service is selected. Proposed recommendation text: “Set only when using a company model service.”
- auth.users_connection — Missing default correct: Yes; legacy fixture setting, while normal accounts are local. Proposed recommendation text: “No recommendation for local accounts; leave empty.”
- roles.scope_column — Missing default correct: Yes; legacy fixture setting, while local accounts set scope on the Users screen. Proposed recommendation text: “No recommendation for local accounts; set each user's scope on the Users screen.”
- roles.scope_dimension — Missing default correct: Yes; available choices depend on what the build finds. Proposed recommendation text: “Choose one of the dimensions found by the build.”
- discovery.output_dir — Missing default correct: Yes; owner chooses where scan results are kept. Proposed recommendation text: “Choose a folder where scan results should be saved.”
