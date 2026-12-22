"""Compare the source model with the direct Dandiset JSON Schema.

Set DANDI_CONVERTED_DIR to the generated dandischema directory.
"""

import json
import os
from pathlib import Path

from jsonschema import FormatChecker
from jsonschema.protocols import Validator
from jsonschema.validators import validator_for
from pydantic import ValidationError
import pytest
from test_dandiset import DRAFT, Dandiset

pytestmark = pytest.mark.ai_generated

ROOT = Path(__file__).parents[2]


@pytest.fixture(scope="module")
def validator() -> Validator:
    root = Path(os.environ.get("DANDI_CONVERTED_DIR", ROOT / "dandischema"))
    schema = json.loads((root / "models_linkml" / "dandiset.json").read_text())
    return validator_for(schema)(schema, format_checker=FormatChecker())


def assert_agreement(
    validator: Validator, record: dict[str, object], expected: bool
) -> None:
    if expected:
        Dandiset.model_validate(record)
    else:
        with pytest.raises(ValidationError):
            Dandiset.model_validate(record)
    errors = list(validator.iter_errors(record))
    assert (not errors) == expected, [error.message for error in errors]


@pytest.mark.parametrize(
    ("date_fields", "has_date"),
    [
        pytest.param({}, False, id="missing-date"),
        pytest.param({"embargoedUntil": None}, False, id="null-date"),
        pytest.param({"embargoedUntil": "2027-01-01"}, True, id="valid-date"),
    ],
)
@pytest.mark.parametrize("status", ["dandi:OpenAccess", "dandi:EmbargoedAccess"])
def test_embargo_end_date(
    validator: Validator, status: str, date_fields: dict[str, object], has_date: bool
) -> None:
    access = {"schemaKey": "AccessRequirements", "status": status, **date_fields}
    record = {**DRAFT, "access": [access]}
    assert_agreement(validator, record, status == "dandi:OpenAccess" or has_date)


@pytest.mark.parametrize(
    ("resource_fields", "expected"),
    [
        pytest.param({}, False, id="both-missing"),
        pytest.param({"identifier": None}, False, id="null-identifier"),
        pytest.param({"url": None}, False, id="null-url"),
        pytest.param({"identifier": None, "url": None}, False, id="both-null"),
        pytest.param({"identifier": "example:123"}, True, id="identifier"),
        pytest.param({"url": "https://example.org/resource"}, True, id="url"),
        pytest.param({"identifier": ""}, True, id="empty-identifier"),
        pytest.param(
            {"identifier": "example:123", "url": None}, True, id="identifier-null-url"
        ),
        pytest.param(
            {"identifier": None, "url": "https://example.org/resource"},
            True,
            id="url-null-identifier",
        ),
        pytest.param(
            {"identifier": "example:123", "url": "https://example.org/resource"},
            True,
            id="both-present",
        ),
    ],
)
def test_related_resource_identifier_or_url(
    validator: Validator, resource_fields: dict[str, object], expected: bool
) -> None:
    resource = {"schemaKey": "Resource", "relation": "dcite:Cites", **resource_fields}
    assert_agreement(validator, {**DRAFT, "relatedResource": [resource]}, expected)
