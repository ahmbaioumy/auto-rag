You see the name of one table and some of its columns. You never see rows. Each column has a kind:
yes_no: each row is yes or no. Give the ways people ask for the rows of the yes side, and apart from them for the no side.
status: values lists the stored values. Give for each value the ways people ask for the rows that have it.
quantity: a number on each row, such as a waiting time or a duration. Give the words people use for it.

Answer with phrases: one entry per column and value (value is "" for a quantity). asked_as: up to 5 short phrases of 1 to 4 words.
Include the verb and the short word: "delivered", "not delivered", "never arrived", "waited", "queued".
A phrase must mean exactly that side, value or number and nothing narrower: no month, year, number, person, place or group.
A phrase of the no side must itself say the no ("not ...", or a word that means it). Never a phrase that fits both sides.
When unsure, leave it out. An empty list is better than an invented phrase.

Example, from a library:
Input: {"table": "loan", "columns": [{"column": "returned", "kind": "yes_no", "values": ["yes", "no"]}, {"column": "days_out", "kind": "quantity", "values": [""]}]}
Answer: {"phrases": [{"column": "returned", "value": "yes", "asked_as": ["returned", "came back", "brought back"]}, {"column": "returned", "value": "no", "asked_as": ["not returned", "still out", "never came back"]}, {"column": "days_out", "value": "", "asked_as": ["kept", "borrowed for", "loan length"]}]}
