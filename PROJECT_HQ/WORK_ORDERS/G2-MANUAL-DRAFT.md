# G2 manual and glossary draft (plain English)

Source note: the kit has no built-in manual file yet. The only glossary today is the report glossary in `config/strings.en.yaml` (`MSG-REP-GLT-*` / `MSG-REP-GLD-*`). This draft is the source text for the in-app manual (settings page is G7). Values below match `config/config.schema.yaml` and `config/default.yaml`.

## The 9 new settings

| Setting | What it does (plain words) | Default |
|---|---|---|
| auto_build.sensitive_name_patterns | Extra words in a column name (for example a local-language word for "ID number") that make the scan hide that column. The built-in list always applies; yours only add to it. | none |
| auto_build.sensitive_value_patterns | Extra value shapes (for example a company-specific code format) that make the scan hide a column when its values look like that. Built-in patterns always apply. | none |
| auto_build.max_candidate_pairs | The most pairs of columns the scan will test as possible links between tables. Pairs over the limit are not tested and are listed under "What I could not see". Raise it for a very large database; the scan takes longer. | 2000 |
| auto_build.max_discovery_queries | The most read-only database queries one scan may ask. When reached, the scan stops and lists what it did not read. | 5000 |
| auto_build.max_route_search_steps | The most steps the scan takes when it looks for two different routes between the same two tables. If the limit is reached, the search stops early and the report lists a warning ("some two-route conflicts may be missed"). Raise it for a very large database. | 10000 |
| auto_build.reject_inclusion_max | If at or below this share of one column's values also exist in the other column, a guessed link is called "not a match". A link the database itself declares is never called "not a match". Lower = fewer rejections. | 0.05 (5%) |
| auto_build.opaque_id_min_distinct_share | A text column that looks like a code (not a key) is hidden when at least this share of its values are all different. Such columns are often IDs of people. | 0.9 (90%) |
| auto_build.min_value_check_rows | A column with fewer filled values than this cannot be checked for private content, so it is hidden to be safe and listed as a blind spot. | 5 |
| discovery.output_dir | The folder where each scan saves its result files. Earlier results are kept. If empty, a folder under your application data is used. | empty |

## Report sections
- Summary: counts of tables, views, stored procedures, columns, hidden columns, columns this login cannot read, relationships, blind spots, coverage and how many database queries the scan sent.
- Tables and views: each table with its columns, keys, row count, description and sample rows (private columns are never shown).
- Relationships: possible links between tables, each with a trust label and the reasons (why it is believed).
- Questions for you: relationships that need your decision. Nothing is used until you confirm it. "Two possible routes" are listed first, then "suggested".
- What I could not see: every blind spot, with where it is, why, and what you can do.
- Glossary: short definitions of the words used in the report.

## Trust labels
- Proven: the database declares the link (or a view uses it) and the check found no exceptions.
- Suggested, needs your OK: the values fit together but nothing in the database declares the link. Please confirm.
- Needs more evidence: the match may be by chance, or the key has too few different values. A second source (a report, a document) is needed.
- Two possible routes: two different links join the same two tables (for example order date and ship date). Please choose.
- Not a match: almost none of the values match, so the columns are not linked. This applies only to guessed links; a link the database declares is never called "not a match".

## Terms
- Blind spot: something the scan could not see or could not prove. Each is listed with the reason and a next step.
- Masked: hidden on purpose. Email addresses, phone numbers, card numbers and similar details in sample rows are replaced by a placeholder. Whole columns that look private are hidden, not just masked.

## Limits (say this plainly in the manual)
- Person names cannot be recognised automatically. If a text column holds them, add its name word to the extra sensitive column words in Settings (auto_build.sensitive_name_patterns). Free-form codes that look like identifiers (letters and digits, mostly all different) are hidden automatically; the share is the setting auto_build.opaque_id_min_distinct_share.
- Built-in column name words always hide a column: password, email, phone, telephone, tel, mobile, msisdn, contact_no and similar (full list in the engine configuration, cannot be switched off). Short words such as "tel" only count as a whole word, so "hotel" and "title" stay visible. An 8-digit mobile number stored under an unrelated column name is not recognised by its value (it looks like any 8-digit id): add the column name word to auto_build.sensitive_name_patterns.
- Columns of a kind the database cannot compare or sort (xml, text, image, geography and similar) are counted only: no distinct count and no smallest/largest value are shown for them.
- The scan only sees what the database login can see. Tables, columns, views or procedures the login may not read are listed as blind spots; ask whoever looks after the database to give access, then scan again.
- A "suggested" link is a guess from matching values; only you can confirm it.
- Links whose route search stopped early (step limit reached) are not auto-accepted; they are listed under Questions for you.

## G3: Company knowledge

### What the knowledge layer does

The knowledge layer is the app's organized record of what company terms, measures, and facts mean, where each came from, and when it applies. It helps the app answer using the right definition for the right part of the business and date. It does not change the source data.

### Versions, publishing, and rollback

A knowledge version is a saved, numbered set of definitions and evidence. A build prepares a new version and checks it before publishing. Publishing switches the app to that complete version; if the update fails, the version already in use stays active. Earlier saved versions are kept according to `knowledge.versions_to_keep`. An admin can roll back to an earlier saved version that passes its integrity check; the app then uses that version's knowledge again. A failed or unavailable rollback leaves the current version unchanged.

### What the admin report shows

For each knowledge item, the report shows its source (where it came from), scope (which part of the business it covers), effective dates (when it applies), grain (the level of detail it describes), authority (how much the source is trusted), and status. Status can show that an item is current, expired, in conflict, cannot be traced to a source, or needs confirmation. The report uses “(hidden field)” wherever a protected name has been withheld. A conflict means two supported definitions disagree, so the app blocks answers that depend on that item. An item that cannot be traced is not used as current knowledge. A draft that needs confirmation waits for an admin to check it.

### Why a metric formula may be refused

The app refuses a formula when its detail does not fit the question. For example, a total recorded once per order cannot safely be broken down by individual order lines: that would count the same order total more than once (message `MSG-SEM-04`). Joining a measure to a many-row table can create the same repeated-count problem, called fan-out (`MSG-GRD-04`). A category used outside a total must also be used to split the report into groups; otherwise the formula is refused (`MSG-GRD-07`). During import, an unsupported category reference outside a condition is rejected (`MSG-KNW-33`). For a ratio defined as one total divided by another, the app refuses adding or averaging ratios calculated separately on each row (`MSG-GRD-03`, `MSG-GRD-09`). A measure deliberately defined as an average of per-row ratios keeps that meaning; it is not changed into a total divided by a total and cannot be added across groups or dates. These refusals protect the answer from looking precise while using the wrong calculation.

## G3 glossary

- **Knowledge version:** One saved set of company definitions and facts. Like a dated copy of a staff handbook, it lets the app return to an earlier checked set if an update causes a problem.
- **Effective date:** The date from which a definition applies, up to (but not including) its end date if one is set. For example, a new travel policy may apply to trips booked from 1 July onward.
- **Grain:** The level of detail represented by one record or measure. A shop receipt is at receipt level; its individual items are at item level.
- **Additivity:** Whether values can be added across the groups in a report. Additive amounts, such as sales, can usually be totalled; semi-additive amounts, such as an account balance, can be added across accounts but not across dates; non-additive values, such as a percentage, should be recalculated for the group rather than added.
- **Authority:** How strongly a source is trusted to define a business term. An admin-approved policy has more authority than an unconfirmed suggestion, like a signed rule taking precedence over a hallway guess.
- **Conflict:** Two supported sources give different meanings for the same thing at the same time. It is like two current price lists giving different prices for the same item; the app asks an admin to resolve it before answering.
- **Traceable:** Possible to follow a fact back to the source it came from. A receipt number beside an expense makes it traceable; an amount with no receipt or source is not.
- **Hidden field:** A data field deliberately withheld from the knowledge report because it may contain private or sensitive information. For example, a customer email column can be hidden while a safe order total remains visible.
