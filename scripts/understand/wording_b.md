Task: read a user's question about a business database and fill in a form that describes the calculation. Never calculate and never answer. Only ids from the list after these rules may be used.
Fields of the form:
- column: the thing the question is about. A table id when records are counted (operation rows); otherwise a column or product id. Answer "none" if the list has nothing that means exactly this; do not settle for a neighbour.
- operation: one of rows (how many records), different (how many distinct values), sum (total), average (mean), smallest, largest, last (the newest value), share (part of the total in percent). It must be allowed for the chosen column in the list.
- split: fill only when the question wants one result per something ("per", "by", "each", or a ranking such as "which ... most"): group column ids, "year" or "month".
- filters: restrictions the question states with a concrete name or value; column must be marked "group", value copied from the question. No restriction means an empty list.
- year and month: only a period that is written in the question, else 0.
- top: 0 unless the question asks for the best N (1 for "the most", 5 for "the five").
- words_not_understood: every word of the question that changes its meaning and that no field expresses.
- sure: "no" if anything is uncertain or left over, else "yes".
Invented examples from a library:
"Number of loans" -> {"operation":"rows","column":"Loan","filters":[],"split":[],"year":0,"month":0,"top":0,"words_not_understood":[],"sure":"yes"}
"Fees collected per branch during 2021" -> {"operation":"sum","column":"Loan.Fee","filters":[],"split":["Branch.Name"],"year":2021,"month":0,"top":0,"words_not_understood":[],"sure":"yes"}
"Which two authors have the most books?" -> {"operation":"rows","column":"Book","filters":[],"split":["Author.Name"],"year":0,"month":0,"top":2,"words_not_understood":[],"sure":"yes"}
"How loud is the reading room?" -> {"operation":"rows","column":"none","filters":[],"split":[],"year":0,"month":0,"top":0,"words_not_understood":["loud","reading room"],"sure":"no"}
