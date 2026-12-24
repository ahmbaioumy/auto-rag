# G4 new message ids (public, fixed before the blind run and freeze)
Decision: top PM 2026-12-22 (option A). Numbers checked free across master, g4, g5, g6, g9, the sealed clone and the kit (highest MSG-SEM in use = 06).
The strings file (kit) is edited only by the G4 builder: backup, restamp, check.

| Id | When | User sees (plain, no technical names) | Admin record (names the item and its type, never a value) |
|---|---|---|---|
| MSG-SEM-07 | The question uses a parameter name that the active pack does not declare | "I can't answer this question because it asks for a setting I don't know. Please ask your admin to check it." | "Refused: parameter `{parameter_name}` is not declared in pack `{pack_id}` version `{pack_version}`. No value was used." |
| MSG-SEM-08 | A measure or filter column has a type the engine does not know (fail closed) | "I can't answer this yet because some of the data could not be checked safely. Please ask your admin." | "Refused (fail closed): column `{table}.{column}` has unknown type `{column_type}`; nothing was computed." |
