# Sharing public reference data across DANDI commands

`dandischema.resources.RemoteResource` lets programs reuse a validated download across processes.
Each caller decides whether a bundled answer is sufficient, what constitutes valid data and when to check the server for an update.

## Reading a public table

This example starts with the version table distributed with an application.
When the requested version is missing, the helper tries the saved download and then asks the server.

```python
import json
from pathlib import Path
from dandischema.resources import RemoteResource


def parse(data: bytes) -> dict:
    table = json.loads(data)
    if not isinstance(table, dict) or not table:
        raise ValueError("Expected a nonempty table")
    return table


def lookup(url: str, bundled: Path, version: str):
    table = RemoteResource(url, key="versions-v1", bundled=bundled, validate=parse)
    snapshot = table.load(accept=lambda copy: version in parse(copy.data))
    return parse(snapshot.data).get(version)
```

The caller must handle an unknown version even after an update.
The `accept` callback decides when another lookup is worthwhile.
Raise `ValueError` inside `validate` to reject a copy.
The helper ignores the return value, so returning `False` accepts the copy.
Production code should check every field it consumes.

The helper tries the bundle first.
If it already answers the question, a newer file on disk cannot override that answer.
To distribute corrections, update the bundle or choose an explicit refresh policy.
For derived data, include any upstream release identifier you need in the transformed bytes.

## Choosing a refresh policy

- For immutable releases, give each release its own URL and call `load()`.
  Without a bundle, subsequent calls read the saved file.
- For changing data, use `load(refresh=True)` to revalidate with the stored ETag or Last-Modified value when available.
  Set `persist_checks=False` for a large file that you check on every use.
  A 304 response then updates the returned check time without rewriting the saved file.
- For inputs that define package behavior at import time, keep using the pinned package data directly.
  Fetch new inputs during the release process.
- For a large response, supply a `transform(response)` that reads chunks and returns the bytes to retain.
  Bound the input inside the transform.
  The helper limits the resulting bytes to `max_bytes` (16 MiB by default).
  Change the cache key when changing the representation.

Historical DANDI validators treat files under `dandi/schema` at `master/releases/<version>` as immutable once downloaded.
They check the model, schema version and JSON Schema validity before caching.
The local checksum detects corruption, but it cannot establish that an upstream release has never changed.
If a release is corrected in place, use an empty cache directory and restart the process to retrieve it again.

The returned snapshot records the URL, HTTP validators, origin, fetch time and check time.
A failed refresh returns the last valid download or bundled copy with `stale=True`.
If no usable copy exists, the caller gets an exception.
An unchanged response only confirms the state of the requested URL.
A derived file can lag behind its upstream database.

## Storage and network access

Set `DANDI_RESOURCE_CACHE` to choose a directory in place of the per-user default.
An explicit `cache_path` takes precedence.
A cache file contains provenance, a checksum and the selected bytes.
Use `snapshot.data` when a consumer needs the original file format.
Successful writes atomically replace the previous copy.
A process waiting for another download can fall back to an older copy or fail after a 15-second lock timeout.

Use `load(offline=True)` or set `DANDI_RESOURCE_OFFLINE=1` to prevent downloads through this helper.
Other HTTP clients are unaffected.
Use `ignore_cache=True` to bypass disk reads and writes, or `clear=True` to remove a saved copy before loading.

Only use public URLs that are safe to store and log.
Never pass a signed URL or embedded credentials.
Set `private=True` on the resource when the request must ignore environment proxies and .netrc credentials and refuse redirects.
