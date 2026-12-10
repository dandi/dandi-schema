"""Tests of the Dandiset field that points to its content validation record"""

from typing import Any, Dict

from pydantic import ValidationError
import pytest

from .utils import INSTANCE_NAME
from ..consts import DANDI_SCHEMA_VERSION
from ..metadata import migrate
from ..models import Dandiset, LicenseType, RoleType

_TESTING_RECORD_PATH = "validation/000999/draft/"


@pytest.fixture
def draft_dandiset_metadata() -> Dict[str, Any]:
    """Metadata of a draft Dandiset"""
    return {
        "identifier": f"{INSTANCE_NAME}:999999",
        "id": f"{INSTANCE_NAME}:999999/draft",
        "version": "1.0.0",
        "name": "testing dataset",
        "description": "testing",
        "contributor": [
            {
                "name": "last name, first name",
                "email": "someone@dandiarchive.org",
                "roleName": [RoleType("dcite:ContactPerson")],
                "schemaKey": "Person",
            }
        ],
        "license": [LicenseType("spdx:CC-BY-4.0")],
        "citation": "Last, first (2021). Test citation.",
        "assetsSummary": {"numberOfBytes": 0, "numberOfFiles": 0},
        "manifestLocation": [
            "https://api.dandiarchive.org/api/dandisets/999999/versions/draft/assets/"
        ],
        "url": "https://dandiarchive.org/dandiset/999999/draft",
    }


@pytest.mark.ai_generated
def test_validation_record_path(draft_dandiset_metadata: Dict[str, Any]) -> None:
    """The path is unset by default, kept when set, and read-only"""
    assert Dandiset(**draft_dandiset_metadata).validationRecordPath is None

    dandiset = Dandiset(
        **draft_dandiset_metadata, validationRecordPath=_TESTING_RECORD_PATH
    )
    assert dandiset.validationRecordPath == _TESTING_RECORD_PATH

    properties = Dandiset.model_json_schema()["properties"]
    assert properties["validationRecordPath"]["readOnly"] is True


@pytest.mark.ai_generated
def test_validation_record_path_empty(
    draft_dandiset_metadata: Dict[str, Any],
) -> None:
    """An empty path is an error"""
    with pytest.raises(ValidationError) as exc:
        Dandiset(**draft_dandiset_metadata, validationRecordPath="")
    assert [(err["loc"], err["type"]) for err in exc.value.errors()] == [
        (("validationRecordPath",), "string_too_short")
    ]


@pytest.mark.ai_generated
@pytest.mark.parametrize("target", ["0.8.0", "0.7.0", "0.6.10"])
def test_migrate_downgrade_validation_record_path(target: str) -> None:
    """Downgrade below 0.8.1 drops the path, even if set"""
    dandiset: Dict[str, Any] = {
        "schemaKey": "Dandiset",
        "schemaVersion": DANDI_SCHEMA_VERSION,
        "identifier": "DANDI:000000",
        "validationRecordPath": _TESTING_RECORD_PATH,
    }
    downgraded = migrate(dandiset, to_version=target, skip_validation=True)
    assert downgraded == {
        "schemaKey": "Dandiset",
        "schemaVersion": target,
        "identifier": "DANDI:000000",
    }
    assert dandiset["validationRecordPath"] == _TESTING_RECORD_PATH
