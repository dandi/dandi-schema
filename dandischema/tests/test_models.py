from enum import Enum
from inspect import isclass
from typing import Any, Dict, List, Literal, Optional, Type, Union, cast

import anys
import pydantic
from pydantic import BaseModel, ConfigDict, Field, ValidationError
import pytest

from dandischema.conf import get_instance_config

from .utils import DOI_PREFIX, INSTANCE_NAME, basic_publishmeta, skipif_no_doi_prefix
from .. import models
from ..models import (
    DANDI_NSKEY,
    AccessRequirements,
    AccessType,
    Affiliation,
    AgeReferenceType,
    Asset,
    BaseType,
    CommonModel,
    Contributor,
    DandiBaseModel,
    Dandiset,
    DigestType,
    IdentifierType,
    LicenseType,
    Organization,
    ParticipantRelationType,
    Person,
    PropertyValue,
    PublishedDandiset,
    RelationType,
    Resource,
    RoleType,
    ValidatorType,
)
from ..utils import TransitionalGenerateJsonSchema

_INSTANCE_CONFIG = get_instance_config()


@pytest.fixture
def base_dandiset_metadata() -> dict[str, Any]:
    """
    Fixture providing basic Dandiset metadata for constructing a `Dandiset` instance.

    Returns:
    Dict[str, Any]
        A dictionary containing basic Dandiset metadata without `doi`, `datePublished`,
        and `publishedBy`, suitable for constructing a `Dandiset` instance but not a
        `PublishedDandiset` instance.

    Note:
        This metadata is returned by a fixture to ensure that each test receives a fresh
        copy of the metadata dictionary.
    """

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
        "assetsSummary": {
            "numberOfBytes": 0,
            "numberOfFiles": 0,
            "dataStandard": [{"name": "NWB"}],
            "approach": [{"name": "electrophysiology"}],
            "measurementTechnique": [{"name": "two-photon microscopy technique"}],
            "species": [{"name": "Human"}],
        },
        "manifestLocation": [
            "https://api.dandiarchive.org/api/dandisets/999999/versions/draft/assets/"
        ],
        "url": "https://dandiarchive.org/dandiset/999999/draft",
    }


@pytest.mark.parametrize(
    ("y_type", "anys_value"),
    [
        (int, anys.ANY_INT),
        (str, anys.ANY_STR),
        (list, anys.ANY_LIST),
        (dict, anys.ANY_DICT),
    ],
)
def test_serialize_anys_values(y_type: type, anys_value: anys.AnyBase) -> None:
    """
    Test the serialization of invalid model instances constructed with the
    `model_construct` method containing `anys` values.
    """

    class NewModel(DandiBaseModel):
        x: int
        y: y_type  # type: ignore[valid-type]

    m = NewModel.model_construct(x=42, y=anys_value)

    m_serialized = m.model_dump()
    x = m_serialized["x"]
    y = m_serialized["y"]

    # Verify that `x` serialized as expected, as an int of value 42
    assert type(x) is int
    assert x == 42

    # Verify that `y` serialized as itself
    assert y is anys_value


def test_dandiset() -> None:
    assert Dandiset.model_construct()  # type: ignore[call-arg]


def test_asset() -> None:
    assert Asset.model_construct()  # type: ignore[call-arg]


def test_asset_digest() -> None:
    # Fields needed (beyond the bare asset fields) to make an instance a
    # complete, published ``Asset`` so the ``datePublished``-gated checks (e.g.
    # the sha2_256 requirement, formerly on ``PublishedAsset``) actually run.
    pub_extra: Dict[str, Any] = {
        "id": "dandiasset:6668d37f-e842-4b73-8c20-082a1dd0d31a",
        "identifier": "6668d37f-e842-4b73-8c20-082a1dd0d31a",
        "contentUrl": ["https://example.com/asset"],
        "publishedBy": "https://example.com/dandi/publish",
        "datePublished": "2021-01-01T00:00:00+00:00",
    }

    with pytest.raises(pydantic.ValidationError) as exc:
        models.BareAsset(
            contentSize=100, encodingFormat="nwb", digest={"sha1": ""}, path="/"
        )

    # Assert validation failed at the `digest` attribute because the provided dictionary
    # key is not one of the DigestType enum values.
    assert len(exc.value.errors()) == 1
    err = exc.value.errors()[0]
    assert err["type"] == "enum"
    assert err["loc"] == ("digest", "sha1", "[key]")

    digest = 32 * "a"
    digest_model = {models.DigestType.dandi_etag: digest}
    with pytest.raises(pydantic.ValidationError) as exc:
        models.BareAsset(
            contentSize=100, encodingFormat="nwb", digest=digest_model, path="/"
        )
    assert any(
        "Digest must have an appropriate dandi-etag value." in val
        for val in set(el["msg"] for el in exc.value.errors())
    )
    digest = 32 * "a" + "-1"
    digest_model = {models.DigestType.dandi_etag: digest}
    models.BareAsset(
        contentSize=100, encodingFormat="nwb", digest=digest_model, path="/"
    )
    with pytest.raises(pydantic.ValidationError) as exc:
        models.Asset(
            contentSize=100,
            encodingFormat="nwb",
            digest={models.DigestType.dandi_etag: digest, "sha1": ""},
            path="/",
            **pub_extra,
        )

    # Assert validation failed at the `digest` attribute because the provided dictionary
    # key is not one of the DigestType enum values.
    assert any(
        err["type"] == "enum" and err["loc"] == ("digest", "sha1", "[key]")
        for err in exc.value.errors()
    )

    digest_model = {
        models.DigestType.dandi_etag: digest,
        models.DigestType.sha2_256: 63 * "a",
    }
    with pytest.raises(pydantic.ValidationError) as exc:
        models.Asset(
            contentSize=100,
            encodingFormat="nwb",
            digest=digest_model,
            path="/",
            **pub_extra,
        )
    assert any(
        "Digest must have an appropriate sha2_256 value." in el["msg"]
        for el in exc.value.errors()
    )
    digest_model = {
        models.DigestType.dandi_etag: digest,
        models.DigestType.sha2_256: 64 * "a",
    }
    # A complete published asset with a valid etag and sha2_256 is valid.
    models.Asset(
        contentSize=100,
        encodingFormat="nwb",
        digest=digest_model,
        path="/",
        **pub_extra,
    )
    digest_model = {
        models.DigestType.dandi_etag: digest,
    }
    with pytest.raises(pydantic.ValidationError) as exc:
        models.Asset(
            contentSize=100,
            encodingFormat="nwb",
            digest=digest_model,
            path="/",
            **pub_extra,
        )
    assert any(
        "A non-zarr asset must have a sha2_256." in el["msg"]
        for el in exc.value.errors()
    )

    digest = 32 * "a"
    digest_model = {models.DigestType.dandi_zarr_checksum: digest}
    with pytest.raises(pydantic.ValidationError) as exc:
        models.BareAsset(
            contentSize=100,
            encodingFormat="application/x-zarr",
            digest=digest_model,
            path="/",
        )
    assert any(
        "Digest must have an appropriate dandi-zarr-checksum value." in val
        for val in set(el["msg"] for el in exc.value.errors())
    )
    digest = f"{32 * 'a'}-1--42"
    digest_model = {models.DigestType.dandi_zarr_checksum: digest}
    with pytest.raises(pydantic.ValidationError) as exc:
        models.BareAsset(
            contentSize=100,
            encodingFormat="application/x-zarr",
            digest=digest_model,
            path="/",
        )
    assert any(
        "contentSize 100 is not equal to the checksum size 42." in val
        for val in set(el["msg"] for el in exc.value.errors())
    )
    # A complete published zarr asset (valid zarr checksum, no sha2_256) is
    # valid: zarr assets are exempt from the published-asset sha2_256
    # requirement that applies to non-zarr assets.
    digest = f"{32 * 'a'}-1--100"
    digest_model = {models.DigestType.dandi_zarr_checksum: digest}
    models.Asset(
        contentSize=100,
        encodingFormat="application/x-zarr",
        digest=digest_model,
        path="/",
        **pub_extra,
    )
    digest_model = {
        models.DigestType.dandi_zarr_checksum: digest,
        models.DigestType.dandi_etag: digest + "-1",
    }
    with pytest.raises(pydantic.ValidationError) as exc:
        models.BareAsset(
            contentSize=100,
            encodingFormat="application/x-zarr",
            digest=digest_model,
            path="/",
        )
    assert any(
        "Digest cannot have both etag and zarr checksums." in val
        for val in set(el["msg"] for el in exc.value.errors())
    )
    with pytest.raises(pydantic.ValidationError) as exc:
        models.Asset(
            contentSize=100,
            encodingFormat="application/x-zarr",
            digest=digest_model,
            path="/",
            **pub_extra,
        )
    assert any(
        "Digest cannot have both etag and zarr checksums." in val
        for val in set(el["msg"] for el in exc.value.errors())
    )
    digest_model = {}
    with pytest.raises(pydantic.ValidationError) as exc:
        models.BareAsset(
            contentSize=100,
            encodingFormat="application/x-zarr",
            digest=digest_model,
            path="/",
        )
    assert any(
        "A zarr asset must have a zarr checksum." in val
        for val in set(el["msg"] for el in exc.value.errors())
    )
    with pytest.raises(pydantic.ValidationError) as exc:
        models.Asset(
            contentSize=100,
            encodingFormat="application/x-zarr",
            digest=digest_model,
            path="/",
            **pub_extra,
        )
    assert any(
        "A zarr asset must have a zarr checksum." in val
        for val in set(el["msg"] for el in exc.value.errors())
    )


@pytest.mark.parametrize(
    "enumtype,values",
    [
        (
            AccessType,
            {
                "OpenAccess": "dandi:OpenAccess",
                "EmbargoedAccess": "dandi:EmbargoedAccess",
                # "RestrictedAccess": "dandi:RestrictedAccess",
            },
        ),
        (
            RoleType,
            {
                "Author": "dcite:Author",
                "Conceptualization": "dcite:Conceptualization",
                "ContactPerson": "dcite:ContactPerson",
                "DataCollector": "dcite:DataCollector",
                "DataCurator": "dcite:DataCurator",
                "DataManager": "dcite:DataManager",
                "FormalAnalysis": "dcite:FormalAnalysis",
                "FundingAcquisition": "dcite:FundingAcquisition",
                "Investigation": "dcite:Investigation",
                "Maintainer": "dcite:Maintainer",
                "Methodology": "dcite:Methodology",
                "Producer": "dcite:Producer",
                "ProjectLeader": "dcite:ProjectLeader",
                "ProjectManager": "dcite:ProjectManager",
                "ProjectMember": "dcite:ProjectMember",
                "ProjectAdministration": "dcite:ProjectAdministration",
                "Researcher": "dcite:Researcher",
                "Resources": "dcite:Resources",
                "Software": "dcite:Software",
                "Supervision": "dcite:Supervision",
                "Validation": "dcite:Validation",
                "Visualization": "dcite:Visualization",
                "Funder": "dcite:Funder",
                "Sponsor": "dcite:Sponsor",
                "StudyParticipant": "dcite:StudyParticipant",
                "Affiliation": "dcite:Affiliation",
                "EthicsApproval": "dcite:EthicsApproval",
                "Other": "dcite:Other",
            },
        ),
        (
            RelationType,
            {
                "IsCitedBy": "dcite:IsCitedBy",
                "Cites": "dcite:Cites",
                "IsSupplementTo": "dcite:IsSupplementTo",
                "IsSupplementedBy": "dcite:IsSupplementedBy",
                "IsContinuedBy": "dcite:IsContinuedBy",
                "Continues": "dcite:Continues",
                "Describes": "dcite:Describes",
                "IsDescribedBy": "dcite:IsDescribedBy",
                "HasMetadata": "dcite:HasMetadata",
                "IsMetadataFor": "dcite:IsMetadataFor",
                "HasVersion": "dcite:HasVersion",
                "IsVersionOf": "dcite:IsVersionOf",
                "IsNewVersionOf": "dcite:IsNewVersionOf",
                "IsPreviousVersionOf": "dcite:IsPreviousVersionOf",
                "IsPartOf": "dcite:IsPartOf",
                "HasPart": "dcite:HasPart",
                "IsReferencedBy": "dcite:IsReferencedBy",
                "References": "dcite:References",
                "IsDocumentedBy": "dcite:IsDocumentedBy",
                "Documents": "dcite:Documents",
                "IsCompiledBy": "dcite:IsCompiledBy",
                "Compiles": "dcite:Compiles",
                "IsVariantFormOf": "dcite:IsVariantFormOf",
                "IsOriginalFormOf": "dcite:IsOriginalFormOf",
                "IsIdenticalTo": "dcite:IsIdenticalTo",
                "IsReviewedBy": "dcite:IsReviewedBy",
                "Reviews": "dcite:Reviews",
                "IsDerivedFrom": "dcite:IsDerivedFrom",
                "IsSourceOf": "dcite:IsSourceOf",
                "IsRequiredBy": "dcite:IsRequiredBy",
                "Requires": "dcite:Requires",
                "Obsoletes": "dcite:Obsoletes",
                "IsObsoletedBy": "dcite:IsObsoletedBy",
                "IsPublishedIn": "dcite:IsPublishedIn",
            },
        ),
        (
            ParticipantRelationType,
            {
                "isChildOf": "dandi:isChildOf",
                "isDizygoticTwinOf": "dandi:isDizygoticTwinOf",
                "isMonozygoticTwinOf": "dandi:isMonozygoticTwinOf",
                "isSiblingOf": "dandi:isSiblingOf",
                "isParentOf": "dandi:isParentOf",
            },
        ),
        (
            LicenseType,
            {member.name: member.value for member in _INSTANCE_CONFIG.licenses},
        ),
        (
            IdentifierType,
            {
                "doi": "dandi:doi",
                "orcid": "dandi:orcid",
                "ror": "dandi:ror",
                "dandi": "dandi:dandi",
                "rrid": "dandi:rrid",
            },
        ),
        (
            DigestType,
            {
                "md5": "dandi:md5",
                "sha1": "dandi:sha1",
                "sha2_256": "dandi:sha2-256",
                "sha3_256": "dandi:sha3-256",
                "blake2b_256": "dandi:blake2b-256",
                "blake3": "dandi:blake3",
                "dandi_etag": "dandi:dandi-etag",
                "dandi_zarr_checksum": "dandi:dandi-zarr-checksum",
            },
        ),
        (
            AgeReferenceType,
            {
                "BirthReference": "dandi:BirthReference",
                "GestationalReference": "dandi:GestationalReference",
            },
        ),
        pytest.param(
            ValidatorType,
            {
                "dandi": "dandi",
                "dandischema": "dandischema",
                "nwbinspector": "nwbinspector",
                "pynwb": "pynwb",
                "hdmf": "hdmf",
                "bids_validator_deno": "bids-validator-deno",
            },
            marks=pytest.mark.ai_generated,
        ),
    ],
)
def test_types(enumtype: Type[Enum], values: Dict[str, str]) -> None:
    assert {v.name: v.value for v in enumtype} == values


def test_autogenerated_titles() -> None:
    schema = Asset.model_json_schema(schema_generator=TransitionalGenerateJsonSchema)
    assert schema["title"] == "Asset"
    assert schema["properties"]["schemaVersion"]["title"] == "Schema Version"
    assert schema["$defs"]["PropertyValue"]["title"] == "Property Value"


@skipif_no_doi_prefix
def test_dandimeta_1(base_dandiset_metadata: dict[str, Any]) -> None:
    """checking basic metadata for publishing"""

    assert DOI_PREFIX is not None

    # The base metadata is a valid draft (no datePublished), so it validates as a
    # Dandiset (and, since PublishedDandiset is now an alias of Dandiset, as that
    # too).
    Dandiset(**base_dandiset_metadata)

    # Setting datePublished marks the record published and triggers the
    # publish-only requirements. The draft id/url/assetsSummary and the missing
    # publishedBy/doi are each reported against their own field.
    publishing = dict(base_dandiset_metadata, datePublished="2021-01-01T00:00:00+00:00")
    with pytest.raises(ValidationError) as exc:
        Dandiset(**publishing)
    by_field = {err["loc"][0]: err["msg"] for err in exc.value.errors()}
    expected = {
        "publishedBy": "publishedBy is required for a published Dandiset",
        "url": "url does not match regex",
        "id": "does not match the published-Dandiset pattern",
        "assetsSummary": "A Dandiset containing no files or zero bytes is not publishable",
        "doi": "doi is required for a published Dandiset",
    }
    assert set(by_field) == set(expected)
    for field, substr in expected.items():
        assert substr in by_field[field]

    # after adding basic meta required to publish: doi, datePublished, publishedBy, assetsSummary,
    # so PublishedDandiset should work
    base_dandiset_metadata["url"] = "https://dandiarchive.org/dandiset/999999/0.0.0"
    base_dandiset_metadata["id"] = f"{INSTANCE_NAME}:999999/0.0.0"
    base_dandiset_metadata["version"] = "0.0.0"
    base_dandiset_metadata.update(
        basic_publishmeta(INSTANCE_NAME, dandi_id="999999", prefix=DOI_PREFIX)
    )
    base_dandiset_metadata["assetsSummary"].update(
        **{"numberOfBytes": 1, "numberOfFiles": 1}
    )

    # Test that releaseNotes is optional (can be omitted)
    dandiset_without_notes = PublishedDandiset(**base_dandiset_metadata)
    assert dandiset_without_notes.releaseNotes is None

    # Test that releaseNotes can be set to a string value
    base_dandiset_metadata["releaseNotes"] = "Releasing during testing"
    dandiset_with_notes = PublishedDandiset(**base_dandiset_metadata)
    assert dandiset_with_notes.releaseNotes == "Releasing during testing"

    # Test that releaseNotes appears in model_dump
    dumped = dandiset_with_notes.model_dump(exclude_none=True)
    assert "releaseNotes" in dumped
    assert dumped["releaseNotes"] == "Releasing during testing"


def test_dandiset_publication_coherence(
    base_dandiset_metadata: dict[str, Any],
) -> None:
    """A draft Dandiset (no datePublished) must not carry publication-only fields."""
    Dandiset(**base_dandiset_metadata)  # a valid draft

    draft_with_pub_field = dict(
        base_dandiset_metadata,
        publishedBy="https://example.com/dandi/publish",
    )
    with pytest.raises(ValidationError) as exc:
        Dandiset(**draft_with_pub_field)
    assert (
        "publishedBy is not allowed unless datePublished is set"
        in exc.value.errors()[0]["msg"]
    )


VALIDATOR_VERSIONS = {
    "dandi": "0.75.0",
    "dandischema": "0.12.0",
    "nwbinspector": "0.7.1",
    "pynwb": "3.1.0",
    "hdmf": "4.1.0",
    "bids-validator-deno": "2.1.0",
}


@pytest.fixture
def published_dandiset_metadata(
    base_dandiset_metadata: dict[str, Any],
) -> dict[str, Any]:
    """Metadata of a published Dandiset, with or without a configured DOI prefix"""
    meta = dict(
        base_dandiset_metadata,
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
def test_dandiset_content_validation_coherence(
    base_dandiset_metadata: dict[str, Any],
) -> None:
    """Content validation can pass only once it has completed, and complete only
    with required validator versions."""
    dandiset = Dandiset(**base_dandiset_metadata)
    assert dandiset.validationRequiredVersions is None
    assert dandiset.contentValidationCompleted is False
    assert dandiset.contentValidationPassed is False
    properties = Dandiset.model_json_schema()["properties"]
    for name in ("contentValidationCompleted", "contentValidationPassed"):
        # A boolean, never null
        assert properties[name]["type"] == "boolean"
        assert properties[name]["readOnly"] is True

    with_versions = dict(
        base_dandiset_metadata, validationRequiredVersions=VALIDATOR_VERSIONS
    )
    for completed, passed in [(False, False), (True, False), (True, True)]:
        dandiset = Dandiset(
            **with_versions,
            contentValidationCompleted=completed,
            contentValidationPassed=passed,
        )
        assert dandiset.validationRequiredVersions == {
            ValidatorType(k): v for k, v in VALIDATOR_VERSIONS.items()
        }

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
            **base_dandiset_metadata,
            contentValidationCompleted=True,
            contentValidationPassed=True,
        )
    with pytest.raises(ValidationError, match="contentValidationCompleted"):
        Dandiset(**with_versions, contentValidationCompleted=None)
    with pytest.raises(ValidationError, match="validationRequiredVersions"):
        Dandiset(
            **dict(
                base_dandiset_metadata,
                validationRequiredVersions={**VALIDATOR_VERSIONS, "unknown": "1.0.0"},
            )
        )


@pytest.mark.ai_generated
def test_dandiset_content_validation_publication(
    published_dandiset_metadata: dict[str, Any],
) -> None:
    """With validationRequiredVersions set, publication requires a passed validation."""
    # Without required versions, publication is not gated on content validation
    dandiset = Dandiset(**published_dandiset_metadata)
    assert dandiset.contentValidationPassed is False

    with_versions = dict(
        published_dandiset_metadata, validationRequiredVersions=VALIDATOR_VERSIONS
    )
    versions = (
        "dandi==0.75.0, dandischema==0.12.0, nwbinspector==0.7.1, pynwb==3.1.0, "
        "hdmf==4.1.0, bids-validator-deno==2.1.0"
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


def test_asset_publication_coherence() -> None:
    """A non-``None`` ``datePublished`` gates the published-asset requirements."""
    valid_etag = 32 * "a" + "-1"
    valid_sha256 = 64 * "a"
    server_fields: Dict[str, Any] = {
        "id": "dandiasset:6668d37f-e842-4b73-8c20-082a1dd0d31a",
        "identifier": "6668d37f-e842-4b73-8c20-082a1dd0d31a",
        "contentUrl": ["https://example.com/asset"],
        "contentSize": 100,
        "encodingFormat": "application/x-nwb",
        "path": "/",
    }

    # An unpublished server asset needs only an etag (no sha2_256 required) and
    # must not carry publishedBy.
    Asset(**server_fields, digest={DigestType.dandi_etag: valid_etag})
    with pytest.raises(ValidationError) as exc:
        Asset(
            **server_fields,
            digest={DigestType.dandi_etag: valid_etag},
            publishedBy="https://example.com/dandi/publish",
        )
    assert (
        "publishedBy is not allowed unless datePublished is set"
        in exc.value.errors()[0]["msg"]
    )

    # A complete published asset (publishedBy, a published id and a sha2_256)
    # validates.
    Asset(
        **server_fields,
        digest={
            DigestType.dandi_etag: valid_etag,
            DigestType.sha2_256: valid_sha256,
        },
        publishedBy="https://example.com/dandi/publish",
        datePublished="2021-01-01T00:00:00+00:00",
    )

    # A published asset whose id is not a published-asset id is rejected.
    with pytest.raises(ValidationError) as exc:
        Asset(
            **{**server_fields, "id": "not-a-dandiasset-id"},
            digest={
                DigestType.dandi_etag: valid_etag,
                DigestType.sha2_256: valid_sha256,
            },
            publishedBy="https://example.com/dandi/publish",
            datePublished="2021-01-01T00:00:00+00:00",
        )
    assert "does not match the published-asset pattern" in exc.value.errors()[0]["msg"]


def test_schemakey() -> None:
    # ``PublishedAsset``/``PublishedDandiset`` are deprecated aliases of
    # ``Asset``/``Dandiset``, so under their alias names ``dir(models)`` yields
    # the consolidated class whose ``schemaKey`` default is the base class name.
    typemap = {
        "PublishedAsset": "Asset",
        "PublishedDandiset": "Dandiset",
    }
    for val in dir(models):
        if val in ["BaseModel"]:
            continue
        klass = getattr(models, val)
        if isclass(klass) and issubclass(klass, pydantic.BaseModel):
            assert "schemaKey" in klass.model_fields
            if val in typemap:
                assert typemap[val] == klass.model_fields["schemaKey"].default
            else:
                assert val == klass.model_fields["schemaKey"].default


def test_duplicate_classes() -> None:
    qnames: Dict[str, type] = {}

    def check_qname(qname: str, klass: type) -> None:
        if (
            qname
            in [
                "dandi:id",
                "dandi:schemaKey",
            ]
            or qname.startswith("schema")
            or qname.startswith("prov")
        ):
            return
        if qname in qnames:
            t = qnames[qname]

            if issubclass(klass, (t,)):
                return
            elif issubclass(t, klass):
                qnames[qname] = klass
                return
            if qname == "dandi:repository" and {t.__name__, klass.__name__} == {
                "Resource",
                "CommonModel",
            }:
                return
            if qname == "dandi:relation" and {t.__name__, klass.__name__} == {
                "Resource",
                "RelatedParticipant",
            }:
                return
            if qname in "dandi:approach" and {t.__name__, klass.__name__} == {
                "Asset",
                "AssetsSummary",
            }:
                return
            if qname == "dandi:dataStandard" and {t.__name__, klass.__name__} == {
                "Asset",
                "AssetsSummary",
            }:
                return
            if qname == "dandi:species" and {t.__name__, klass.__name__} == {
                "Participant",
                "AssetsSummary",
            }:
                return
            # ``publishedBy`` lives on both ``Asset`` and ``Dandiset`` since the
            # shared ``Publishable`` mixin was removed during consolidation.
            if qname == "dandi:publishedBy" and {t.__name__, klass.__name__} == {
                "Asset",
                "Dandiset",
            }:
                return
            raise ValueError(f"{qname},{klass} already exists {qnames[qname]}")
        qnames[qname] = klass

    modelnames = dir(models)
    modelnames.remove("BaseModel")
    modelnames.remove("DandiBaseModel")
    for val in modelnames:
        klass = getattr(models, val)
        if not isclass(klass) or not issubclass(klass, pydantic.BaseModel):
            continue
        if hasattr(klass, "_ldmeta"):
            name = klass.__name__
            if "nskey" in klass._ldmeta.default:
                qname = f'{klass._ldmeta.default["nskey"]}:{name}'
            else:
                qname = f"{DANDI_NSKEY}:{name}"
            check_qname(qname, klass)
        for name, field in klass.model_fields.items():
            if (
                isinstance(field.json_schema_extra, dict)
                and "nskey" in field.json_schema_extra
            ):
                qname = cast(str, field.json_schema_extra["nskey"]) + ":" + name
            else:
                qname = f"{DANDI_NSKEY}:{name}"
            check_qname(qname, klass)


def test_properties_mismatch() -> None:
    prop_names = {}
    errors = []
    modelnames = dir(models)
    modelnames.remove("BaseModel")
    modelnames.remove("DandiBaseModel")
    modelnames.remove("CommonModel")
    modelnames.remove("Contributor")
    for val in modelnames:
        klass = getattr(models, val)
        if not isclass(klass) or not issubclass(klass, pydantic.BaseModel):
            continue
        if not hasattr(klass, "_ldmeta") or "nskey" not in klass._ldmeta.default:
            errors.append(f"{klass} does not have nskey")
        for name, field in klass.model_fields.items():
            if field.json_schema_extra is None:
                nskey = "dandi"
            else:
                assert isinstance(field.json_schema_extra, dict)
                nskey = cast(str, field.json_schema_extra.get("nskey", "dandi"))
            if name not in prop_names:
                prop_names[name] = nskey
            elif nskey != prop_names[name]:
                errors.append(
                    f"{klass}:{name} has multiple nskeys: {nskey}, {prop_names[name]}"
                )
    assert errors == []


class TempKlass1(DandiBaseModel):
    contributor: Optional[List[Union[Organization, Person]]] = None
    schemaKey: Literal["TempKlass1"] = Field(
        "TempKlass1", validate_default=True, json_schema_extra={"readOnly": True}
    )


def test_schemakey_roundtrip() -> None:
    contributor = [
        {
            "name": "first",
            "roleName": [],
            "schemaKey": "Person",
            "affiliation": [],
            "includeInCitation": True,
        },
        {
            "name": "last2, first2",
            "email": "nospam@dandiarchive.org",
            "roleName": ["dcite:ContactPerson"],
            "schemaKey": "Person",
            "affiliation": [],
            "includeInCitation": True,
        },
    ]
    with pytest.raises(pydantic.ValidationError):
        TempKlass1(contributor=contributor)
    contributor[0]["name"] = ", "
    with pytest.raises(pydantic.ValidationError):
        TempKlass1(contributor=contributor)
    contributor[0]["name"] = "last, first"
    klassobj = TempKlass1(contributor=contributor)
    assert klassobj.contributor is not None and all(
        isinstance(val, Person) for val in klassobj.contributor
    )


class TempKlass2(DandiBaseModel):
    contributor: Person
    schemaKey: Literal["TempKlass2"] = Field(
        "TempKlass2", validate_default=True, json_schema_extra={"readOnly": True}
    )


@pytest.mark.parametrize("name", ["Mitášová, Helena", "O'Brien, Claire"])
def test_name_regex(name: str) -> None:
    contributor = {
        "name": name,
        "roleName": [],
        "schemaKey": "Person",
        "affiliation": [],
        "includeInCitation": True,
    }
    TempKlass2(contributor=contributor)


def test_resource() -> None:
    with pytest.raises(pydantic.ValidationError):
        Resource(relation=RelationType.IsCitedBy)
    Resource(identifier="123", relation=RelationType.IsCitedBy)
    Resource(url="http://example.org/resource", relation=RelationType.IsCitedBy)


def test_basetype() -> None:
    props = BaseType.model_json_schema(schema_generator=TransitionalGenerateJsonSchema)[
        "properties"
    ]
    identifier = props["identifier"]
    assert "anyOf" not in identifier
    assert identifier.get("maxLength") == 1000
    key = props["schemaKey"]
    assert key["const"] == "BaseType"


def test_https_regex() -> None:
    props = Affiliation.model_json_schema(
        schema_generator=TransitionalGenerateJsonSchema
    )["properties"]["identifier"]
    assert props["format"] == "uri"
    assert props.get("maxLength") == 1000


def test_schemakey_in_required() -> None:
    props = Affiliation.model_json_schema(
        schema_generator=TransitionalGenerateJsonSchema
    )["required"]
    assert "schemaKey" in props


@pytest.mark.parametrize("value", [None, [], {}, (), ""])
def test_propertyvalue(value: Any) -> None:
    with pytest.raises(pydantic.ValidationError):
        PropertyValue(value=value)


def test_propertyvalue_valid() -> None:
    PropertyValue(value=1)


def test_propertyvalue_json() -> None:
    reqprops = PropertyValue.model_json_schema(
        schema_generator=TransitionalGenerateJsonSchema
    )["$defs"]["PropertyValue"]["required"]
    assert "value" == reqprops[1]


def test_embargoedaccess() -> None:
    with pytest.raises(pydantic.ValidationError):
        CommonModel(access=[AccessRequirements(status=AccessType.EmbargoedAccess)])
    CommonModel(
        access=[
            AccessRequirements(
                status=AccessType.EmbargoedAccess, embargoedUntil="2022-12-31"
            )
        ]
    )


_NON_CONTACT_PERSON_ROLES_ARGS: List[List[RoleType]] = [
    [],
    [RoleType.Author, RoleType.DataCurator],
    [RoleType.Funder],
]

_CONTACT_PERSON_ROLES_ARGS: List[List[RoleType]] = [
    role_lst + [RoleType.ContactPerson] for role_lst in _NON_CONTACT_PERSON_ROLES_ARGS
]


class TestContributor:

    @pytest.mark.parametrize("roles", _CONTACT_PERSON_ROLES_ARGS)
    def test_contact_person_without_email(self, roles: List[RoleType]) -> None:
        """
        Test creating a `Contributor` instance as a contact person without an email
        """
        with pytest.raises(
            pydantic.ValidationError, match="Contact person must have an email address"
        ):
            Contributor(name="Nemo", roleName=roles)

    @pytest.mark.parametrize("roles", _NON_CONTACT_PERSON_ROLES_ARGS)
    def test_non_contact_person_without_email(self, roles: List[RoleType]) -> None:
        """
        Test creating a `Contributor` instance as a non-contact person without an email
        """
        Contributor(name="Nemo", roleName=roles)

    @pytest.mark.parametrize(
        "roles", _NON_CONTACT_PERSON_ROLES_ARGS + _CONTACT_PERSON_ROLES_ARGS
    )
    def test_with_email(self, roles: List[RoleType]) -> None:
        """
        Test creating a `Contributor` instance with an email
        """
        Contributor(name="Nemo", email="nemo@dandiarchive.org", roleName=roles)

    @pytest.mark.ai_generated
    @pytest.mark.parametrize("model", [Contributor, Organization, Person])
    @pytest.mark.parametrize("name_kwargs", [{}, {"name": None}, {"name": ""}])
    def test_name_required(
        self, model: Type[Contributor], name_kwargs: Dict[str, Any]
    ) -> None:
        """
        Test that `name` is required and non-empty for `Contributor` and subclasses

        (https://github.com/dandi/dandi-schema/issues/442)
        """
        with pytest.raises(pydantic.ValidationError) as exc_info:
            model(**name_kwargs)
        assert [e["loc"] for e in exc_info.value.errors()] == [("name",)]


@pytest.mark.ai_generated
@pytest.mark.parametrize(
    "model",
    [
        m
        for m in vars(models).values()
        if isclass(m) and issubclass(m, BaseType) and m.__module__ == models.__name__
    ],
)
class TestBaseTypeName:
    """
    `name` is required and non-empty for `BaseType` and all its subclasses
    (https://github.com/dandi/dandi-schema/issues/442)
    """

    @pytest.mark.parametrize("name_kwargs", [{}, {"name": None}, {"name": ""}])
    def test_name_required(
        self, model: Type[BaseType], name_kwargs: Dict[str, Any]
    ) -> None:
        with pytest.raises(pydantic.ValidationError) as exc_info:
            model(identifier="UBERON:0004727", **name_kwargs)
        assert [e["loc"] for e in exc_info.value.errors()] == [("name",)]

    def test_with_name(self, model: Type[BaseType]) -> None:
        assert model(name="cochlear nerve").name == "cochlear nerve"


def _get_field_pattern(
    field_name: str,
    model: Type[BaseModel],
) -> str:
    """
    Get the regex pattern for a field in a Pydantic model.

    Parameters
    ----------
    field_name : str
        The name of the field to get the pattern for.
    model : Type[BaseModel]
        The Pydantic model class.

    Returns
    -------
    str
        The regex pattern for the field.
    """
    if field_name not in model.model_fields:
        raise ValueError(f"Field '{field_name}' not found in model '{model.__name__}'")

    field = model.model_fields[field_name]
    for data in field.metadata:
        if hasattr(data, "pattern"):
            assert isinstance(data.pattern, str)
            return data.pattern
    else:
        raise ValueError(
            f"field `{field_name}` in model `{model.__name__}` has no pattern "
            f"constraint"
        )


@pytest.mark.parametrize(
    (
        "clear_dandischema_modules_and_set_env_vars",
        # "exp" means "expected" in the following names
        "exp_id_pattern",
        "exp_doi_prefix_pattern",
        "valid_vendored_fields",
        "invalid_vendored_fields",
    ),
    [
        # === DANDI DANDI instance test cases ===
        # Without any environment variables set. dandischema is unvendorized.
        (
            {},
            r"[A-Z][-A-Z]*",
            r"10\.\d{4,}",
            {
                "dandiset_id": "DANDI-ADHOC:001350/draft",
                "dandiset_identifier": "DANDI-ADHOC:001350",
                "published_dandiset_id": "DANDI-ADHOC:001350/0.250511.1527",
                "published_dandiset_doi": "",
            },
            {
                "dandiset_id": "45:001350/draft",  # Invalid id prefix
                "dandiset_identifier": "DANDI-ADHOC:001350",
                "published_dandiset_id": "DANDI-ADHOC:001350/0.250511.1527",
                "published_dandiset_doi": "",
            },
        ),
        (
            {
                "instance_name": "DANDI",
                "instance_identifier": "RRID:ABC_123456",
                "doi_prefix": "10.48324",
            },
            "DANDI",
            r"10\.48324",
            {
                "dandiset_id": "DANDI:001425/draft",
                "dandiset_identifier": "DANDI:001425",
                "published_dandiset_id": "DANDI:001425/0.250514.0602",
                "published_dandiset_doi": "10.48324/dandi.001425/0.250514.0602",
            },
            {
                "dandiset_id": "DANDI:001425/draft",
                "dandiset_identifier": "DANDI:001425",
                "published_dandiset_id": "DANDI:001425/0.250514.0602",
                # Invalid registrant code in the DOI prefix
                "published_dandiset_doi": "10.1234/dandi.001425/0.250514.0602",
            },
        ),
        (
            {
                "instance_name": "DANDI",
            },
            "DANDI",
            r"10\.\d{4,}",
            {
                "dandiset_id": "DANDI:001425/draft",
                "dandiset_identifier": "DANDI:001425",
                "published_dandiset_id": "DANDI:001425/0.250514.0602",
                "published_dandiset_doi": "10.48324/dandi.001425/0.250514.0602",
            },
            {
                "dandiset_id": "DANDI:001425/draft",
                "dandiset_identifier": "DANDI:001425",
                # Not matching the `ID_PATTERN` regex
                "published_dandiset_id": "DANDI3:001425/0.250514.0602",
                "published_dandiset_doi": "10.48324/dandi.001425/0.250514.0602",
            },
        ),
        # === EMBER DANDI instance test cases ===
        # Without any environment variables set. dandischema is unvendorized.
        (
            {},
            r"[A-Z][-A-Z]*",
            r"10\.\d{4,}",
            {
                "dandiset_id": "DANDI-ADHOC:000005/draft",
                "dandiset_identifier": "ABC:000005",
                "published_dandiset_id": "DANDI-ADHOC:000005/0.250404.1839",
                "published_dandiset_doi": "10.60533/ember-dandi.000005/0.250404.1839",
            },
            {
                "dandiset_id": "DANDI-ADHOC:000005/draft",
                "dandiset_identifier": "ABC:000005",
                "published_dandiset_id": "DANDI-ADHOC:000005/0.250404.1839",
                # Invalid registrant code in the DOI prefix
                "published_dandiset_doi": "10.605/ember-dandi.000005/0.250404.1839",
            },
        ),
        (
            {
                "instance_name": "EMBER-DANDI",
                "instance_identifier": "RRID:ABC_123456",
                "doi_prefix": "10.60533",
            },
            "EMBER-DANDI",
            r"10\.60533",
            {
                "dandiset_id": "EMBER-DANDI:000005/draft",
                "dandiset_identifier": "EMBER-DANDI:000005",
                "published_dandiset_id": "EMBER-DANDI:000005/0.250404.1839",
                "published_dandiset_doi": "10.60533/ember-dandi.000005/0.250404.1839",
            },
            {
                "dandiset_id": "EMBER-DANDI:000005/draft",
                "dandiset_identifier": "EMBER-DANDI:000005",
                # Invalid id prefix
                "published_dandiset_id": "EM:000005/0.250404.1839",
                "published_dandiset_doi": "10.60533/ember-dandi.000005/0.250404.1839",
            },
        ),
    ],
    indirect=["clear_dandischema_modules_and_set_env_vars"],
)
def test_vendorization(
    clear_dandischema_modules_and_set_env_vars: None,
    exp_id_pattern: str,
    exp_doi_prefix_pattern: str,
    # Fields that are valid for the vendorization
    valid_vendored_fields: dict[str, str],
    # Fields that are invalid for the vendorization
    invalid_vendored_fields: dict[str, str],
) -> None:
    """
    Test the vendorization of the DANDI schema
    """
    import dandischema.models as models_

    assert models_.ID_PATTERN == exp_id_pattern
    assert models_.DOI_PREFIX_PATTERN == exp_doi_prefix_pattern

    class VendoredFieldModel(BaseModel):
        """
        A model consisting of fields with vendorized patterns in `dandischema.models`
        """

        dandiset_id: str = Field(pattern=_get_field_pattern("id", models_.Dandiset))
        dandiset_identifier: str = Field(
            pattern=_get_field_pattern("identifier", models_.Dandiset)
        )
        published_dandiset_id: str = Field(
            pattern=_get_field_pattern("id", models_.PublishedDandiset)
        )
        published_dandiset_doi: str = Field(
            pattern=_get_field_pattern("doi", models_.PublishedDandiset)
        )

        model_config = ConfigDict(strict=True)

    # Validate the valid vendored fields against the vendored patterns
    VendoredFieldModel.model_validate(valid_vendored_fields)

    # Validate the invalid vendored fields against the vendored patterns
    with pytest.raises(ValidationError):
        VendoredFieldModel.model_validate(invalid_vendored_fields)


class TestDandisetSameAs:
    def test_not_specified(self, base_dandiset_metadata: dict[str, Any]) -> None:
        """
        Test the case that `sameAs` is not specified in instantiating a `Dandiset`
        """
        dandiset = Dandiset.model_validate(base_dandiset_metadata)
        assert dandiset.sameAs is None

    def test_empty_list(self, base_dandiset_metadata: dict[str, Any]) -> None:
        """
        Test the case that `sameAs` in a `Dandiset` is initialized to an empty list
        """
        base_dandiset_metadata["sameAs"] = []
        dandiset = Dandiset.model_validate(base_dandiset_metadata)
        assert dandiset.sameAs == []

    @pytest.mark.parametrize(
        "dandi_urls",
        [
            ["dandi://DANDI-SANDBOX/123456"],
            ["dandi://DANDI-SANDBOX/123456@draft"],
            ["dandi://DANDI-SANDBOX/123456@1.22.33"],
            ["dandi://DANDI-SANDBOX/123456/path"],
            ["dandi://DANDI-SANDBOX/123456@draft/path"],
            ["dandi://DANDI-SANDBOX/123456@1.22.33/path"],
            ["dandi://EMBER-DANDI/123456"],
            ["dandi://DANDI-SANDBOX/123456", "dandi://EMBER-DANDI/123456"],
            ["dandi://A/123456", "dandi://B/654321"],
        ],
    )
    def test_with_valid_dandi_urls(
        self, dandi_urls: list[str], base_dandiset_metadata: dict[str, Any]
    ) -> None:
        """
        Test the case that `sameAs` is initialized to a list of valid DANDI URLs
        """
        base_dandiset_metadata["sameAs"] = dandi_urls
        dandiset = Dandiset.model_validate(base_dandiset_metadata)
        assert dandiset.sameAs == dandi_urls

    @pytest.mark.parametrize(
        "dandi_urls",
        [
            # List of invalid DANDI URLs
            ["dandi://DANDI-SANDBOX/123456@abc"],
            ["dandi://DANDI-SANDBOX/123456@1.22.33.44"],
            ["dandi://DANDI-SANDBOX/123456/"],
            ["dandi://DANDI-SANDBOX/123456@draft/"],
            ["dandi://DANDI-SANDBOX/123456@1.22.33/"],
            ["http://DANDI-SANDBOX/123456"],  # Not dandi:// scheme
            ["dandi://DANDI- SANDBOX/123456"],  # Containing a space
            ["dandi://"],  # Missing instance name and dandiset id
            ["dandi://DANDI-SANDBOX"],  # Missing dandiset id
            ["dandi://DANDI-SANDBOX/12345"],  # Dandiset id too short
            ["dandi://-DANDI/123456"],  # Invalid instance name
            ["dandi://EMBER3DANDI/123456"],  # Invalid instance name
            ["dandi://DANDI-SANDBOX/123456", "dandi://DANDI- SANDBOX/123456"],
            [42],
            # Value that is not a list
            "DANDI-SANDBOX:123456",
            42,
        ],
    )
    def test_with_invalid_dandi_urls(
        self, dandi_urls: Any, base_dandiset_metadata: dict[str, Any]
    ) -> None:
        """
        Test the case that `sameAs` is initialized to an invalid list of DANDI URLs
        or a value that is not a list
        """
        base_dandiset_metadata["sameAs"] = dandi_urls
        with pytest.raises(ValidationError):
            Dandiset.model_validate(base_dandiset_metadata)
