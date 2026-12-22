"""Compare the original contact requirements with the direct LinkML JSON Schema."""

import json
import os
from pathlib import Path
from typing import Any

from jsonschema.protocols import Validator
from jsonschema.validators import validator_for
from pydantic import BaseModel, ValidationError
import pytest
from test_dandiset import DRAFT

if (Path(__file__).parents[2] / "dandischema" / "models_orig.py").exists():
    from dandischema import models_orig as source
else:
    from dandischema import models as source

pytestmark = pytest.mark.ai_generated

AUTHOR = "dcite:Author"
CONTACT = "dcite:ContactPerson"
EMAIL = "contact@example.org"

ROLES = [
    pytest.param({}, id="roles-missing"),
    pytest.param({"roleName": None}, id="roles-null"),
    pytest.param({"roleName": []}, id="roles-empty"),
    pytest.param({"roleName": [AUTHOR]}, id="author"),
    pytest.param({"roleName": [CONTACT]}, id="contact"),
    pytest.param({"roleName": [AUTHOR, CONTACT]}, id="author-then-contact"),
    pytest.param({"roleName": [CONTACT, AUTHOR]}, id="contact-then-author"),
]
EMAILS = [
    pytest.param({}, id="email-missing"),
    pytest.param({"email": None}, id="email-null"),
    pytest.param({"email": EMAIL}, id="email-present"),
]


@pytest.fixture(scope="module")
def dandiset_validator() -> Validator:
    root = Path(
        os.environ.get("DANDI_CONVERTED_DIR", Path(__file__).parents[2] / "dandischema")
    )
    schema = json.loads((root / "models_linkml" / "dandiset.json").read_text())
    return validator_for(schema)(schema)


def assert_validates(
    model: type[BaseModel], validator: Validator, record: dict[str, Any], expected: bool
) -> None:
    if expected:
        model.model_validate(record)
        validator.validate(record)
    else:
        with pytest.raises(ValidationError):
            model.model_validate(record)
        assert not validator.is_valid(record)


@pytest.mark.parametrize(
    "model", [source.Contributor, source.Person, source.Organization]
)
@pytest.mark.parametrize("roles", ROLES)
@pytest.mark.parametrize("email", EMAILS)
def test_contact_requires_email(
    dandiset_validator: Validator,
    model: type[BaseModel],
    roles: dict[str, list[str] | None],
    email: dict[str, str | None],
) -> None:
    schema = {
        "$defs": dandiset_validator.schema["$defs"],
        "$ref": f"#/$defs/{model.__name__}",
    }
    validator = validator_for(dandiset_validator.schema)(schema)
    record = {"schemaKey": model.__name__, "name": "Last, First", **roles, **email}
    is_contact = CONTACT in (roles.get("roleName") or [])
    assert_validates(
        model, validator, record, not is_contact or email.get("email") == EMAIL
    )


@pytest.mark.parametrize("model", [source.Person, source.Organization])
@pytest.mark.parametrize("roles", ROLES)
@pytest.mark.parametrize("email", EMAILS)
@pytest.mark.parametrize(
    "other_role",
    [
        pytest.param(None, id="alone"),
        pytest.param(AUTHOR, id="with-author"),
        pytest.param(CONTACT, id="with-contact"),
    ],
)
def test_dandiset_requires_contact(
    dandiset_validator: Validator,
    model: type[BaseModel],
    roles: dict[str, list[str] | None],
    email: dict[str, str | None],
    other_role: str | None,
) -> None:
    contributors = [
        {"schemaKey": model.__name__, "name": "Last, First", **roles, **email}
    ]
    if other_role is not None:
        contributors.append(
            {
                "schemaKey": "Person",
                "name": "Other, First",
                "roleName": [other_role],
                "email": EMAIL,
            }
        )
    record = dict(DRAFT, contributor=contributors)
    is_contact = CONTACT in (roles.get("roleName") or [])
    expected = email.get("email") == EMAIL if is_contact else other_role == CONTACT
    assert_validates(source.Dandiset, dandiset_validator, record, expected)
