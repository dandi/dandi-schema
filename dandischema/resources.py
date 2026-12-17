"""Persistent copies of public resources shared by DANDI applications."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
import json
import logging
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from time import time
from typing import Literal

from fasteners import InterProcessLock
from platformdirs import user_cache_path
import requests

log = logging.getLogger(__name__)

# POSIX advisory locks coordinate processes, not threads within a process.
_thread_locks = tuple(Lock() for _ in range(64))
_HEADER_LIMIT = 64 * 1024
_ERRORS = (OSError, ValueError, RecursionError, OverflowError)


@dataclass(frozen=True)
class Snapshot:
    """Validated bytes and their origin. Times are Unix seconds, zero for a bundle.

    A successful revalidation updates checked_at while preserving fetched_at.
    A stale result means a requested refresh failed or was disabled.
    """

    data: bytes
    url: str
    source: Literal["bundled", "cache", "download", "validated"]
    fetched_at: float = 0
    checked_at: float = 0
    etag: str | None = None
    last_modified: str | None = None
    stale: bool = False


@contextmanager
def _writer(path: Path) -> Iterator[bool]:
    """Serialize refreshes. A read-only cache still permits an uncached download."""
    with _thread_locks[hash(path) % len(_thread_locks)]:
        lock = InterProcessLock(str(path) + ".lock")
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            acquired = lock.acquire(timeout=15)
        except (OSError, RuntimeError) as exc:
            log.info("Cannot lock resource cache %s (%s)", path, exc)
            yield False
            return
        if not acquired:
            raise TimeoutError(f"Timed out waiting for {path}")
        try:
            yield True
        finally:
            lock.release()


def _generation(path: Path) -> tuple[int, int, int] | None:
    """Detect atomic replacements during a lock wait, independent of freshness."""
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns


def _checksum(header: bytes, data: bytes) -> bytes:
    digest = sha256(header)
    digest.update(data)
    return digest.hexdigest().encode() + b"\n"


@dataclass(frozen=True)
class RemoteResource:
    """A public URL with an optional bundled fallback and a versioned cache key.

    Use a distinct key for each representation and bump it when the transform
    changes. The transform consumes a streamed response and returns only the
    bytes worth retaining. It must bound its own input. Validation runs on
    every source, including disk. Raise ValueError to reject invalid data.

    Select private mode for requests that must bypass .netrc, environment
    proxies and redirects. Only use public URLs without embedded credentials.
    """

    url: str
    key: str
    validate: Callable[[bytes], object]
    bundled: Path | None = None
    transform: Callable[[requests.Response], bytes] | None = None
    # For large projections refreshed on every use, avoid rewriting the
    # payload just to advance checked_at after an HTTP 304.
    persist_checks: bool = True
    private: bool = False
    timeout: tuple[float, float] = (3, 10)
    cache_path: Path | None = None
    max_bytes: int = 16 * 1024 * 1024

    @property
    def path(self) -> Path:
        if self.cache_path is not None:
            return self.cache_path
        root = os.environ.get("DANDI_RESOURCE_CACHE")
        directory = Path(root) if root else user_cache_path("dandischema") / "resources"
        key = sha256(json.dumps([self.url, self.key]).encode()).hexdigest()
        return directory / key

    def _check(self, data: bytes) -> None:
        if len(data) > self.max_bytes:
            raise ValueError("Resource exceeds size limit")
        self.validate(data)

    def _read(self, path: Path, *, bundled: bool = False) -> Snapshot | None:
        try:
            with path.open("rb") as fp:
                if not bundled:
                    digest = fp.readline(66)
                    header = fp.readline(_HEADER_LIMIT + 1)
                    if len(header) > _HEADER_LIMIT:
                        raise ValueError("Resource cache header too long")
                if os.fstat(fp.fileno()).st_size - fp.tell() > self.max_bytes:
                    raise ValueError("Resource exceeds size limit")
                data = fp.read()
            if bundled:
                self._check(data)
                return Snapshot(data, self.url, "bundled")
            if _checksum(header, data) != digest:
                raise ValueError("Damaged resource cache")
            meta = json.loads(header)
            if (
                not isinstance(meta, dict)
                or meta.get("url") != self.url
                or meta.get("key") != self.key
                or not all(
                    isinstance(meta.get(k), (str, type(None)))
                    for k in ("etag", "modified")
                )
                or not all(
                    isinstance(meta.get(k), (float, int)) and math.isfinite(meta[k])
                    for k in ("fetched", "checked")
                )
            ):
                raise ValueError("Invalid resource provenance")
            self._check(data)
            return Snapshot(
                data,
                self.url,
                "cache",
                meta["fetched"],
                meta["checked"],
                meta.get("etag"),
                meta.get("modified"),
            )
        except FileNotFoundError:
            return None
        except _ERRORS as exc:
            log.info("Ignoring unusable resource %s (%s)", path, exc)
            return None

    def _save(self, path: Path, item: Snapshot) -> None:
        header = (
            json.dumps(
                dict(
                    url=self.url,
                    key=self.key,
                    etag=item.etag,
                    modified=item.last_modified,
                    fetched=item.fetched_at,
                    checked=item.checked_at,
                )
            ).encode()
            + b"\n"
        )
        if len(header) > _HEADER_LIMIT:
            raise ValueError("Resource cache header too long")
        fp = NamedTemporaryFile(dir=path.parent, delete=False)
        temp = Path(fp.name)
        try:
            with fp:
                fp.write(_checksum(header, item.data))
                fp.write(header)
                fp.write(item.data)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    @contextmanager
    def _request(self, headers: dict[str, str]) -> Iterator[requests.Response]:
        if self.private:
            with requests.Session() as session:
                session.trust_env = False
                with session.get(
                    self.url,
                    headers=headers,
                    stream=True,
                    timeout=self.timeout,
                    allow_redirects=False,
                ) as response:
                    yield response
        else:
            with requests.get(
                self.url, headers=headers, timeout=self.timeout, stream=True
            ) as response:
                yield response

    def _fetch(self, old: Snapshot | None) -> Snapshot:
        headers = {}
        if old and old.etag:
            headers["If-None-Match"] = old.etag
        if old and old.last_modified:
            headers["If-Modified-Since"] = old.last_modified
        with self._request(headers) as response:
            response.raise_for_status()
            if "Content-Range" in response.headers:
                raise ValueError("Partial resource response")
            if response.status_code == 304 and old and headers:
                return replace(old, checked_at=time(), source="validated")
            if response.status_code != 200:
                raise ValueError(f"Unexpected resource response {response.status_code}")
            if self.transform:
                data = self.transform(response)
            else:
                buf = bytearray()
                for chunk in response.iter_content(65536):
                    if len(buf) + len(chunk) > self.max_bytes:
                        raise ValueError("Resource exceeds size limit")
                    buf.extend(chunk)
                length = response.headers.get("Content-Length")
                if (
                    length is not None
                    and response.headers.get("Content-Encoding", "identity")
                    == "identity"
                    and len(buf) != int(length)
                ):
                    raise ValueError("Unexpected resource length")
                data = bytes(buf)
            self._check(data)
            now = time()
            return Snapshot(
                data,
                self.url,
                "download",
                now,
                now,
                response.headers.get("ETag"),
                response.headers.get("Last-Modified"),
            )

    def load(
        self,
        *,
        refresh: bool = False,
        offline: bool = False,
        ignore_cache: bool = False,
        clear: bool = False,
        accept: Callable[[Snapshot], bool] | None = None,
    ) -> Snapshot:
        """Try a bundled answer, then disk, then the network.

        Supply accept to refresh on a missing lookup or an expired entry.
        It governs when to fetch, not content validity. A failed fetch falls
        back to the saved or bundled snapshot even if the lookup still misses.
        Use refresh for conditional revalidation and offline to forbid HTTP.
        DANDI_RESOURCE_OFFLINE=1 overrides all callers. With no usable copy,
        raise OSError (including requests errors) or ValueError.
        """
        bundle = self._read(self.bundled, bundled=True) if self.bundled else None
        if bundle and not refresh and not clear and (accept is None or accept(bundle)):
            return bundle
        path = self.path
        offline = offline or os.getenv("DANDI_RESOURCE_OFFLINE") == "1"
        generation = None if ignore_cache or clear else _generation(path)
        signal = Path(str(path) + ".lock")
        check = _generation(signal) if not self.persist_checks and generation else None
        saved = self._read(path) if generation else None
        if saved and not refresh and (accept is None or accept(saved)):
            return saved

        try:
            if offline and not clear:
                raise FileNotFoundError("Resource downloads are disabled")
            if ignore_cache and not clear:
                return self._fetch(None)
            with _writer(path) as writable:
                if clear:
                    if writable:
                        path.unlink(missing_ok=True)
                    if bundle and not refresh and (accept is None or accept(bundle)):
                        return bundle
                    if offline:
                        raise FileNotFoundError("Resource downloads are disabled")
                changed = not clear and _generation(path) != generation
                if not changed:
                    if saved and check and _generation(signal) != check:
                        return replace(saved, checked_at=time(), source="validated")
                    item = self._fetch(saved)
                    if writable and not ignore_cache:
                        try:
                            if self.persist_checks or item.source == "download":
                                self._save(path, item)
                            else:
                                # Signal a completed revalidation to other waiters
                                # without changing the stored payload or its provenance.
                                signal.touch()
                        except _ERRORS as exc:
                            log.info("Cannot save resource %s (%s)", path, exc)
                    return item
            # A peer replaced the entry. Validate its copy outside the lock
            # so independent schema compilations can proceed in parallel.
            current = self._read(path)
            if current is None:
                raise ValueError("Concurrent resource update is unavailable")
            return replace(current, source="validated")
        except _ERRORS as exc:
            fallback = saved or bundle
            if not fallback:
                raise
            log.info("Cannot refresh %s (%s), using %s", self.url, exc, fallback.source)
            return replace(fallback, stale=True)
