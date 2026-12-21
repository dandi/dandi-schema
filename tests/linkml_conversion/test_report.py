"""Exercise the report commands without fetching archive metadata."""

import json
from pathlib import Path
import subprocess
import sys

SCRIPTS = (
    Path(__file__).parents[2] / ".claude/skills/dandi-linkml-validation-report/scripts"
)


def test_publication_buckets_and_retry(tmp_path):
    schema = tmp_path / "schema.yaml"
    schema.write_text(
        "id: https://example.org/test\nname: test\nimports: [linkml:types]\n"
        "classes:\n  Dandiset:\n    attributes:\n      schemaVersion:\n"
        "        range: string\n"
    )
    data = tmp_path / "data"
    for version in ("draft", "1.0.0"):
        folder = data / "999999" / version
        folder.mkdir(parents=True)
        info = dict(
            dandiset_id="999999",
            version=version,
            is_published=version != "draft",
            schema_version="0.8.1",
        )
        (folder / "info.json").write_text(json.dumps(info))
        (folder / "metadata.json").write_text('{"schemaVersion":"0.8.1"}')

    validate = [
        sys.executable,
        SCRIPTS / "validate_metadata.py",
        data,
        "--schema",
        schema,
    ]
    report = [
        sys.executable,
        SCRIPTS / "generate_report.py",
        tmp_path,
        "--commit-hash",
        "test",
        "--commit-date",
        "2026-12-21",
    ]
    subprocess.run(validate, check=True)
    published = folder / "validation.json"
    record = json.loads(published.read_text())
    assert record["target_class"] == "Dandiset"
    assert record["migration_status"] == "success"
    assert record["is_published"]
    subprocess.run(report, check=True)
    text = (tmp_path / "README.md").read_text()
    assert "## Draft versions" in text
    assert "## Published versions" in text

    # A failed refresh must replace the previous result and be retried.
    metadata = folder / "metadata.json"
    original = metadata.read_text()
    metadata.write_text("{")
    assert subprocess.run([*validate, "--refresh"]).returncode == 1
    assert "processing_error" in json.loads(published.read_text())
    subprocess.run(report, check=True)
    text = (tmp_path / "README.md").read_text()
    assert "Processing failures (1)" in text
    assert "999999/1.0.0" in text
    metadata.write_text(original)
    subprocess.run(validate, check=True)
    assert json.loads(published.read_text()) == record
