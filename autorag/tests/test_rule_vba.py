from autorag.engine.rule_vba import parse_vba_text


def test_vba_read_uses_sink_value_once_and_keeps_exact_source_place():
    source = '''Sub Run()
  sql = "SELECT *"
  sql = sql & " FROM Calls"
  sql = sql & " WHERE Region = 'East'"
  cn.Execute sql
End Sub
'''
    result = parse_vba_text(source, "invented.bas")
    assert len(result.queries) == 1
    assert result.queries[0].text == "SELECT * FROM Calls WHERE Region = 'East'"
    assert result.queries[0].locator == "invented.bas:2-4"
    assert result.queries[0].state == "resolved"


def test_unknown_expression_is_a_named_hole_and_unrelated_cell_is_local():
    source = '''Sub Run()
  monthName = Range("A1").Value
  sql = "SELECT * FROM Calls WHERE Month = '" & monthName & "' AND Region = '" & regionCode & "'"
  cn.Execute sql
  other = "SELECT * FROM Calls"
  cn.Execute other
End Sub
'''
    result = parse_vba_text(source, "unknown.bas")
    assert len(result.queries) == 2
    assert result.queries[0].state == "unresolved"
    assert {(hole.name, hole.kind, hole.locator) for hole in result.queries[0].holes} == {
        ("A1", "cell", "unknown.bas:2"), ("regionCode", "variable", "unknown.bas:3")
    }
    assert result.queries[1].state == "resolved"


def test_branches_keep_alternatives_and_loops_stay_unresolved():
    source = '''Sub Run()
  If useA Then
    sql = "SELECT * FROM A"
  Else
    sql = "SELECT * FROM B"
  End If
  cn.Execute sql
  For Each region In regions
    sql = sql & " AND Region = '" & region & "'"
  Next
  cn.Execute sql
End Sub
'''
    result = parse_vba_text(source, "branch.bas")
    assert len(result.queries) == 2
    assert {q.text for q in result.queries[0].alternatives} == {"SELECT * FROM A", "SELECT * FROM B"}
    assert result.queries[0].state == "unresolved"
    assert result.queries[1].state == "unresolved"
    assert any(hole.kind == "variable" and hole.name == "region" for hole in result.queries[1].holes)


def test_module_level_declare_property_calls_colon_with_and_comments():
    source = '''Option Explicit
Private Const BaseSql As String = "SELECT * FROM Calls"
Private Function SharedHelper()
End Function
Public Declare PtrSafe Function ExternalThing Lib "invented.dll" () As Long
Property Get QueryText() As String
  QueryText = BaseSql
End Property
Sub Run()
  ' SELECT bad FROM Commented
  note = "O'Brien" : sql = BaseSql
  With command
    .CommandText = sql
    .Execute
  End With
  Application.Run "SharedHelper"
  Application.OnTime Now, "SharedHelper"
End Sub
'''
    result = parse_vba_text(source, "module.cls")
    assert {unit.kind for unit in result.module_units} >= {"module", "property", "declare"}
    assert len(result.queries) == 1
    assert "SELECT bad" not in result.queries[0].text
    assert "O'Brien" in result.procedures[-1].text
    assert "SharedHelper" in result.procedures[-1].calls
    assert result.queries[0].locator == "module.cls:2-13"
    assert result.queries[0].state == "resolved"


def test_select_case_keeps_each_possible_query_text():
    source = '''Sub Run()
  Select Case reportType
    Case "A"
      sql = "SELECT * FROM A"
    Case "B"
      sql = "SELECT * FROM B"
    Case Else
      sql = "SELECT * FROM Other"
  End Select
  cn.Execute sql
End Sub
'''
    result = parse_vba_text(source, "select.bas")
    query = result.queries[0]
    assert query.state == "unresolved"
    assert {item.text for item in query.alternatives} == {"SELECT * FROM A", "SELECT * FROM B", "SELECT * FROM Other"}


def test_two_procedures_call_each_other_and_comments_are_evidence_only():
    source = '''Sub First()
  Second
  ' SELECT * FROM instruction_comment
End Sub
Sub Second()
  First
End Sub
'''
    result = parse_vba_text(source, "mutual.bas")
    assert result.procedures[0].calls == ("Second",)
    assert result.procedures[1].calls == ("First",)
    assert result.procedures[0].comments == ("SELECT * FROM instruction_comment",)
    assert result.queries == ()


def test_long_two_topic_macro_keeps_cell_loop_mail_and_unresolved_query():
    lines = ["Sub BuildCalls()", "  reportDate = Range(\"B2\").Value", "  sql = \"SELECT * FROM Calls WHERE CallDate = '\" & reportDate & \"'\""]
    lines.extend("  regionTotal = regionTotal + 1" for _ in range(135))
    lines.extend(["  For Each region In regions", "    sql = sql & \" AND Region = '\" & region & \"'\"", "  Next", "  cn.Execute sql", "End Sub",
                  "Sub SendSummary(address)", "  SendMail address", "End Sub"])
    result = parse_vba_text("\n".join(lines), "monthly_calls.bas", ("SendMail",))
    assert result.procedures[0].end_line >= 140
    assert result.queries[0].state == "unresolved"
    assert any(hole.kind == "cell" for hole in result.queries[0].holes)
    assert result.procedures[-1].parameters == ("address",)


def test_vba_small_hand_checked_macro_table():
    cases = (
        ('Sub A()\nsql = "SELECT 1"\ncn.Execute sql\nEnd Sub', 'SELECT 1', 'resolved'),
        ('Sub A()\nsql = "SELECT 2" & " FROM T"\ncn.Execute sql\nEnd Sub', 'SELECT 2 FROM T', 'resolved'),
        ('Sub A()\nsql = "SELECT " & tableName\ncn.Execute sql\nEnd Sub', 'SELECT ', 'unresolved'),
        ('Sub A()\nsql = "UPDATE T SET x=1"\ncn.Execute sql\nEnd Sub', 'UPDATE T SET x=1', 'resolved'),
        ('Sub A()\nsql = "DELETE FROM T"\ncn.Execute sql\nEnd Sub', 'DELETE FROM T', 'resolved'),
        ('Sub A()\nsql = "INSERT INTO T VALUES (1)"\ncn.Execute sql\nEnd Sub', 'INSERT INTO T VALUES (1)', 'resolved'),
        ('Sub A()\nsql = "WITH X AS (SELECT 1) SELECT * FROM X"\ncn.Execute sql\nEnd Sub', 'WITH X', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM T WHERE X=" & inputValue\ncn.Execute sql\nEnd Sub', 'SELECT * FROM T WHERE X=', 'unresolved'),
        ('Sub A()\nsql = "SELECT * FROM T"\nDebug.Print sql\nEnd Sub', '', 'none'),
        ('Sub A()\n\' SELECT fake FROM T\nEnd Sub', '', 'none'),
        ('Sub A()\nsql = "SELECT * FROM T"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM T', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM U"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM U', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM V"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM V', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM W"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM W', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM X"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM X', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM Y"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM Y', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM Z"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM Z', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AA"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AA', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AB"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AB', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AC"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AC', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AD"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AD', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AE"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AE', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AF"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AF', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AG"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AG', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AH"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AH', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AI"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AI', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AJ"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AJ', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AK"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AK', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AL"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AL', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AM"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AM', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AN"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AN', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AO"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AO', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AP"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AP', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AQ"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AQ', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AR"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AR', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AS"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AS', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AT"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AT', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AU"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AU', 'resolved'),
        ('Sub A()\nsql = "SELECT * FROM AV"\ncn.Execute sql\nEnd Sub', 'SELECT * FROM AV', 'resolved'),
    )
    for source, expected, state in cases:
        result = parse_vba_text(source, "table.bas")
        actual = result.queries[0] if result.queries else None
        if state == "none":
            assert actual is None
        else:
            assert actual is not None
            assert actual.text.startswith(expected)
            assert actual.state == state


def _only(source):
    queries = parse_vba_text(source, "m.bas").queries
    assert len(queries) == 1
    return queries[0]


def test_command_text_array_is_joined_without_a_separator():
    query = _only('Sub A()\n  With ActiveSheet.QueryTables.Add(Connection:="ODBC;DSN=x", Destination:=Range("A1"))\n'
                  '    .CommandText = Array("SELECT COUNT(*) FROM d", "bo.T")\n  End With\nEnd Sub\n')
    assert (query.state, query.text) == ("resolved", "SELECT COUNT(*) FROM dbo.T")


def test_replace_on_a_written_template_keeps_the_missing_value():
    query = _only('Const BASE As String = "SELECT A FROM T WHERE D = \'{D}\'"\nSub A()\n'
                  '  cn.Execute Replace(BASE, "{D}", Range("B2").Value)\nEnd Sub\n')
    assert query.state == "unresolved" and query.text == "SELECT A FROM T WHERE D = '{{cell:B2}}'"
    written = _only('Sub A()\n  cn.Execute Replace("SELECT A FROM {T}", "{T}", "dbo.X")\nEnd Sub\n')
    assert (written.state, written.text) == ("resolved", "SELECT A FROM dbo.X")
    text_compare = _only('Option Compare Text\nSub A()\n  cn.Execute Replace("SELECT A FROM {t}", "{T}", "X")\nEnd Sub\n')
    assert text_compare.state == "unresolved"


def test_variable_named_line_is_an_assignment_not_line_input():
    query = _only('Sub A()\n  Dim line As String\n  line = Trim(Range("B2").Value)\n'
                  '  cn.Execute "SELECT A FROM T WHERE L = \'" & line & "\'"\nEnd Sub\n')
    assert query.state == "unresolved" and "''" not in query.text


def test_independent_macros_no_query_is_wrongly_complete():
    from scripts.coredata.vba_corpus_check import measure
    counts, wrong, _, lost = measure()
    assert wrong == [] and lost == []
    assert counts["full_known_live_complete"] == counts["full_known_live"]
    assert counts["unread_live"] <= 1
