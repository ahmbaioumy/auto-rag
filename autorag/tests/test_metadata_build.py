from autorag.engine.build_contract import StringValue
from autorag.engine.metadata_bindings import confirmed_claims
from autorag.engine.metadata_contract import MetadataEntry, MetadataField, structural_content_revision
from autorag.engine.build_runner import supported_claims
from autorag.tests.test_source_package_contract import _package


def field(value=None, approved=False):
    return MetadataField(value=value, approved=approved)


def metadata(*, description=None, unit=None, private=False):
    return MetadataEntry(item_id="table-col-0", source="source", place="Calls / Column 0",
        content_revision=structural_content_revision(kind="TABLE", item="Column 0", place="Calls / Column 0", value_type="int"),
        kind="TABLE", value_type="int", item=field("Column 0", True), description=field(description, description is not None),
        example=field("12"), example_kind="sample", unit=field(unit, unit is not None),
        code_meanings=field(), other_names=field(), state="confirmed" if description else "proposal",
        origin="admin" if description else "ai", private=private)


def test_confirmed_field_claims_are_supported_and_descriptions_do_not_set_units():
    package = _package()
    claims = confirmed_claims((metadata(description="minutes since opening"),), (package,))
    assert len(claims) == 1
    assert claims[0].field == "meaning"
    assert claims[0].value == StringValue(kind="string", value="minutes since opening")
    assert not any(claim.field == "unit" for claim in claims)


def test_only_explicitly_approved_unit_field_produces_unit_claim():
    package = _package()
    claims = confirmed_claims((metadata(description="amount in minutes", unit="minutes"),), (package,))
    assert {claim.field: claim.value.value for claim in claims} == {"meaning": "amount in minutes", "unit": "minutes"}
    fields, _identity = supported_claims(claims)
    assert fields["table-col-0"] == {"meaning": "amount in minutes", "unit": "minutes"}


def test_private_entries_produce_no_build_claims():
    assert confirmed_claims((metadata(description="private note", unit="minutes", private=True),), (_package(private=True),)) == ()


def test_only_the_names_of_the_list_are_published_as_other_names():
    from autorag.engine import layer_publish

    record = {"metadata_entries": [
        {"private": False, "other_names": {"approved": True, "value": "Working time; effort\nhandle time"}},
        {"private": False, "other_names": {"approved": False, "value": "not taken"}},
        {"private": True, "other_names": {"approved": True, "value": "closed"}}]}
    assert layer_publish._listed_names(record) == {"working time", "effort", "handle time"}  # noqa: SLF001
    assert layer_publish._listed_names({}) == frozenset()  # noqa: SLF001 - no list: nothing new for the chat
