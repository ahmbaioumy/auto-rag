from autorag.engine.rule_redact import redact_text


def test_redaction_removes_credentials_and_keeps_offsets():
    source = 'Server=x;User ID=demo;Password=NeverShow123;Token=abcXYZ987654; mail=person@example.invalid'
    result = redact_text(source)
    assert "NeverShow123" not in result.text
    assert "abcXYZ987654" not in result.text
    assert "person@example.invalid" not in result.text
    assert len(result.text) == len(source)
    assert result.removed_count >= 3


def test_names_and_variables_survive_while_password_values_and_auth_are_holes():
    source = 'WHERE token = @t AND Password="secretValue"\nAuthorization: Bearer abcdefghijklmnop123456789\n.Open "user:passPhrase@host.invalid/db"\nWorkbooks.Open "book.xlsm", , , , "openPasswordValue"'
    result = redact_text(source)
    assert "WHERE token = @t" in result.text
    assert "secretValue" not in result.text
    assert "abcdefghijklmnop123456789" not in result.text
    assert "passPhrase" not in result.text
    assert "openPasswordValue" not in result.text
    assert {(hole.kind, hole.name) for hole in result.holes} >= {("secret", "password"), ("secret", "url_credentials"), ("secret", "open_password_argument")}


def test_concatenated_secret_and_long_random_key_are_removed():
    source = 'sql = "Password=" & "combinedSecret"\napi_key = "AZaz0123456789abcdef0123456789"'
    result = redact_text(source)
    assert "combinedSecret" not in result.text
    assert "AZaz0123456789abcdef0123456789" not in result.text
    assert result.positions
