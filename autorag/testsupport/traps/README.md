# Trap fixtures

`fixtures.py` makes two invented businesses from a fixed seed (contact centre, equipment hire), writes each as a SQLite
database, and holds the question list: per trap at least five trap questions and as many twins that must simply be
answered. Every key is calculated twice (Python over the rows, SQL over the database); `test_trap_fixtures.py` compares
them and proves that every trap is in the data.

Measurement: `python scripts/web/real_traps.py contact|hire PART/PARTS OUTPUT-FOLDER 8b` (workflow `words.yml`, branches
`ci/words-traps*`): the started app, the new Build, Publish, all questions in the chat, the first button taken.

Never to be used in prompts, examples or word lists.
