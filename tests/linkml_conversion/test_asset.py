"""Check Asset validation across the source model and conversion outputs."""

import json
import os
from pathlib import Path
from runpy import run_path

from jsonschema.validators import validator_for
from pydantic import ValidationError
import pytest

pytestmark = pytest.mark.ai_generated

SCHEMA_ROOT = Path(__file__).parents[2] / "dandischema"
ETAG = "dandi:dandi-etag"
SHA256 = "dandi:sha2-256"
ZARR_CHECKSUM = "dandi:dandi-zarr-checksum"
NWB_DIGEST = {
    ETAG: "0ad86bddb4a52602f21bdf403af5462c-1",
    SHA256: "8d1e87886816241d34c0ca248fc564d325c3aae1a35d0b22e01900ab1bd1a442",
}
ASSET_UUID = "a5ad932b-b893-4522-b989-8f406d78e4e0"
NWB = {
    "schemaKey": "Asset",
    "id": f"dandiasset:{ASSET_UUID}",
    "identifier": ASSET_UUID,
    "path": "sub-01/sub-01.nwb",
    "contentSize": 796920,
    "contentUrl": [f"https://api.dandiarchive.org/api/assets/{ASSET_UUID}/download/"],
    "encodingFormat": "application/x-nwb",
    "digest": NWB_DIGEST,
}
ZARR = {
    **NWB,
    "path": "sub-01/sub-01.ome.zarr",
    "contentSize": 100,
    "encodingFormat": "application/x-zarr",
    "digest": {ZARR_CHECKSUM: "a" * 32 + "-1--100"},
}
PUBLICATION = {
    "datePublished": "2021-01-01T00:00:00Z",
    "publishedBy": "https://dandiarchive.org/publish",
}
ETAG_ONLY = {ETAG: NWB_DIGEST[ETAG]}


def cases():
    yield pytest.param(NWB, True, id="draft-nwb-digest-map")
    yield pytest.param(dict(NWB, digest=ETAG_ONLY), True, id="draft-etag-only")
    yield pytest.param({**NWB, **PUBLICATION}, True, id="published-nwb")
    yield pytest.param(ZARR, True, id="draft-zarr")
    yield pytest.param({**ZARR, **PUBLICATION}, True, id="published-zarr")

    for label, digest in (
        ("empty-map", {}),
        ("null-map", None),
        ("digest-string", NWB_DIGEST[ETAG]),
        ("serialized-map", json.dumps(NWB_DIGEST)),
        ("digest-array", list(NWB_DIGEST.items())),
        ("unknown-key", {**NWB_DIGEST, "dandi:unknown": "value"}),
        ("non-string-value", {**NWB_DIGEST, SHA256: 123}),
        ("missing-etag", {SHA256: NWB_DIGEST[SHA256]}),
        ("zarr-checksum-for-nwb", {**NWB_DIGEST, **ZARR["digest"]}),
    ):
        yield pytest.param(dict(NWB, digest=digest), False, id=label)

    yield pytest.param(
        dict(ZARR, digest={**ZARR["digest"], **ETAG_ONLY}), False, id="etag-for-zarr"
    )

    for key, value in (
        ("schemaKey", "BareAsset"),
        ("contentSize", {}),
        ("contentUrl", NWB["contentUrl"][0]),
        ("path", []),
    ):
        yield pytest.param({**NWB, key: value}, False, id=f"invalid-{key}")


def checksum_pattern_cases():
    yield pytest.param(dict(NWB, digest={ETAG: "malformed"}), id="malformed-etag")
    yield pytest.param(
        dict(NWB, digest={ETAG: NWB_DIGEST[ETAG] + "\n"}), id="etag-final-newline"
    )
    yield pytest.param(
        dict(ZARR, digest={ZARR_CHECKSUM: "malformed"}), id="malformed-zarr-checksum"
    )


def conditional_cases():
    yield pytest.param(dict(ZARR, digest=ETAG_ONLY), True, id="missing-zarr-checksum")
    yield pytest.param(dict(NWB, digest=ZARR["digest"]), True, id="missing-blob-etag")
    yield pytest.param(
        {**NWB, **PUBLICATION, "digest": ETAG_ONLY}, True, id="published-missing-sha256"
    )
    yield pytest.param(
        {**NWB, **PUBLICATION, "digest": {**ETAG_ONLY, SHA256: "malformed"}},
        True,
        id="published-malformed-sha256",
    )

    yield pytest.param(
        {
            **NWB,
            **PUBLICATION,
            "digest": {**ETAG_ONLY, SHA256: NWB_DIGEST[SHA256] + "\n"},
        },
        True,
        id="published-sha256-final-newline",
    )

    yield pytest.param(dict(ZARR, contentSize=101), False, id="wrong-zarr-size")
    yield pytest.param(
        {**NWB, **PUBLICATION, "publishedBy": None},
        True,
        id="published-null-publisher",
    )
    yield pytest.param(
        {**ZARR, **PUBLICATION, "datePublished": None},
        True,
        id="draft-null-date-with-publisher",
    )
    yield pytest.param(
        dict(NWB, datePublished=PUBLICATION["datePublished"]),
        True,
        id="published-missing-publisher",
    )
    yield pytest.param(
        dict(NWB, digest=ETAG_ONLY, publishedBy=PUBLICATION["publishedBy"]),
        True,
        id="draft-publisher",
    )
    yield pytest.param(
        {**NWB, **PUBLICATION, "id": ASSET_UUID}, True, id="published-invalid-id"
    )


@pytest.fixture(
    scope="module",
    params=["source", "generated", "models_linkml", "models_pydantic"],
)
def validate_asset(request):
    root = Path(os.environ.get("DANDI_CONVERTED_DIR", SCHEMA_ROOT))
    backend = request.param
    if backend in {"source", "generated"}:
        if backend == "generated":
            Asset = run_path(str(root / "models_linkml.py"))["Asset"]
        elif (SCHEMA_ROOT / "models_orig.py").exists():
            from dandischema.models_orig import Asset
        else:
            from dandischema.models import Asset

        def is_valid(record):
            try:
                obj = Asset.model_validate(record)
            except ValidationError:
                return False
            dumped = obj.model_dump(mode="json", by_alias=True, exclude_none=True)
            assert dumped["digest"] == record["digest"]
            return True

        return backend, is_valid

    schema = json.loads((root / backend / "asset.json").read_text())
    return backend, validator_for(schema)(schema).is_valid


@pytest.mark.parametrize("record, expected", list(cases()))
def test_asset(validate_asset, record, expected):
    _, is_valid = validate_asset
    assert is_valid(record) == expected


@pytest.mark.parametrize("record", list(checksum_pattern_cases()))
def test_digest_patterns(validate_asset, record, request):
    backend, is_valid = validate_asset
    if backend == "models_pydantic":
        request.node.add_marker(
            pytest.mark.xfail(
                reason="Generated Pydantic JSON Schema omits checksum patterns",
                raises=AssertionError,
                strict=True,
            )
        )
    assert not is_valid(record)


@pytest.mark.parametrize("record,direct_rule", list(conditional_cases()))
def test_conditional_asset_rules(validate_asset, record, direct_rule, request):
    backend, is_valid = validate_asset
    # The Pydantic export rejects null outright even without a publication rule.
    rejects_null = backend == "models_pydantic" and None in record.values()
    if (
        backend != "source"
        and not rejects_null
        and not (direct_rule and backend == "models_linkml")
    ):
        request.node.add_marker(
            pytest.mark.xfail(
                reason="Conversion does not encode this conditional Asset rule",
                raises=AssertionError,
                strict=True,
            )
        )
    assert not is_valid(record)
