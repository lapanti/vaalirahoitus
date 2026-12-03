"""Download step against a fake HTTP layer: no network, no real delays."""

import json

import pytest

from vaalirahoitus import download
from vaalirahoitus.elections import ELECTIONS, FINANCE_INDEX

E = ELECTIONS["ek-2023"]
BASE = "/fi/index/vaalirahoitus/haetietoavaalirahoitusilmoituksista/tutkitietoaineistoja"


def index_html(stamp="20260101_000000", roles=E.finance_files):
    slug = E.finance_slug
    return "".join(f'<a href="{BASE}/{slug}/{r}_{slug}.csv?dl={stamp}">{r}</a>' for r in roles).encode()


class FakeHttp:
    """Serves the index page, one body per finance file and the candidate zip; records every request."""

    def __init__(self, html: bytes):
        self.html = html
        self.requests: list[str] = []

    def __call__(self, url: str):
        self.requests.append(url)
        if url == FINANCE_INDEX:
            return self.html, {}
        if url == E.candidate_url:
            return b"zip-bytes", {"Last-Modified": "Wed, 01 Jan 2026 00:00:00 GMT"}
        return f"body of {url}".encode(), {}


@pytest.fixture
def http(monkeypatch):
    fake = FakeHttp(index_html())
    monkeypatch.setattr(download, "_get", fake)
    sleeps: list[float] = []
    monkeypatch.setattr(download.time, "sleep", sleeps.append)
    fake.sleeps = sleeps
    return fake


def test_first_download_fetches_everything_politely(tmp_path, http):
    raw = tmp_path / E.code
    manifest = download.download(E, raw, log=lambda m: None)

    assert http.requests[0] == FINANCE_INDEX
    assert len(http.requests) == 1 + len(E.finance_files) + 1
    # one delay before every file request, 5 s on the finance site
    assert http.sleeps == [download.FINANCE_DELAY_S] * len(E.finance_files) + [download.CANDIDATE_DELAY_S]
    assert download.FINANCE_DELAY_S >= 5

    assert set(manifest) == {*E.finance_files, "candidates"}
    vi = manifest["E_VI"]
    assert vi["version_stamp"] == "20260101_000000"
    assert vi["url"].endswith("E_VI_eduskuntavaalit2023.csv?dl=20260101_000000")
    assert vi["bytes"] == len((raw / vi["file"]).read_bytes())
    assert len(vi["sha256"]) == 64
    assert manifest["candidates"]["version_stamp"] == "Wed, 01 Jan 2026 00:00:00 GMT"
    assert (raw / E.candidate_zip).read_bytes() == b"zip-bytes"
    assert not list(raw.glob("*.part"))
    # the manifest on disk is the one returned
    assert json.loads((raw / download.MANIFEST).read_text(encoding="utf-8")) == manifest
    assert download.load_manifest(raw) == manifest


def test_second_run_downloads_nothing(tmp_path, http):
    raw = tmp_path / E.code
    download.download(E, raw, log=lambda m: None)
    http.requests.clear()
    download.download(E, raw, log=lambda m: None)
    assert http.requests == []


def test_new_version_stamp_refetches_only_changed_files(tmp_path, http):
    raw = tmp_path / E.code
    first = download.download(E, raw, log=lambda m: None)
    (raw / first["E_VI"]["file"]).unlink()  # a missing file triggers a look at the index
    http.html = index_html(stamp="20260202_000000")
    http.requests.clear()
    manifest = download.download(E, raw, log=lambda m: None)
    # every finance file has a new stamp, so all are fetched again; the candidate zip is not
    assert len(http.requests) == 1 + len(E.finance_files)
    assert E.candidate_url not in http.requests
    assert {manifest[r]["version_stamp"] for r in E.finance_files} == {"20260202_000000"}


def test_unchanged_stamp_skips_present_files(tmp_path, http):
    raw = tmp_path / E.code
    first = download.download(E, raw, log=lambda m: None)
    (raw / first["E_JI"]["file"]).unlink()
    http.requests.clear()
    download.download(E, raw, log=lambda m: None)
    assert http.requests == [FINANCE_INDEX, first["E_JI"]["url"]]


def test_refresh_fetches_everything_again(tmp_path, http):
    raw = tmp_path / E.code
    download.download(E, raw, log=lambda m: None)
    http.requests.clear()
    download.download(E, raw, refresh=True, log=lambda m: None)
    assert len(http.requests) == 1 + len(E.finance_files) + 1


def test_missing_file_in_index_is_an_error(tmp_path, http):
    http.html = index_html(roles=("E_EI", "E_VI"))
    with pytest.raises(SystemExit, match="E_JI"):
        download.download(E, tmp_path / E.code, log=lambda m: None)


def test_interrupted_download_keeps_previous_file(tmp_path, http, monkeypatch):
    raw = tmp_path / E.code
    first = download.download(E, raw, log=lambda m: None)
    path = raw / first["E_VI"]["file"]
    before = path.read_bytes()

    def half_write(self, data):
        with open(self, "wb") as fh:
            fh.write(data[:3])
        raise OSError("disk full")

    monkeypatch.setattr(download.Path, "write_bytes", half_write)
    with pytest.raises(OSError, match="disk full"):
        download.download(E, raw, refresh=True, log=lambda m: None)
    assert path.read_bytes() == before
    assert download.load_manifest(raw) == first


def test_load_manifest_without_file(tmp_path):
    assert download.load_manifest(tmp_path) == {}


def test_get_sends_user_agent(monkeypatch):
    seen = {}

    class Resp:
        def __init__(self):
            self.headers = {"Content-Type": "text/csv"}

        def read(self):
            return b"ok"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, timeout):
        seen["ua"], seen["timeout"] = req.get_header("User-agent"), timeout
        return Resp()

    monkeypatch.setattr(download.urllib.request, "urlopen", fake_urlopen)
    body, headers = download._get("https://example.invalid/x.csv")
    assert (body, headers) == (b"ok", {"Content-Type": "text/csv"})
    assert seen["ua"].startswith("vaalirahoitus/") and seen["timeout"] > 0
