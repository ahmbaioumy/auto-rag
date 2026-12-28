# G4 manual and glossary draft (S-A)

The settings screen itself belongs to G8. Until the three router settings below are added to the kit schema they cannot be edited.

## Asking questions

- Ask in English. Names in another language may be put in double quotes.
- Name the measure you want, for example "What is AHT?". Two measures may be asked together.
- "excluding X" leaves X out. "AHT guide" or "definition of AHT" asks for the document text, not the number.
- A measure followed by a number ("AHT 90 seconds") is read as a value you supply, not as a request for the stored value.
- To change a calculation setting, write `name=number` or "name number". Only settings the active pack lists are accepted.

## What you may be told

- You are not allowed to see this data, or your permissions changed while the answer was prepared.
- A number could not be confirmed against the data, so it was not shown.
- Some of the data could not be checked safely (a column of an unknown type).

## Settings

| Setting | Meaning | Default and recommended | Status |
|---|---|---|---|
| `verifier.timeout_ms` | Longest time to check an answer | 5000 | exists |
| `verifier.decimal_abs_tol` | Rounding difference allowed for decimals | 0.005 | exists |
| `verifier.percent_abs_tol` | Rounding difference allowed for percentages | 0.0005 | exists |
| `privacy.mask_customer_data` | Hide customer data | on | exists |
| `retrieval.final_top_k` | Most passages shown as evidence | schema default | exists |
| Words that ask for document text | guide, definition, document, quote, policy, evidence | same | pending |
| Words that exclude a measure | excluding, except, without, not | same | pending |
| Words ignored when searching | common words such as "the", "what" | same | pending |

## Glossary

- Passage: a short piece of a saved document shown as evidence.
- Claim: one number in an answer, tied to the query rows it came from.
- Plan certificate: the record of which tables and calculations produced a number.
- Row rule: which rows of a table a role may see.
- Access version: a counter that rises on every permission change; older saved answers are dropped.
