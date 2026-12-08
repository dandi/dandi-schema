"""Tests of the Dandiset content validation fields that gate publication"""

from typing import Any, Dict

from pydantic import ValidationError
import pytest

from .utils import DOI_PREFIX, INSTANCE_NAME, basic_publishmeta
from ..consts import DANDI_SCHEMA_VERSION
from ..metadata import migrate
from ..models import Dandiset, LicenseType, RoleType, ValidatorVersions

_TESTING_VALIDATOR_VERSIONS = {
    "dandi": "0.75.0",
    "dandischema": "0.12.0",
    "nwbinspector": "0.7.1",
    "pynwb": "3.1.0",
    "hdmf": "4.1.0",
    "bidsValidatorDeno": "2.1.0",
}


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


@pytest.fixture
def published_dandiset_metadata(
    draft_dandiset_metadata: Dict[str, Any],
) -> Dict[str, Any]:
    """Metadata of a published Dandiset, with or without a configured DOI prefix"""
    meta = dict(
        draft_dandiset_metadata,
        id=f"{INSTANCE_NAME}:999999/0.0.0",
        url="https://dandiarchive.org/dandiset/999999/0.0.0",
    )
    meta.update(
        basic_publishmeta(INSTANCE_NAME, dandi_id="999999", prefix=DOI_PREFIX or "")
    )
    if DOI_PREFIX is None:
        # Without a configured DOI prefix, the doi is set to "" automatically
        del meta["doi"]
    meta["assetsSummary"] = dict(
        meta["assetsSummary"], numberOfBytes=1, numberOfFiles=1
    )
    return meta


@pytest.mark.ai_generated
def test_validator_versions() -> None:
    """Every validator needs an exact version, and none may be empty"""
    validator_versions = ValidatorVersions(**_TESTING_VALIDATOR_VERSIONS)
    assert {
        name: getattr(validator_versions, name) for name in _TESTING_VALIDATOR_VERSIONS
    } == _TESTING_VALIDATOR_VERSIONS
    assert validator_versions.schemaKey == "ValidatorVersions"


@pytest.mark.ai_generated
@pytest.mark.parametrize("validator", sorted(_TESTING_VALIDATOR_VERSIONS))
def test_validator_versions_missing(validator: str) -> None:
    """Leaving out any validator is an error"""
    versions = {
        name: version
        for name, version in _TESTING_VALIDATOR_VERSIONS.items()
        if name != validator
    }
    with pytest.raises(ValidationError) as exc:
        ValidatorVersions(**versions)
    assert [(err["loc"], err["type"]) for err in exc.value.errors()] == [
        ((validator,), "missing")
    ]


@pytest.mark.ai_generated
def test_validator_versions_extra() -> None:
    """A validator that is not a field is an error"""
    with pytest.raises(ValidationError) as exc:
        ValidatorVersions.model_validate(
            dict(_TESTING_VALIDATOR_VERSIONS, spikeinterface="0.101.0")
        )
    assert [(err["loc"], err["type"]) for err in exc.value.errors()] == [
        (("spikeinterface",), "extra_forbidden")
    ]


@pytest.mark.ai_generated
@pytest.mark.parametrize("validator", sorted(_TESTING_VALIDATOR_VERSIONS))
@pytest.mark.parametrize(
    "version",
    [
        "",
        "latest",
        "0.75",
        "v0.75.0",
        "0.75.0.1",
        "0.75.0rc1",
        "0.75.0-beta.1",
        "0.75.0.post1",
        "0.75.0+12.gabc123",
        " 0.75.0",
    ],
)
def test_validator_versions_not_semantic(validator: str, version: str) -> None:
    """Only a plain MAJOR.MINOR.PATCH release version is accepted"""
    with pytest.raises(ValidationError) as exc:
        ValidatorVersions(**dict(_TESTING_VALIDATOR_VERSIONS, **{validator: version}))
    assert [(err["loc"], err["type"]) for err in exc.value.errors()] == [
        ((validator,), "string_pattern_mismatch")
    ]


@pytest.mark.ai_generated
def test_dandiset_content_validation_coherence(
    draft_dandiset_metadata: Dict[str, Any],
) -> None:
    """Content validation can pass only once it has completed, and complete only
    with required validator versions."""
    dandiset = Dandiset(**draft_dandiset_metadata)
    assert dandiset.validationRequiredVersions is None
    assert dandiset.contentValidationCompleted is False
    assert dandiset.contentValidationPassed is False
    properties = Dandiset.model_json_schema()["properties"]
    for name in ("contentValidationCompleted", "contentValidationPassed"):
        # A boolean, never null
        assert properties[name]["type"] == "boolean"
        assert properties[name]["readOnly"] is True

    with_versions = dict(
        draft_dandiset_metadata, validationRequiredVersions=_TESTING_VALIDATOR_VERSIONS
    )
    for completed, passed in [(False, False), (True, False), (True, True)]:
        dandiset = Dandiset(
            **with_versions,
            contentValidationCompleted=completed,
            contentValidationPassed=passed,
        )
        assert dandiset.validationRequiredVersions == ValidatorVersions(
            **_TESTING_VALIDATOR_VERSIONS
        )

    with pytest.raises(
        ValidationError,
        match="contentValidationPassed cannot be true unless "
        "contentValidationCompleted is true",
    ):
        Dandiset(**with_versions, contentValidationPassed=True)
    with pytest.raises(
        ValidationError,
        match="contentValidationCompleted cannot be true unless "
        "validationRequiredVersions is set",
    ):
        Dandiset(
            **draft_dandiset_metadata,
            contentValidationCompleted=True,
            contentValidationPassed=True,
        )
    with pytest.raises(ValidationError, match="contentValidationCompleted"):
        Dandiset(**with_versions, contentValidationCompleted=None)
    with pytest.raises(ValidationError, match="validationRequiredVersions"):
        Dandiset(
            **dict(
                draft_dandiset_metadata,
                validationRequiredVersions=dict(
                    _TESTING_VALIDATOR_VERSIONS, pynwb="latest"
                ),
            )
        )


@pytest.mark.ai_generated
def test_dandiset_content_validation_publication(
    published_dandiset_metadata: Dict[str, Any],
) -> None:
    """With validationRequiredVersions set, publication requires a passed validation."""
    # Without required versions, publication is not gated on content validation
    dandiset = Dandiset(**published_dandiset_metadata)
    assert dandiset.contentValidationPassed is False

    with_versions = dict(
        published_dandiset_metadata,
        validationRequiredVersions=_TESTING_VALIDATOR_VERSIONS,
    )
    versions = (
        "dandi==0.75.0, dandischema==0.12.0, nwbinspector==0.7.1, pynwb==3.1.0, "
        "hdmf==4.1.0, bidsValidatorDeno==2.1.0"
    )
    for completed, field, problem in [
        (
            False,
            "contentValidationCompleted",
            "has not completed for the current files",
        ),
        (True, "contentValidationPassed", "found errors"),
    ]:
        with pytest.raises(ValidationError) as exc:
            Dandiset(**with_versions, contentValidationCompleted=completed)
        errors = exc.value.errors()
        assert [err["loc"] for err in errors] == [(field,)]
        assert errors[0]["msg"] == (
            f"Value error, {field} is false: content validation with {versions} "
            f"{problem}, and it must pass before publishing"
        )

    Dandiset(
        **with_versions, contentValidationCompleted=True, contentValidationPassed=True
    )


@pytest.mark.ai_generated
def test_migrate_downgrade_content_validation() -> None:
    """Downgrade below 0.8.1 drops the content validation fields, even if set"""
    content_validation = {
        "validationRequiredVersions": {
            **_TESTING_VALIDATOR_VERSIONS,
            "schemaKey": "ValidatorVersions",
        },
        "contentValidationCompleted": True,
        "contentValidationPassed": False,
    }
    dandiset: Dict[str, Any] = {
        "schemaKey": "Dandiset",
        "schemaVersion": DANDI_SCHEMA_VERSION,
        "identifier": "DANDI:000000",
        **content_validation,
    }
    for target in ("0.8.0", "0.7.0", "0.6.10"):
        downgraded = migrate(dandiset, to_version=target, skip_validation=True)
        assert downgraded == {
            "schemaKey": "Dandiset",
            "schemaVersion": target,
            "identifier": "DANDI:000000",
        }
    # original is not modified
    assert {k: dandiset[k] for k in content_validation} == content_validation
