You are given the structure of one table of a company database (names, types, roles, descriptions) and the tables linked to it. No rows are given. Return only the required JSON object. Write English.

table_is: one sentence, what this is about. one_row_is: a few words, what one row stands for.
table_names: what do you call ONE of these in a talk with a colleague? And MANY of them? Nouns of 1 to 3 words.
columns, one line for each column of this table:
- meaning: one sentence.
- everyday_names: the words people use for it in a talk. For a date or a group: the word people say instead of the column name.
- asked_as: only for a figure (amount, count, price, score): think of 3 short questions that ask for this figure, then give the words in them that mean the figure. Otherwise an empty list.
roles (only when asked): what kind of column it most likely is.

Never use these words in a name: table, list, record, data, database, info, details, log. Do not repeat the column's own name. An empty list is better than an invented word.

One worked example, from a library:
table "member": table_names ["reader", "borrower"].
table "loan", column "fine_amt": everyday_names ["late fee"]; asked_as ["fines", "late fees"] (from "how much did we collect in fines").

The input may also be a list of several tables: then give one entry for each, under its table name, and treat each table on its own.
Write the JSON on one line, with no line breaks and no indentation.
