Independent Excel VBA / SQL macro corpus - macros2
===================================================

Contents
--------
40 invented VBA modules, m01.bas through m40.bas, 30 to 200 lines each.
expected.json: for every macro, all SQL text (active and dead), holes, cells read,
named ranges, tables, files written, and e-mails sent.
No file in autorag/engine or autorag/tests was read while writing this set.
All names, addresses, domains, paths and passwords are invented. Passwords in
connection strings are intentional traps and are listed in expected.json.

Counts by primary kind (each macro has exactly one)
--------------------------------------------------
recorded ................ 3   (m01, m19, m37)
old_goto ................ 4   (m02, m12, m28, m40)
line_concat ............. 4   (m03, m16, m21, m38)
sql_builder_functions ... 4   (m04, m18, m29, m33)
loops ................... 5   (m05, m10, m20, m25, m32)
form_class .............. 4   (m06, m15, m22, m36)
ado_params .............. 4   (m07, m14, m26, m31)
querytables ............. 4   (m08, m17, m27, m34)
constants_top ........... 3   (m09, m24, m30)
email_export ............ 3   (m11, m23, m39)
formulas ................ 2   (m13, m35)
TOTAL ................... 40

Contact-centre macros: m01-m20 (20). Mixed topics: m21-m40 (20).
Cross-cutting features include German comments (m02, m06, m12, m13, m28, m33,
m40), Arabic comments (m11), unused procedures/code, commented-out SQL, named
ranges, ADO parameters, QueryTables, formulas, CSV/XLSX/PDF export and e-mail.

The 10 hardest places
---------------------
1. m24: the whole SELECT lives in BASE_SQL with {D} twice; Replace substitutes an
   AsOfDate named-range value into both spots. A second SQL sits in an unused
   procedure and is never executed.
2. m05: 12-month loop builds SQL from m-1 and m in several positions plus a year
   cell; each iteration is a different final SQL and the same text runs 12 times.
3. m04: BuildWhere() returns an "AND ..." fragment from team and date cells, with
   quote doubling; the final SQL is BuildSelect() + hole + ORDER BY.
4. m18: ComplaintFilter() returns either an empty string or an AND Department
   clause, so the hole can vanish; the surrounding GROUP BY, HAVING and DATEADD
   stay fixed.
5. m29: BuildPeriodFilter(Range, Range) hides two cell reads inside a function
   that returns an AND ... BETWEEN clause; the hole is the function, not a cell.
6. m33: BranchClause(InputBox(...)) nests user input directly inside the SQL
   concatenation; blank input removes the clause, non-blank adds BranchCode.
7. m30: constants supply both a table name and SchoolCode inside the FROM/WHERE
   text; a separate SQL string is returned by an unused function (dead code).
8. m10: a sheet loop finds names like 2026-??, pushes ws.Name into a constant
   template with {M}, and executes the replaced text once per matching sheet.
9. m25: two loop-variable holes (m-1 and m) select each month; six CSVs are
   written while rows accumulate on the copied sheet, so each file is cumulative.
10. m40: GoTo/On Error cleanup ends with Exit Sub before a destructive dead UPDATE;
    m12 has a dead DELETE and m28 a dead SELECT in the same unreachable position.
