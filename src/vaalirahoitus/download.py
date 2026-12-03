"""Fetch the bulk source files. Polite: fixed delay between requests, skips files already present."""

from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .elections import (
    CANDIDATE_DELAY_S,
    FINANCE_BASE,
    FINANCE_DELAY_S,
    FINANCE_INDEX,
    Election,
)

USER_AGENT = f"vaalirahoitus/{__version__} (+https://github.com/lapanti/vaalirahoitus)"
MANIFEST = "manifest.json"


def _get(url: str) -> tuple[bytes, dict[str, str]]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=300) as resp:
        return resp.read(), dict(resp.headers)


def finance_links(index_html: str, election: Election) -> dict[str, tuple[str, str]]:
    """Map report role (E_VI, ...) to (absolute url, version stamp) from the dataset index page."""
    pat = re.compile(
        r'href="(/[^"]*/' + re.escape(election.finance_slug) + r"/"
        r"((?:RAHOITUSRIVIT_)?E_(?:EI|VI|JI))_" + re.escape(election.finance_slug)
        + r'\.csv)(?:\?dl=([0-9_]+))?"'
    )
    found = {}
    for m in pat.finditer(index_html):
        path, role, stamp = m.group(1), m.group(2), m.group(3) or ""
        found[role] = (FINANCE_BASE + path + (f"?dl={stamp}" if stamp else ""), stamp)
    return found


def load_manifest(raw_dir: Path) -> dict:
    p = raw_dir / MANIFEST
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def _save_manifest(raw_dir: Path, manifest: dict) -> None:
    (raw_dir / MANIFEST).write_text(
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _write_atomic(path: Path, body: bytes) -> None:
    """Write via a temporary file so an interrupted download never leaves a truncated file in place."""
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(body)
    tmp.replace(path)


def _record(path: Path, url: str, stamp: str) -> dict:
    data = path.read_bytes()
    return {
        "file": path.name,
        "url": url,
        "version_stamp": stamp,
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "fetched_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
    }


def download(election: Election, raw_dir: Path, refresh: bool = False, log=print) -> dict:
    """Download every source file of an election into raw_dir. Returns the manifest."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(raw_dir)

    need_finance = refresh or any(
        role not in manifest or not (raw_dir / manifest[role]["file"]).exists()
        for role in election.finance_files
    )
    if need_finance:
        log(f"fetching dataset index {FINANCE_INDEX}")
        html, _ = _get(FINANCE_INDEX)
        links = finance_links(html.decode("utf-8", "replace"), election)
        missing = [r for r in election.finance_files if r not in links]
        if missing:
            raise SystemExit(f"{election.code}: dataset index lists no file for {missing}")
        for role in election.finance_files:
            url, stamp = links[role]
            prev = manifest.get(role)
            path = raw_dir / f"{role}_{election.finance_slug}.csv"
            if prev and path.exists() and prev.get("version_stamp") == stamp and not refresh:
                continue
            time.sleep(FINANCE_DELAY_S)
            log(f"  {role}: {url}")
            body, _ = _get(url)
            _write_atomic(path, body)
            manifest[role] = _record(path, url, stamp)
            _save_manifest(raw_dir, manifest)

    cpath = raw_dir / election.candidate_zip
    if refresh or "candidates" not in manifest or not cpath.exists():
        time.sleep(CANDIDATE_DELAY_S)
        log(f"  candidates: {election.candidate_url}")
        body, headers = _get(election.candidate_url)
        _write_atomic(cpath, body)
        manifest["candidates"] = _record(cpath, election.candidate_url, headers.get("Last-Modified", ""))
        _save_manifest(raw_dir, manifest)
    return manifest
