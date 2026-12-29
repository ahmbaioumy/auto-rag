Read the requested columns in their table context. Propose what each column means, its unit and useful alternative names. Separately propose what one row represents, whether rows are events, snapshots or cumulative records, the business identity, and the meaning of the period. Distinguish a delivery key from the identity of the business event. Do not infer completeness from the last observed date, or a unit from magnitude alone. Do not combine columns. Return only the requested items.

Example evidence: E1 C1: "mass_kg" | type: int | comment: "Mass in kilograms"
Example item: {"item":"I1","subject":"C1","field":"unit","assertion":{"value":"kg","evidence":[{"ref":"E1","quote":"Mass in kilograms"}],"unknown_reason":null}}
