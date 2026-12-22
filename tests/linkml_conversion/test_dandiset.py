"""Check the conversion against the source model with default DANDI settings.

Run with DANDI_CONVERTED_DIR pointing to the generated dandischema directory.
"""

import json
import os
from pathlib import Path

from jsonschema.protocols import Validator
from jsonschema.validators import validator_for
from pydantic import ValidationError
import pytest

if (Path(__file__).parents[2] / "dandischema" / "models_orig.py").exists():
    from dandischema.models_orig import Dandiset
else:
    from dandischema.models import Dandiset

pytestmark = pytest.mark.ai_generated

DOI = "10.48324/dandi.999999/1.0.0"
PUBLISHER = "https://dandiarchive.org/publish"
DRAFT = {
    "schemaKey": "Dandiset",
    "identifier": "DANDI:999999",
    "id": "DANDI:999999/draft",
    "version": "1.0.0",
    "name": "Test Dandiset",
    "description": "Test description",
    "contributor": [
        {
            "schemaKey": "Person",
            "name": "Last, First",
            "email": "someone@example.org",
            "roleName": ["dcite:ContactPerson"],
        }
    ],
    "license": ["spdx:CC-BY-4.0"],
    "citation": "Last, First (2021). Test Dandiset.",
    "assetsSummary": {
        "schemaKey": "AssetsSummary",
        "numberOfBytes": 1,
        "numberOfFiles": 1,
    },
    "manifestLocation": [
        "https://api.dandiarchive.org/api/dandisets/999999/versions/draft/assets/"
    ],
}
PUBLISHED = {
    **DRAFT,
    "datePublished": "2021-01-01T00:00:00Z",
    "id": "DANDI:999999/1.0.0",
    "url": "https://dandiarchive.org/dandiset/999999/1.0.0",
    "publishedBy": PUBLISHER,
    "doi": DOI,
}


def cases():
    yield pytest.param(DRAFT, True, id="draft")
    yield pytest.param(PUBLISHED, True, id="published")
    yield pytest.param(dict(DRAFT, datePublished=None), True, id="null-date")
    yield pytest.param(dict(PUBLISHED, releaseNotes="Release"), True, id="notes")
    activity = {"schemaKey": "PublishActivity", "name": "Release"}
    yield pytest.param(dict(PUBLISHED, publishedBy=activity), True, id="activity")
    yield pytest.param(dict(PUBLISHED, doi=""), True, id="empty-doi")
    yield pytest.param(
        dict(PUBLISHED, id="dandi:999999/1.0.0"), False, id="lowercase-id"
    )
    yield pytest.param(dict(DRAFT, publishedBy=activity), False, id="draft-activity")
    for key in ("doi", "releaseNotes"):
        yield pytest.param({**DRAFT, key: ""}, False, id=f"empty-draft-{key}")
    for key in ("name", "description"):
        yield pytest.param({**DRAFT, key: 123}, False, id=f"numeric-{key}")
    for key in ("doi", "publishedBy", "releaseNotes"):
        yield pytest.param(
            {**DRAFT, key: PUBLISHED.get(key, "Release")}, False, id=f"draft-{key}"
        )
        yield pytest.param(
            {**DRAFT, "datePublished": None, key: PUBLISHED.get(key, "Release")},
            False,
            id=f"null-date-with-{key}",
        )
        yield pytest.param({**DRAFT, key: None}, True, id=f"draft-null-{key}")
    for key in ("publishedBy", "url", "doi"):
        # The default instance supplies an empty DOI when none is configured.
        optional = key == "doi"
        yield pytest.param(
            {k: v for k, v in PUBLISHED.items() if k != key},
            optional,
            id=f"missing-{key}",
        )
        yield pytest.param({**PUBLISHED, key: None}, optional, id=f"null-{key}")
    yield pytest.param(dict(PUBLISHED, id=DRAFT["id"]), False, id="draft-id")
    yield pytest.param(dict(PUBLISHED, url=PUBLISHER), False, id="wrong-url")
    for key in ("numberOfFiles", "numberOfBytes"):
        summary = {**PUBLISHED["assetsSummary"], key: 0}
        yield pytest.param(
            dict(DRAFT, assetsSummary=summary), True, id=f"draft-zero-{key}"
        )
        yield pytest.param(
            dict(PUBLISHED, assetsSummary=summary), False, id=f"zero-{key}"
        )


@pytest.fixture(scope="module")
def validators() -> dict[str, Validator]:
    root = Path(
        os.environ.get("DANDI_CONVERTED_DIR", Path(__file__).parents[2] / "dandischema")
    )
    result = {}
    for backend in ("models_linkml", "models_pydantic"):
        schema = json.loads((root / backend / "dandiset.json").read_text())
        result[backend] = validator_for(schema)(schema)
    return result


@pytest.mark.parametrize("record, expected", list(cases()))
def test_dandiset(validators, record, expected):
    try:
        Dandiset.model_validate(record)
    except ValidationError:
        assert not expected
    else:
        assert expected
    assert validators["models_linkml"].is_valid(record) == expected


# Track the alternate export separately so a known difference can never
# mask a regression in either source Pydantic or the direct JSON Schema.
NULL_CASES = {
    "null-date",
    "draft-null-doi",
    "draft-null-publishedBy",
    "draft-null-releaseNotes",
    "null-doi",
}
PUBLICATION_CASES = {
    "lowercase-id",
    "draft-activity",
    "empty-draft-doi",
    "empty-draft-releaseNotes",
    "draft-doi",
    "draft-publishedBy",
    "draft-releaseNotes",
    "missing-publishedBy",
    "missing-url",
    "draft-id",
    "wrong-url",
    "zero-numberOfFiles",
    "zero-numberOfBytes",
}


def pydantic_cases():
    for case in cases():
        if case.id in NULL_CASES:
            reason = "DANDI's Pydantic export omits nullable alternatives"
        elif case.id in PUBLICATION_CASES:
            reason = "Generated Pydantic omits LinkML publication rules"
        else:
            yield case
            continue
        yield pytest.param(
            *case.values,
            id=case.id,
            marks=pytest.mark.xfail(reason=reason, raises=AssertionError, strict=True),
        )


@pytest.mark.parametrize("record, expected", list(pydantic_cases()))
def test_pydantic_export(
    validators: dict[str, Validator], record: dict, expected: bool
) -> None:
    assert validators["models_pydantic"].is_valid(record) == expected
