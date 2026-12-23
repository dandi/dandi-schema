"""Tests of the Dandiset annotation records and the validation record that gates publication"""

from typing import Any, Dict

from pydantic import ValidationError
import pytest

from .utils import DOI_PREFIX, INSTANCE_NAME, basic_publishmeta
from ..consts import DANDI_SCHEMA_VERSION
from ..metadata import generate_context, migrate
from ..models import (
    AnnotationRecord,
    CompletedValidationSummary,
    Dandiset,
    LicenseType,
    PendingValidationSummary,
    RoleType,
    ValidationRecord,
    ValidationSeverity,
    ValidatorVersions,
)
from ..utils import TransitionalGenerateJsonSchema, dandi_jsonschema_validator

_TESTING_VALIDATOR_VERSIONS = {
    "dandiCli": "0.75.0",
    "dandischema": "0.12.0",
    "nwbinspector": "0.7.1",
    "pynwb": "3.1.0",
    "hdmf": "4.1.0",
    "bidsValidatorDeno": "2.1.0",
}
_VERSIONS_STR = (
    "dandiCli==0.75.0, dandischema==0.12.0, nwbinspector==0.7.1, pynwb==3.1.0, "
    "hdmf==4.1.0, bidsValidatorDeno==2.1.0"
)


def _validation_record(**summary: int) -> Dict[str, Any]:
    """A validation record with the testing versions and the given summary"""
    return {
        "schemaKey": "ValidationRecord",
        "validatorVersions": _TESTING_VALIDATOR_VERSIONS,
        "validationSummary": summary,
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
    meta["assetsSummary"] = {"numberOfBytes": 1, "numberOfFiles": 1}
    return meta


@pytest.mark.ai_generated
def test_validator_versions_jsonld_context() -> None:
    """The CLI version field must leave the dandi namespace prefix intact."""
    context = generate_context()["@context"]
    assert context["dandi"] == "http://schema.dandiarchive.org/"
    assert context["dandiCli"]["@id"] == "dandi:dandiCli"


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
def test_validation_summary_jsonld_context() -> None:
    """Give each severity count an RDF predicate within validationSummary."""
    context = generate_context()["@context"]
    assert context["validationSummary"]["@context"] == {
        "ERROR": "dandi:ERROR",
        "WARNING": "dandi:WARNING",
        "INFO": "dandi:INFO",
    }
    # The counts are terms of validationSummary only, not global ones
    assert not {"ERROR", "WARNING", "INFO"} & set(context)


@pytest.mark.ai_generated
def test_validation_record() -> None:
    """A validation record holds validator versions and a summary that starts empty"""
    record = ValidationRecord(validatorVersions=_TESTING_VALIDATOR_VERSIONS)
    assert isinstance(record, AnnotationRecord)
    assert record.schemaKey == "ValidationRecord"
    assert record.validatorVersions == ValidatorVersions(**_TESTING_VALIDATOR_VERSIONS)
    assert isinstance(record.validationSummary, PendingValidationSummary)
    assert record.model_dump(mode="json")["validationSummary"] == {}

    record = ValidationRecord(**_validation_record(ERROR=0, WARNING=2, INFO=5))
    assert record.validationSummary == CompletedValidationSummary(
        ERROR=0, WARNING=2, INFO=5
    )
    assert set(CompletedValidationSummary.model_fields) == {
        severity.value for severity in ValidationSeverity
    }
    assert record.model_dump(mode="json")["validationSummary"] == {
        "ERROR": 0,
        "WARNING": 2,
        "INFO": 5,
    }

    with pytest.raises(ValidationError) as exc:
        ValidationRecord()  # type: ignore[call-arg]
    assert [(err["loc"], err["type"]) for err in exc.value.errors()] == [
        (("validatorVersions",), "missing")
    ]


@pytest.mark.ai_generated
@pytest.mark.parametrize(
    "summary, message",
    [
        ({"ERROR": 0}, "Field required"),
        ({"WARNING": 1, "INFO": 1}, "Field required"),
        ({"ERROR": 0, "WARNING": 0, "INFO": 0, "CRITICAL": 0}, "CRITICAL"),
        ({"ERROR": 0, "WARNING": 0, "INFO": 0, "HINT": 0}, "HINT"),
        ({"ERROR": -1, "WARNING": 0, "INFO": 0}, "greater than or equal to 0"),
        ({"ERROR": None, "WARNING": 0, "INFO": 0}, "valid integer"),
    ],
)
def test_validation_summary_invalid(summary: Dict[str, Any], message: str) -> None:
    """A summary is empty, or counts exactly ERROR, WARNING and INFO"""
    with pytest.raises(ValidationError, match=message):
        ValidationRecord(**_validation_record(**summary))


@pytest.mark.ai_generated
def test_validation_summary_json_schema(
    draft_dandiset_metadata: Dict[str, Any],
) -> None:
    """The Dandiset JSON Schema enforces the same empty-or-complete rule."""
    schema = Dandiset.model_json_schema(schema_generator=TransitionalGenerateJsonSchema)
    validator = dandi_jsonschema_validator(schema)
    assert schema["$defs"]["PendingValidationSummary"]["title"] == (
        "Pending Validation Summary"
    )
    assert schema["$defs"]["CompletedValidationSummary"]["title"] == (
        "Completed Validation Summary"
    )
    data = Dandiset(
        **draft_dandiset_metadata,
        annotationRecords=[_validation_record(ERROR=0, WARNING=0, INFO=0)],
    ).model_dump(mode="json", exclude_none=True)
    validator.validate(data)
    record = data["annotationRecords"][0]
    del record["validationSummary"]
    validator.validate(data)
    record["validationSummary"] = {}
    validator.validate(data)
    for invalid in [
        {"ERROR": 0},
        {"WARNING": 0, "INFO": 0},
        {"ERROR": 0, "WARNING": 0, "INFO": 0, "HINT": 0},
        {"ERROR": 0, "WARNING": -1, "INFO": 0},
        None,
    ]:
        record["validationSummary"] = invalid
        assert not validator.is_valid(data), invalid


@pytest.mark.ai_generated
def test_dandiset_annotation_records(draft_dandiset_metadata: Dict[str, Any]) -> None:
    """A draft accepts validation records in any state"""
    dandiset = Dandiset(**draft_dandiset_metadata)
    assert dandiset.annotationRecords is None
    properties = Dandiset.model_json_schema()["properties"]
    assert properties["annotationRecords"]["readOnly"] is True

    for summary in [
        {},
        {"ERROR": 3, "WARNING": 0, "INFO": 0},
        {"ERROR": 0, "WARNING": 1, "INFO": 2},
    ]:
        dandiset = Dandiset(
            **draft_dandiset_metadata, annotationRecords=[_validation_record(**summary)]
        )
        assert dandiset.annotationRecords == [
            ValidationRecord(**_validation_record(**summary))
        ]

    with pytest.raises(ValidationError, match="validatorVersions"):
        Dandiset(
            **draft_dandiset_metadata,
            annotationRecords=[
                {
                    "schemaKey": "ValidationRecord",
                    "validatorVersions": dict(
                        _TESTING_VALIDATOR_VERSIONS, pynwb="latest"
                    ),
                }
            ],
        )


@pytest.mark.ai_generated
def test_dandiset_validation_record_publication(
    published_dandiset_metadata: Dict[str, Any],
) -> None:
    """A validation record blocks publication unless its summary is non-empty
    and counts no ERROR."""
    # Without a validation record, publication is not gated on content validation
    assert Dandiset(**published_dandiset_metadata).annotationRecords is None
    Dandiset(**published_dandiset_metadata, annotationRecords=[])

    for summary, message in [
        (
            {},
            f"validationSummary is empty: content validation with {_VERSIONS_STR} "
            f"has not completed for the current files, and it must pass before "
            f"publishing",
        ),
        (
            {"ERROR": 2, "WARNING": 0, "INFO": 0},
            f"validationSummary counts 2 ERROR: content validation with "
            f"{_VERSIONS_STR} found errors, and it must pass before publishing",
        ),
    ]:
        with pytest.raises(ValidationError) as exc:
            Dandiset(
                **published_dandiset_metadata,
                annotationRecords=[_validation_record(**summary)],
            )
        errors = exc.value.errors()
        assert [err["loc"] for err in errors] == [("annotationRecords",)]
        assert errors[0]["msg"] == f"Value error, {message}"

    # WARNING and INFO results do not block publication
    Dandiset(
        **published_dandiset_metadata,
        annotationRecords=[_validation_record(ERROR=0, WARNING=4, INFO=9)],
    )
    Dandiset(
        **published_dandiset_metadata,
        annotationRecords=[_validation_record(ERROR=0, WARNING=0, INFO=0)],
    )


@pytest.mark.ai_generated
def test_migrate_downgrade_annotation_records() -> None:
    """Downgrade below 0.8.1 drops the annotation records, even if set"""
    records = [
        dict(
            _validation_record(ERROR=1, WARNING=0, INFO=0),
            validatorVersions={
                **_TESTING_VALIDATOR_VERSIONS,
                "schemaKey": "ValidatorVersions",
            },
        )
    ]
    dandiset: Dict[str, Any] = {
        "schemaKey": "Dandiset",
        "schemaVersion": DANDI_SCHEMA_VERSION,
        "identifier": "DANDI:000000",
        "annotationRecords": records,
    }
    for target in ("0.8.0", "0.7.0", "0.6.10"):
        downgraded = migrate(dandiset, to_version=target, skip_validation=True)
        assert downgraded == {
            "schemaKey": "Dandiset",
            "schemaVersion": target,
            "identifier": "DANDI:000000",
        }
    # original is not modified
    assert dandiset["annotationRecords"] == records
