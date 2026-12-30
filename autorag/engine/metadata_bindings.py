"""Turn explicitly confirmed metadata fields into Build evidence claims."""
from __future__ import annotations

import hashlib
from typing import Sequence

from autorag.engine.build_contract import Claim, StringValue
from autorag.engine.metadata_contract import MetadataEntry
from autorag.engine.source_package import Envelope, Evidence


_FIELD_NAMES = (("description", "meaning"), ("unit", "unit"), ("code_meanings", "code"),
                ("other_names", "alias"))


def confirmed_claims(entries: Sequence[MetadataEntry], packages: Sequence[Envelope]) -> tuple[Claim, ...]:
    """Build supported claims only from a displayed, individually confirmed metadata field.

    Free text in descriptions remains a meaning claim; only the separately confirmed unit field can assert a unit.
    """
    columns = {column.resource.id: (package, column) for package in packages if package.payload_kind == "TABLE"
               for column in package.payload.columns if column.privacy == "public"}
    claims = []
    for entry in entries:
        found = columns.get(entry.item_id)
        if found is None or entry.private:
            continue
        package, column = found
        for field_name, claim_field in _FIELD_NAMES:
            field = getattr(entry, field_name)
            if not field.approved or not field.value:
                continue
            for value in (field.value.splitlines() if field_name == "other_names" else (field.value,)):
                value = value.strip()
                if not value:
                    continue
                identity = hashlib.sha256("\x1f".join((entry.item_id, claim_field, value)).encode("utf-8")).hexdigest()
                evidence_hash = hashlib.sha256("\x1f".join((entry.content_revision, field_name, value)).encode("utf-8")).hexdigest()
                claims.append(Claim(id="metadata:" + identity, subject_ids=(entry.item_id,), field=claim_field,
                    value=StringValue(kind="string", value=value),
                    evidence=(Evidence(content_id=entry.item_id, content_hash=evidence_hash,
                                       locator=column.resource.locator, quote=value),), dependencies=(), unknown_reason=None,
                    validation="supported", check_ids=()))
    return tuple(claims)
