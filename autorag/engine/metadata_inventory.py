"""Build a common, privacy-aware metadata inventory from immutable source packages."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from autorag.engine.metadata_contract import MetadataEntry, MetadataField, structural_content_revision


def _field(value: str | None, approved: bool) -> MetadataField:
    return MetadataField(value=value, approved=approved and value is not None)


def _effective(item_id: str, name: str, proposal: Mapping[str, str], admins: Mapping[str, str]) -> MetadataField:
    if name in admins and admins[name] is not None:
        return _field(str(admins[name]), True)
    if name in proposal and proposal[name] is not None:
        return _field(str(proposal[name]), False)
    return _field(None, False)


def build_inventory(packages: Sequence[Any], *, proposals: Mapping[str, Mapping[str, str]] | None = None,
                    admin_answers: Mapping[str, Mapping[str, str]] | None = None,
                    source_descriptions: Mapping[str, str] | None = None,
                    text_concepts: Sequence[MetadataEntry] = (),
                    rule_calculations: Sequence[MetadataEntry] = ()) -> tuple[MetadataEntry, ...]:
    """Inventory current table columns plus supplied document concepts and named calculations.

    Caller supplies the currently active packages and proposals; previous confirmed annotations win over proposals.
    SQL comments are passed as source_descriptions and remain unconfirmed.
    """
    proposals = proposals or {}
    admin_answers = admin_answers or {}
    source_descriptions = source_descriptions or {}
    result: list[MetadataEntry] = []
    for package in packages:
        if package.payload_kind != "TABLE":
            continue
        payload = package.payload
        for column in payload.columns:
            item_id = column.resource.id
            proposal = proposals.get(item_id, {})
            admin = admin_answers.get(item_id, {})
            # a private column's comment holds the reason it was closed, not a description
            private = column.privacy != "public"
            source_text = source_descriptions.get(item_id, None if private else column.comment)
            description = _effective(item_id, "description", proposal, admin)
            if not description.approved and source_text:
                description = _field(str(source_text), False)
            kind = "TABLE"
            sheet = package.original_locator.sheet
            place = " / ".join(dict.fromkeys(part for part in (sheet, payload.table.name) if part))
            example = None if private else next((profile.examples[0].lexical for profile in payload.profiles
                                                                       if profile.column_id == item_id and profile.examples), None)
            result.append(MetadataEntry(item_id=item_id, source=package.source_id, place=place,
                content_revision=structural_content_revision(kind=kind, item=column.resource.name, place=place,
                                                             value_type=column.type.kind), kind=kind,
                value_type=column.type.kind, item=_field(column.resource.name, True), description=description,
                example=_field(example, False), example_kind="sample" if example else None,
                unit=_effective(item_id, "unit", proposal, admin),
                code_meanings=_effective(item_id, "code_meanings", proposal, admin),
                other_names=_effective(item_id, "other_names", proposal, admin),
                state="confirmed" if description.approved else "proposal", origin="admin" if description.approved else
                ("source" if source_text and description.value == source_text else "ai"), private=private))
    for kind, supplied in (("TEXT", text_concepts), ("RULES", rule_calculations)):
        for form in supplied:
            if form.kind != kind:
                continue
            proposal, admin = proposals.get(form.item_id, {}), admin_answers.get(form.item_id, {})
            description = _effective(form.item_id, "description", proposal, admin)
            source_text = form.description.value if form.origin == "source" else None
            if not description.approved and source_text:
                description = _field(source_text, False)
            result.append(form.model_copy(update={
                "description": description,
                "example": _field(None, False) if form.private else form.example,
                "unit": _effective(form.item_id, "unit", proposal, admin),
                "code_meanings": _effective(form.item_id, "code_meanings", proposal, admin),
                "other_names": _effective(form.item_id, "other_names", proposal, admin),
                "state": "confirmed" if description.approved else "proposal",
                "origin": "admin" if description.approved else ("source" if source_text else "ai"),
            }))
    return tuple(result)
