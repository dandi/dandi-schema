from copy import deepcopy
from enum import Enum
from functools import cache
from inspect import isclass
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, TypeVar, Union, cast, get_args

from jsonschema.protocols import Validator as JsonschemaValidator
import pydantic
import requests

from .consts import (
    ALLOWED_INPUT_SCHEMAS,
    ALLOWED_TARGET_SCHEMAS,
    ALLOWED_VALIDATION_SCHEMAS,
    DANDI_SCHEMA_VERSION,
)
from .exceptions import PydanticValidationError
from . import models
from .utils import (
    TransitionalGenerateJsonSchema,
    _ensure_newline,
    dandi_jsonschema_validator,
    json_object_adapter,
    sanitize_label,
    sanitize_value,
    strip_top_level_optional,
    validate_json,
    version2tuple,
)

# A mapping of the schema keys of DANDI models to the names of their JSON schema files
SCHEMA_MAP = {
    "Dandiset": "dandiset.json",
    "PublishedDandiset": "published-dandiset.json",
    "Asset": "asset.json",
    "PublishedAsset": "published-asset.json",
}


def generate_context() -> dict:
    import pydantic

    field_preamble = {
        "@version": 1.1,
        "dandi": "http://schema.dandiarchive.org/",
        "dcite": "http://schema.dandiarchive.org/datacite/",
        "dandiasset": "http://dandiarchive.org/asset/",
        "DANDI": "http://dandiarchive.org/dandiset/",
        "dct": "http://purl.org/dc/terms/",
        "owl": "http://www.w3.org/2002/07/owl#",
        "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
        "rdfa": "http://www.w3.org/ns/rdfa#",
        "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
        "schema": "http://schema.org/",
        "xsd": "http://www.w3.org/2001/XMLSchema#",
        "skos": "http://www.w3.org/2004/02/skos/core#",
        "prov": "http://www.w3.org/ns/prov#",
        "pav": "http://purl.org/pav/",
        "nidm": "http://purl.org/nidash/nidm#",
        "uuid": "http://uuid.repronim.org/",
        "rs": "http://schema.repronim.org/",
        "RRID": "https://scicrunch.org/resolver/RRID:",
        "ORCID": "https://orcid.org/",
        "ROR": "https://ror.org/",
        "PATO": "http://purl.obolibrary.org/obo/PATO_",
        "spdx": "http://spdx.org/licenses/",
    }
    fields: Dict[str, Any] = {}
    for val in dir(models):
        klass = getattr(models, val)
        if not isclass(klass) or not issubclass(klass, pydantic.BaseModel):
            continue
        if hasattr(klass, "_ldmeta"):
            if "nskey" in klass._ldmeta.default:
                name = klass.__name__
                fields[name] = f'{klass._ldmeta.default["nskey"]}:{name}'
        for name, field in klass.model_fields.items():
            if name == "id":
                fields[name] = "@id"
            elif name == "schemaKey":
                fields[name] = "@type"
            elif name == "digest":
                fields[name] = "@nest"
            elif name not in fields:
                if (
                    isinstance(field.json_schema_extra, dict)
                    and "nskey" in field.json_schema_extra
                ):
                    fields[name] = {
                        "@id": cast(str, field.json_schema_extra["nskey"]) + ":" + name
                    }
                else:
                    fields[name] = {"@id": f"{models.DANDI_NSKEY}:{name}"}

                # The annotation without the top-level optional
                stripped_annotation = strip_top_level_optional(field.annotation)

                # Using stringification to detect present of list in annotation is not
                # ideal, but it works for now. A better solution should be used in the
                # future.
                if "list" in str(stripped_annotation).lower():
                    fields[name]["@container"] = "@set"

                    # Handle the case where the type of the element of a list is
                    # an Enum type
                    type_args = get_args(stripped_annotation)
                    if (
                        len(type_args) == 1
                        and isclass(type_args[0])
                        and issubclass(type_args[0], Enum)
                    ):
                        fields[name]["@type"] = "@id"

                if name == "contributor":
                    fields[name]["@container"] = "@list"
                if (
                    isclass(stripped_annotation)
                    and issubclass(stripped_annotation, Enum)
                    or name in ["url", "hasMember"]
                ):
                    fields[name]["@type"] = "@id"

    for item in models.DigestType:
        fields[item.value] = {"@id": item.value, "@nest": "digest"}
    fields["Dandiset"] = f"{models.DANDI_NSKEY}:Dandiset"
    fields["Asset"] = f"{models.DANDI_NSKEY}:Asset"
    fields = {k: fields[k] for k in sorted(fields)}
    field_preamble.update(**fields)
    return {"@context": field_preamble}


def publish_model_schemata(releasedir: Union[str, Path]) -> Path:
    version = models.get_schema_version()
    vdir = Path(releasedir, version)
    vdir.mkdir(exist_ok=True, parents=True)
    for class_, filename in SCHEMA_MAP.items():
        (vdir / filename).write_text(
            _ensure_newline(
                json.dumps(
                    getattr(models, class_).model_json_schema(
                        schema_generator=TransitionalGenerateJsonSchema
                    ),
                    indent=2,
                )
            )
        )
    (vdir / "context.json").write_text(
        _ensure_newline(json.dumps(generate_context(), indent=2))
    )
    return vdir


def _validate_dandiset_json(data: dict, schema_dir: Union[str, Path]) -> None:
    with Path(schema_dir, "dandiset.json").open() as fp:
        schema = json.load(fp)
    validate_json(data, dandi_jsonschema_validator(schema))


def _validate_asset_json(data: dict, schema_dir: Union[str, Path]) -> None:
    with Path(schema_dir, "asset.json").open() as fp:
        schema = json.load(fp)
    validate_json(data, dandi_jsonschema_validator(schema))


@cache
def _get_jsonschema_validator(
    schema_version: str, schema_key: str
) -> JsonschemaValidator:
    """
    Get jsonschema validator for validating instances against a specific DANDI schema

    :param schema_version: The version of the specific DANDI schema
    :param schema_key: The schema key that identifies the specific DANDI schema
    :return: The jsonschema validator appropriate for validating instances against the
        specific DANDI schema
    :raises ValueError: If the provided schema version is among the allowed versions,
        `ALLOWED_VALIDATION_SCHEMAS`
    :raises ValueError: If the provided schema key is not among the keys in `SCHEMA_MAP`
    :raises requests.HTTPError: If the schema cannot be fetched from the `dandi/schema`
        repository
    :raises RuntimeError: If the fetched schema is not a valid JSON object
    """
    if schema_version not in ALLOWED_VALIDATION_SCHEMAS:
        raise ValueError(
            f"DANDI schema version {schema_version} is not allowed. "
            f"Allowed are: {', '.join(ALLOWED_VALIDATION_SCHEMAS)}."
        )
    if schema_key not in SCHEMA_MAP:
        raise ValueError(
            f"Schema key must be one of {', '.join(map(repr, SCHEMA_MAP.keys()))}"
        )

    # Fetch the schema from the `dandi/schema` repository
    schema_url = (
        f"https://raw.githubusercontent.com/dandi/schema/"
        f"master/releases/{schema_version}/{SCHEMA_MAP[schema_key]}"
    )
    r = requests.get(schema_url)
    r.raise_for_status()
    schema = r.json()

    # Validate that the retrieved schema is a valid JSON object, i.e., a dictionary
    # This step is needed because the `jsonschema` package requires the schema to be a
    # `Mapping[str, Any]` object
    try:
        json_object_adapter.validate_python(schema)
    except pydantic.ValidationError as e:
        msg = (
            f"The JSON schema at {schema_url} is not a valid JSON object. "
            f"Received: {schema}"
        )
        raise RuntimeError(msg) from e

    # Create a jsonschema validator for the schema
    return dandi_jsonschema_validator(schema)


@cache
def _get_jsonschema_validator_local(schema_key: str) -> JsonschemaValidator:
    """
    Get jsonschema validator for validating instances against a specific DANDI schema
    generated from the corresponding locally defined Pydantic model

    :param schema_key: The schema key that identifies the specific DANDI schema
    :raises ValueError: If the provided schema key is not among the keys in `SCHEMA_MAP`
    """
    if schema_key not in SCHEMA_MAP:
        raise ValueError(
            f"Schema key must be one of {', '.join(map(repr, SCHEMA_MAP.keys()))}"
        )

    # The pydantic model with the specified schema key
    m: type[pydantic.BaseModel] = getattr(models, schema_key)

    return dandi_jsonschema_validator(
        m.model_json_schema(schema_generator=TransitionalGenerateJsonSchema)
    )


def validate(
    obj: dict,
    schema_version: Optional[str] = None,
    schema_key: Optional[str] = None,
    json_validation: bool = False,
) -> None:
    """Validate object using pydantic

    Parameters
    ----------
    schema_version: str, optional
      Version of schema to validate against.  If not specified, the schema
      version specified in `schemaVersion` attribute of object will be used,
      and if not present - our current DANDI_SCHEMA_VERSION
    schema_key: str, optional
      Name of the schema key to be used, if not specified, `schemaKey` of the
      object will be consulted
    json_validation: bool, optional
      If set to True, `obj` is first validated against the corresponding jsonschema.

     Returns
     -------
     None

     Raises
     ------
     ValueError
       if no schema key is provided through `schema_key` or the `schemaKey`
       attribute of the object, or if the schema version to validate against
       is not an allowed one
     JsonschemaValidationError
       if `json_validation` is `True` and the object fails JSON schema validation
     PydanticValidationError
       if the object fails Pydantic validation
    """
    schema_key = schema_key or obj.get("schemaKey")
    if schema_key is None:
        raise ValueError("Provided object has no known schemaKey")
    schema_version = schema_version or obj.get("schemaVersion")
    if schema_version not in ALLOWED_VALIDATION_SCHEMAS and schema_key in SCHEMA_MAP:
        raise ValueError(
            f"Metadata version {schema_version} is not allowed. "
            f"Allowed are: {', '.join(ALLOWED_VALIDATION_SCHEMAS)}."
        )
    if json_validation:
        if schema_version == DANDI_SCHEMA_VERSION:
            jvalidator = _get_jsonschema_validator_local(schema_key)
        else:
            if schema_key not in SCHEMA_MAP:
                raise ValueError(
                    "Only dandisets and assets can be validated "
                    "using json schema for older versions"
                )
            jvalidator = _get_jsonschema_validator(schema_version, schema_key)
        validate_json(obj, jvalidator)
    klass = getattr(models, schema_key)
    try:
        klass(**obj)
    except pydantic.ValidationError as exc:
        raise PydanticValidationError(exc.errors())  # type: ignore[arg-type]


def migrate(
    obj: dict,
    to_version: str = DANDI_SCHEMA_VERSION,
    skip_validation: bool = False,
) -> dict:
    """
    Migrate a metadata instance to another (newer or older) DANDI schema version

    Upgrades are supported for Dandiset metadata.  Downgrades (to one of
    `ALLOWED_TARGET_SCHEMAS`) remove fields introduced after the target
    version, and also apply to Asset metadata (as used by dandi-cli to send
    metadata to servers with an older schema): fields with user-provided
    content are removed only if empty, while automatically derived ones (such
    as per-asset ``dataStandard``) are removed regardless.

    :param obj: The metadata instance to migrate
    :param to_version: The target DANDI schema version to migrate to
    :param skip_validation: If True, the given instance will not be validated before
        migration. Otherwise, the instance will be validated (as a Dandiset)
        before migration.
    :return: The metadata instance migrated to the target DANDI schema version
    :raises ValueError: If the provided instance doesn't have a `schemaVersion` field
        that specifies a valid DANDI schema version
    :raises ValueError: If `to_version` is not a valid DANDI schema version or an
        allowed target schema
    :raises ValueError: If downgrading would lose a non-empty value of a field
        with user-provided content
    """

    # --------------------------------------------------------------
    # Validate DANDI schema version provided in the metadata instance
    # --------------------------------------------------------------
    # DANDI schema version of the provided instance
    obj_version = obj.get("schemaVersion")
    if obj_version is None:
        msg = (
            "The provided metadata instance does not have a "
            "`schemaVersion` field for specifying the DANDI schema version."
        )
        raise ValueError(msg)
    if not isinstance(obj_version, str):
        msg = (
            "The provided Dandiset metadata instance has a non-string "
            "`schemaVersion` field for specifying the DANDI schema version."
        )
        raise ValueError(msg)
    # Check if `obj_ver` is a valid DANDI schema version
    try:
        # DANDI schema version of the provided instance in tuple form
        obj_version_tuple = version2tuple(obj_version)
    except ValueError as e:
        msg = (
            "The provided Dandiset metadata instance has an invalid "
            "`schemaVersion` field for specifying the DANDI schema version."
        )
        raise ValueError(msg) from e
    if obj_version not in ALLOWED_INPUT_SCHEMAS:
        msg = (
            f"The DANDI schema version of the provided Dandiset metadata instance, "
            f"{obj_version!r}, is not one of the supported versions for input "
            f"Dandiset metadata instances. The supported versions are "
            f"{ALLOWED_INPUT_SCHEMAS}."
        )
        raise ValueError(msg)
    # ----------------------------------------------------------------

    # --------------------------------------------------------------
    # Validate `to_version`
    # --------------------------------------------------------------
    # Check if `to_version` is a valid DANDI schema version
    try:
        # The target DANDI schema version in tuple form
        to_version_tuple = version2tuple(to_version)
    except ValueError as e:
        msg = (
            "The provided target version, {to_version!r}, is not a valid DANDI schema "
            "version."
        )
        raise ValueError(msg) from e

    # Permit only allowed target schemas
    if to_version not in ALLOWED_TARGET_SCHEMAS:
        msg = (
            f"Target version, {to_version!r}, is not among supported target schemas: "
            f"{ALLOWED_TARGET_SCHEMAS}"
        )
        raise ValueError(msg)
    # ----------------------------------------------------------------

    # Optionally validate the instance against the DANDI schema it specifies
    # before migration
    if not skip_validation:
        validate_json(obj, _get_jsonschema_validator(obj_version, "Dandiset"))

    obj_migrated = deepcopy(obj)

    if obj_version_tuple == to_version_tuple:
        return obj_migrated

    if obj_version_tuple < version2tuple("0.6.0") <= to_version_tuple:
        for val in obj_migrated.get("about", []):
            if "schemaKey" not in val:
                if "identifier" in val and "UBERON" in val["identifier"]:
                    val["schemaKey"] = "Anatomy"
                else:
                    raise ValueError("Cannot auto migrate. SchemaKey missing")
        for val in obj_migrated.get("access", []):
            if "schemaKey" not in val:
                val["schemaKey"] = "AccessRequirements"
        for resource in obj_migrated.get("relatedResource", []):
            resource["schemaKey"] = "Resource"
        if (
            "assetsSummary" in obj_migrated
            and "schemaKey" not in obj_migrated["assetsSummary"]
        ):
            obj_migrated["assetsSummary"]["schemaKey"] = "AssetsSummary"
        if "schemaKey" not in obj_migrated:
            obj_migrated["schemaKey"] = "Dandiset"

    # Downgrades

    # Simple downgrades that just require removing fields, which is totally fine
    # if they are empty, as they are None or empty containers (list, tuple, etc)
    # or empty strings.
    # List only those for which such notion of "empty" applies.
    SIMPLE_DOWNGRADES = [
        # version added, fields to remove
        ("0.7.0", ["releaseNotes"]),
        ("0.8.0", ["sameAs"]),
    ]
    for ver_added, fields in SIMPLE_DOWNGRADES:
        # additional guards are via ALLOWED_TARGET_SCHEMAS
        if to_version_tuple < version2tuple(ver_added) <= obj_version_tuple:
            for field in fields:
                if field in obj_migrated:
                    value = obj_migrated.get(field)
                    # Explicit check for "empty" value per above description.
                    if value is None or (
                        not value and isinstance(value, (list, tuple, dict, set, str))
                    ):
                        del obj_migrated[field]
                    else:
                        raise ValueError(
                            f"Cannot downgrade to {to_version} from "
                            f"{obj_version} with {field}={value!r} present"
                        )

    # Downgrades that drop fields even if populated, since their values are
    # derived automatically (e.g. extracted from data files by clients such as
    # dandi-cli), so no user-provided information is lost.
    LOSSY_DOWNGRADES = [
        # version added, fields to remove
        ("0.8.1", ["dataStandard"]),  # per-asset dataStandard
    ]
    for ver_added, fields in LOSSY_DOWNGRADES:
        if to_version_tuple < version2tuple(ver_added) <= obj_version_tuple:
            for field in fields:
                obj_migrated.pop(field, None)

    if to_version_tuple < version2tuple("0.8.1") <= obj_version_tuple:
        # StandardsType.version and .extensions were added in 0.8.1.
        # assetsSummary is computed by the server, so it is safe to strip them.
        assets_summary = obj_migrated.get("assetsSummary") or {}
        if standards := assets_summary.get("dataStandard"):
            stripped: List[dict] = []
            for standard in standards:
                standard = {
                    k: v
                    for k, v in standard.items()
                    if k not in ("version", "extensions")
                }
                if standard not in stripped:
                    stripped.append(standard)
            assets_summary["dataStandard"] = stripped

    # Always update schemaVersion when migrating
    obj_migrated["schemaVersion"] = to_version
    return obj_migrated


_stats_var_type = TypeVar("_stats_var_type", int, list)
_stats_type = Dict[str, _stats_var_type]


def _get_samples(value: dict, stats: _stats_type, hierarchy: Any) -> _stats_type:
    if "sampleType" in value:
        sampletype = value["sampleType"]["name"]
        obj = sanitize_value(value["identifier"])
        if obj not in stats[sampletype]:
            stats[sampletype].append(obj)
    if "wasDerivedFrom" in value:
        for entity in value["wasDerivedFrom"]:
            if entity.get("schemaKey") == "BioSample":
                stats = _get_samples(entity, stats, hierarchy)
                break
    return stats


def _add_asset_to_stats(assetmeta: Dict[str, Any], stats: _stats_type) -> None:
    """Add information about asset to the `stats` dict (to populate AssetsSummary)"""
    if "schemaVersion" not in assetmeta:
        raise ValueError("Provided metadata has no schema version")
    schema_version = cast(str, assetmeta.get("schemaVersion"))
    if schema_version not in ALLOWED_INPUT_SCHEMAS:
        raise ValueError(
            f"Metadata version {schema_version} is not allowed. "
            f"Allowed are: {', '.join(ALLOWED_INPUT_SCHEMAS)}."
        )

    stats["numberOfBytes"] = stats.get("numberOfBytes", 0)
    stats["numberOfFiles"] = stats.get("numberOfFiles", 0)
    stats["numberOfBytes"] += assetmeta["contentSize"]
    stats["numberOfFiles"] += 1

    for key in ["approach", "measurementTechnique", "variableMeasured"]:
        stats_values = stats.get(key) or []
        for val in assetmeta.get(key) or []:
            if key == "variableMeasured":
                val = val["value"]
            if val not in stats_values:
                stats_values.append(val)
        stats[key] = stats_values

    stats["subjects"] = stats.get("subjects", [])
    stats["species"] = stats.get("species", [])
    for value in assetmeta.get("wasAttributedTo", []):
        if value.get("schemaKey") == "Participant":
            if "species" in value:
                if value["species"] not in stats["species"]:
                    stats["species"].append(value["species"])
            if value.get("identifier", None):
                subject = sanitize_value(value["identifier"])
                if subject not in stats["subjects"]:
                    stats["subjects"].append(subject)

    hierarchy = ["cell", "slice", "tissuesample"]
    for val in hierarchy:
        stats[val] = stats.get(val, [])
    for value in assetmeta.get("wasDerivedFrom") or []:
        if value.get("schemaKey") == "BioSample":
            stats = _get_samples(value, stats, hierarchy)
            break

    # which components already found, so we do not count more than
    # once in some incorrectly named datasets
    found: Dict[str, str] = {}
    asset_path = Path(assetmeta["path"])
    # (entity key, BIDS prefix, unique-values bucket in stats; None if not aggregated).
    # Values from file names go to separate "filename_*" buckets, since they can be
    # differently sanitized versions of the identifiers in the metadata; see
    # `_count_distinct`.
    entities = [
        ("subject", "sub-", "filename_subjects"),
        ("sample", "sample-", "filename_tissuesample"),
        ("session", "ses-", None),
    ]
    for part in asset_path.name.split(".")[0].split("_"):
        for key, prefix, bucket in entities:
            if not found.get(key) and part.startswith(prefix):
                found[key] = value = part.split(prefix, 1)[1]
                if bucket is not None:
                    stats[bucket] = stats.get(bucket, [])
                    if value not in stats[bucket]:
                        stats[bucket].append(value)
    # If ses- is absent from the filename, fall back to scanning the path
    # parts (BIDS keeps `ses-X` as its own directory).  Deliberately no such
    # fallback for sub-, so that subject counting behavior stays unchanged.
    if not found.get("session"):
        for part in asset_path.parts[:-1]:
            if part.startswith("ses-"):
                found["session"] = part.split("ses-", 1)[1]
                break
    stats["sessions"] = stats.get("sessions", [])
    if found.get("subject") and found.get("session"):
        pair = (found["subject"], found["session"])
        if pair not in stats["sessions"]:
            stats["sessions"].append(pair)

    stats["dataStandard"] = stats.get("dataStandard", [])

    def add_if_missing(standard: dict) -> None:
        if standard not in stats["dataStandard"]:
            stats["dataStandard"].append(standard)

    # Collect per-asset dataStandard declarations (populated by dandi-cli)
    for standard in assetmeta.get("dataStandard") or []:
        add_if_missing(standard)

    # Heuristic fallbacks for assets uploaded by older clients which did not
    # populate per-asset dataStandard.  If an asset does declare a standard,
    # possibly with a version, the bare entry added here is pruned by
    # _merge_data_standards().
    # TODO: remove once all assets on the server have dataStandard populated.
    if "nwb" in assetmeta["encodingFormat"]:
        add_if_missing(models.nwb_standard)
    if Path(assetmeta["path"]).name == "dataset_description.json":
        add_if_missing(models.bids_standard)
    if Path(assetmeta["path"]).suffixes == [".ome", ".zarr"]:
        add_if_missing(models.ome_ngff_standard)


def _merge_data_standards(standards: List[dict]) -> List[dict]:
    """Merge per-asset dataStandard entries into a list for AssetsSummary

    Produces a single entry per standard (as identified by its ``identifier``,
    or ``name`` if there is none) and version, with ``extensions`` united
    across all assets.  An entry without a version and extensions is dropped
    if the same standard is also listed with a version, so that assets from
    older clients (see the heuristics in ``_add_asset_to_stats``) do not
    produce duplicates.
    """
    merged: Dict[tuple, dict] = {}
    for standard in standards:
        key = (
            standard.get("identifier") or standard.get("name"),
            standard.get("version"),
        )
        entry = merged.setdefault(
            key, {k: v for k, v in standard.items() if k != "extensions"}
        )
        for ext in standard.get("extensions") or []:
            exts = entry.setdefault("extensions", [])
            if ext not in exts:
                exts.append(ext)
    versioned = {std_id for std_id, version in merged if version is not None}
    result = []
    for (std_id, version), entry in merged.items():
        if "extensions" in entry:
            entry["extensions"].sort(
                key=lambda e: (e.get("name") or "", e.get("version") or "")
            )
        elif version is None and std_id in versioned:
            continue
        result.append(entry)
    return result


def _count_distinct(stats: _stats_type, bucket: str) -> int:
    """Pop `bucket` and ``filename_<bucket>`` from `stats` and count distinct values

    ``stats[bucket]`` holds the distinct identifiers from the metadata (as
    sanitized by `sanitize_value`) and ``stats["filename_" + bucket]`` the distinct
    labels found in file names.  A label from a file name is counted only if it is
    not merely a differently sanitized form of an identifier from the metadata,
    i.e., if its `sanitize_label` form differs from theirs.  Otherwise values are
    compared as they are, so e.g. ``5XFAD+_M1`` and ``5XFAD-_M1`` stay distinct
    although their `sanitize_label` forms coincide.
    """
    from_metadata = cast(list, stats.pop(bucket, []))
    from_filenames = cast(list, stats.pop(f"filename_{bucket}", []))
    known = {sanitize_label(v) for v in from_metadata}
    return len(from_metadata) + sum(
        sanitize_label(v) not in known for v in from_filenames
    )


# TODO?: move/bind such helpers as .from_metadata or alike within
#        model classes themselves to centralize access to those constructors.
def aggregate_assets_summary(metadata: Iterable[Dict[str, Any]]) -> dict:
    """Given an iterable of metadata records produce AssetSummary"""
    stats: _stats_type = {}
    for meta in metadata:
        _add_asset_to_stats(meta, stats)
    stats["numberOfBytes"] = stats.get("numberOfBytes", 0)
    stats["numberOfFiles"] = stats.get("numberOfFiles", 0)
    stats["numberOfSubjects"] = _count_distinct(stats, "subjects") or None
    if stats["numberOfSubjects"]:
        # Must not happen. If does -- a bug in software
        assert stats["numberOfFiles"]
        assert stats["numberOfSubjects"] <= stats["numberOfFiles"]
    stats["numberOfSamples"] = (
        _count_distinct(stats, "tissuesample") + len(stats.pop("slice", []))
    ) or None
    stats["numberOfCells"] = len(stats.pop("cell", [])) or None
    stats["numberOfSessions"] = len(stats.pop("sessions", [])) or None
    if "dataStandard" in stats:
        stats["dataStandard"] = _merge_data_standards(stats["dataStandard"])
    return models.AssetsSummary(**stats).model_dump(mode="json", exclude_none=True)
