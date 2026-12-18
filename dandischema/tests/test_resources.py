"""Exercise the shared cache with real files and in-memory HTTP responses."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

import pytest
import requests

from dandischema.resources import RemoteResource, Snapshot

pytestmark = pytest.mark.ai_generated


@pytest.fixture
def resource(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> RemoteResource:
    monkeypatch.setenv("DANDI_RESOURCE_CACHE", str(tmp_path))
    monkeypatch.delenv("DANDI_RESOURCE_OFFLINE", raising=False)
    return RemoteResource("https://example.org/table", "v1", validate=json.loads)


def response(
    body: bytes = b'{"id":1}', status: int = 200, **headers: str
) -> requests.Response:
    r = requests.Response()
    r.raw = BytesIO(body)
    r.status_code = status
    r.headers.update({k.replace("_", "-"): v for k, v in headers.items()})
    return r


def test_refresh(resource: RemoteResource) -> None:
    responses = [
        response(ETag='"a"', Last_Modified="yesterday"),
        response(b"", 304),
        response(b'{"id":2}', ETag='"b"'),
    ]
    with patch("requests.get", side_effect=responses) as get:
        first = resource.load()
        assert first.source == "download"
        assert first.url == resource.url
        assert resource.load().source == "cache"
        assert get.call_count == 1
        same = resource.load(refresh=True)
        assert get.call_args.kwargs["headers"] == {
            "If-None-Match": '"a"',
            "If-Modified-Since": "yesterday",
        }
        assert same.source == "validated"
        assert same.data == first.data
        assert same.checked_at >= same.fetched_at == first.fetched_at
        assert resource.load(offline=True).checked_at == same.checked_at
        new = resource.load(refresh=True)
        assert new.etag == '"b"'
        assert json.loads(resource.load(offline=True).data) == {"id": 2}
        assert get.call_count == 3


def test_bundle_and_miss(resource: RemoteResource, tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    bundle.write_bytes(b'{"one": 1}')
    resource = replace(resource, bundled=bundle)

    def has_two(item: Snapshot) -> bool:
        return "two" in json.loads(item.data)

    with patch("requests.get", return_value=response(b'{"two": 2}')) as get:
        assert resource.load().source == "bundled"
        get.assert_not_called()
        assert resource.load(accept=has_two).source == "download"
        assert resource.load(accept=has_two).source == "cache"
        assert resource.load().source == "bundled"
        get.assert_called_once()
    with patch("requests.get", side_effect=requests.Timeout):
        fallback = resource.load(refresh=True)
        assert fallback.stale and has_two(fallback)
        fallback = resource.load(clear=True, refresh=True)
        assert fallback.stale and fallback.source == "bundled"


@pytest.mark.parametrize(
    "failure",
    [
        response(b"not JSON"),
        response(status=206),
        response(status=503),
        response(Content_Range="bytes 0-7/40"),
        response(Content_Length="11"),
        response(b"[" + b"0," * 120 + b"0]"),
        requests.Timeout(),
    ],
)
def test_failed_update(resource: RemoteResource, failure: object) -> None:
    resource = replace(resource, max_bytes=100)
    with patch("requests.get", side_effect=[response(), failure]):
        first = resource.load()
        disk = resource.path.read_bytes()
        result = resource.load(refresh=True)
        assert result.stale and result.data == first.data
        assert resource.path.read_bytes() == disk


def test_no_usable_copy(
    resource: RemoteResource, monkeypatch: pytest.MonkeyPatch
) -> None:
    with patch("requests.get", return_value=response(status=304)):
        with pytest.raises(ValueError):
            resource.load()
    with patch("requests.get", side_effect=requests.Timeout):
        with pytest.raises(requests.Timeout):
            resource.load()
    monkeypatch.setenv("DANDI_RESOURCE_OFFLINE", "1")
    with patch("requests.get") as get:
        with pytest.raises(FileNotFoundError):
            resource.load(refresh=True, ignore_cache=True)
        get.assert_not_called()


def test_unwritable(resource: RemoteResource, tmp_path: Path) -> None:
    parent = tmp_path / "file"
    parent.touch()
    resource = replace(resource, cache_path=parent / "entry")
    with patch("requests.get", return_value=response()):
        assert resource.load().source == "download"
        assert not resource.path.exists()


def test_invalid_cache(resource: RemoteResource) -> None:
    with patch("requests.get", side_effect=[response(ETag='"a"'), response()]) as get:
        resource.load()
        # Neither a different URL nor a new projection can reuse this entry.
        for other in [
            replace(resource, url="https://example.org/new"),
            replace(resource, key="v2"),
        ]:
            assert other.path != resource.path
            with pytest.raises(FileNotFoundError):
                replace(other, cache_path=resource.path).load(offline=True)
        resource.path.write_bytes(resource.path.read_bytes()[:-1])
        assert resource.load().source == "download"
        assert get.call_args.kwargs["headers"] == {}


def test_transform_and_privacy(resource: RemoteResource) -> None:
    def select(r: requests.Response) -> bytes:
        return b"".join(r.iter_content(1))[-1:]

    resource = replace(resource, private=True, transform=select, max_bytes=1)
    with patch(
        "requests.Session.get",
        autospec=True,
        side_effect=[response(b"discard:3"), response(status=302)],
    ) as get:
        result = resource.load()
        assert not get.call_args.args[0].trust_env
        assert get.call_args.kwargs["allow_redirects"] is False
        assert get.call_args.kwargs["stream"] is True
        assert result.data == b"3"
        assert b"discard" not in resource.path.read_bytes()
        assert resource.load(refresh=True).stale


@pytest.mark.parametrize("persist", [True, False])
def test_concurrent_revalidation(resource: RemoteResource, persist: bool) -> None:
    resource = replace(resource, persist_checks=persist)
    ready = Barrier(4, timeout=10)

    def expire(item: Snapshot) -> bool:
        ready.wait()
        return False

    with patch(
        "requests.get", side_effect=[response(ETag='"a"'), response(status=304)]
    ) as get:
        resource.load()
        initial = resource.path.stat().st_ino
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: resource.load(accept=expire), range(4)))
        assert all(r.source == "validated" and not r.stale for r in results)
        assert get.call_count == 2
        assert (resource.path.stat().st_ino != initial) == persist


def test_failed_publication(resource: RemoteResource) -> None:
    with patch("requests.get", side_effect=[response(), response(b"2")]):
        old = resource.load()
        with patch.object(Path, "replace", side_effect=OSError("full disk")):
            assert resource.load(refresh=True).data == b"2"
        assert resource.load(offline=True).data == old.data
        assert len(list(resource.path.parent.iterdir())) == 2
