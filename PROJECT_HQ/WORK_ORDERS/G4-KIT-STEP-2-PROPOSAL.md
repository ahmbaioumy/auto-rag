# G4 kit step 2 - PROPOSAL (not applied; the kit is untouched)

Status: written by the S-B builder, claude-alt Sonnet, for PM approval. UNTESTED (code compiled only).
Rulings answered: (a) every content word must be explained; (b) one central versioned English language file, loaded by one module;
(c) own message id for "breakdown not supported".

## 1. Where it goes (kit survey)
- The kit has `config/strings.en.yaml` (user messages only), `config/default.yaml` + `config.schema.yaml` (settings, one per list - not wanted),
  and the pack glossary `domain/packs/<pack>/definitions.yaml -> glossary[]` (`term`, `synonyms_en`, ...).
- No lexicon file exists. Proposal: ONE new file `config/language.en.yaml` next to `strings.en.yaml` (add it to the kit MANIFEST;
  `check_kit` / `bundle --check` restamp as in kit step 1). Admin synonyms are NOT added there: they come from the pack glossary
  (`glossary[].term` + `glossary[].synonyms_en`), which the wiring passes to `Catalogue.glossary_terms`.
- Settings already in the kit and kept as they are (they are not new): `answer.text_cue_words`, `answer.exclusion_words`,
  `answer.search_ignore_words`. They are counted as "explained" words too.

## 2. Exact content of `config/language.en.yaml`
```yaml
# English language data for the answer path. One file, versioned. Edit only through a kit step; admins add their own words
# as synonyms in the pack glossary, never here. All words are lower case.
version: 1
# Words that ask for the newest data (the answer cache is bypassed).
latest_words: [latest, current, currently, now, newest, live, today]
# A grouping word followed by a word asks for a breakdown, which G4 does not build.
grouping_words: [by, per, each]
# Words after a grouping word that make it NOT a breakdown ("per cent" is a percentage).
grouping_exceptions: [cent]
# Grammar and question words that carry no filter or meaning of their own.
filler_words: [a, an, the, and, or, of, to, in, on, at, for, from, with, is, are, was, were, be, been, do, does, did, what, which,
  who, how, when, where, why, many, much, show, give, list, tell, report, return, me, my, our, we, you, it, its, this, that, these,
  those, there, has, have, had, can, could, will, would, please, all, any, across, during, over, between, period]
# Words about documents; they route to text and are explained in text and mixed questions.
document_words: [guide, definition, document, quote, policy, evidence, approved, retrieved, exact, identifier, text, say, says]
# Written after a number, they change its size or unit, so a verified number may not carry them.
magnitude_words: [k, m, mn, bn, grand, hundred, thousand, million, billion]
number_words:
  units: [zero, one, two, three, four, five, six, seven, eight, nine, ten, eleven, twelve, thirteen, fourteen, fifteen, sixteen,
    seventeen, eighteen, nineteen]            # position = value
  tens: [twenty, thirty, forty, fifty, sixty, seventy, eighty, ninety]   # (position + 2) * 10
  scales: [hundred, thousand]                 # fixed pair, in this order
  ambiguous: [hundreds, thousands, million, millions, billion, billions, trillion, trillions, dozen, dozens, half, quarter, third,
    double, triple, twice, thrice, couple, pair, none, nil, single]      # no single exact value: always refused
```

## 3. Loader design (written: `autorag/engine/language.py`)
- `load(path=None) -> Language`: reads the file beside `strings.en.yaml` through `ConfigService._read_yaml_dict`, validates (`version`
  int; every list non-empty strings; unit/ten/scale order checked at both ends), caches per process (restart after a kit edit).
  Missing file -> MSG-CFG-14, wrong shape -> MSG-CFG-15 / MSG-CFG-03. Fails closed; there is NO fallback list in code.
- Used by: `answer_verifier.py` (number words, cardinals, magnitude words; patterns built lazily on first use), `answer_engine.py`
  (latest words, breakdown test, filler/document words for the unexplained-word check). Nothing else reads English lists.
- `language.unexplained_words(question, phrases, words, explained)`: removes known phrases (metric aliases, glossary terms and
  synonyms, listed filter values, dimension ids, measure ids, parameter names, named identifiers), then every remaining word must be
  in `words` or accepted by `explained` (month names, via the verifier). Digit-only tokens are skipped; letter case never matters.
- Kit step must land before any test run: until `language.en.yaml` exists the answer path fails closed.

## 4. Rule (a) as built
Metric and mixed routes only, after the period/filter check: any leftover word -> MSG-SEM-09 naming the word(s); the same with an empty
or a filled catalogue and in any letter case ("AHT for billing" is refused naming `billing`; it is never answered as the total).
Over-refusal on clean builder-pack questions is measured later and fixed by glossary synonyms, never by ignoring words.
Every data answer also carries `scope` = MSG-SEM-11 (filters used, period used).

## 5. New message ids (exact text for `strings.en.yaml`, plain English, no technical names)
```yaml
  MSG-SEM-09: "I did not answer because I do not understand these words in your question: {words}. Please rephrase it, or ask your admin to add them to the glossary."
  MSG-SEM-10: "I can't break an answer down by group yet, so I did not answer. Ask for the overall number instead."
  MSG-SEM-11: "Filters used: {filters}. Period used: {period}."
  MSG-SEM-12: "none"
  MSG-SEM-13: "all dates"
```
(c) is MSG-SEM-10. 09 and 10 are refusals (user text, field `{words}` on 09 only). 11-13 build the scope line shown with every data answer.
Counts: messages +5 (251 -> 256); `test_g4_strings.py` field table gets `MSG-SEM-09: (words,)` and `MSG-SEM-11: (filters, period)`.

## 6. Lists still in code (phase 2, not moved; PM to decide)
`answer_verifier`: month names (`_MONTHS`/`_MONTH`), relative-period words (`_RELATIVE`), time units, currency words, count nouns.
`answer_router`: `_ENGLISH_WORDS` / `_FOREIGN_WORDS` of the language check. Moving them is mechanical with the same loader; kept out of this step
because they tie to calendar logic and the measured language test.

## 7. Kit step checklist
Backup (`_backup_before_G4/` rule), add `config/language.en.yaml`, add 5 strings, update MANIFEST, restamp with `build_v64_bundle.py --check`
route only, `check_kit`, `check_agent_skills`, then run the G4 unit tests (PM order).
