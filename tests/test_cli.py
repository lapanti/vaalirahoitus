"""CLI commands end to end on the fixture election."""

import json
import sqlite3

import pytest

from vaalirahoitus import cli, download

from .conftest import E


@pytest.fixture
def base(tmp_path, raw_dir):
    args = ["--db", str(tmp_path / "cli.sqlite"), "--raw-dir", str(raw_dir.parent)]
    assert cli.main([*args, "import", "--election", "ek-2023", "--offline", "--list-unmatched"]) == 0
    return args


def test_import_lists_unmatched(tmp_path, raw_dir, capsys):
    args = ["--db", str(tmp_path / "cli.sqlite"), "--raw-dir", str(raw_dir.parent)]
    assert cli.main([*args, "import", "--election", "ek-2023", "--offline", "--list-unmatched"]) == 0
    out = capsys.readouterr().out
    assert "Korhola" in out and "name_conflict" in out and "no_candidate" in out


def test_commands_close_their_database(base, _close_connections):
    assert _close_connections  # the import opened one
    for c in _close_connections:
        with pytest.raises(sqlite3.ProgrammingError):
            c.execute("SELECT 1")


def test_report_text_and_json(base, capsys):
    capsys.readouterr()
    assert cli.main([*base, "report", "--election", "ek-2023"]) == 0
    assert "ambiguous amounts stored as NULL: 1" in capsys.readouterr().out
    assert cli.main([*base, "report", "--election", "all", "--json"]) == 0
    reps = json.loads(capsys.readouterr().out)
    assert [r["election"] for r in reps] == ["ek-2023"]  # "all" skips elections not imported
    assert reps[0]["final"]["filings"] == 6


def test_report_on_election_not_imported_exits_2(base, tmp_path, capsys):
    assert cli.main([*base, "report", "--election", "kv-2025"]) == 2
    assert "not imported yet: kv-2025" in capsys.readouterr().err
    empty = ["--db", str(tmp_path / "empty.sqlite")]
    assert cli.main([*empty, "report", "--election", "all"]) == 2


def test_finance_json(base, capsys):
    capsys.readouterr()
    assert cli.main([*base, "finance", "--election", "ek-2023", "--district", "01", "--json"]) == 0
    res = json.loads(capsys.readouterr().out)
    assert [r["last_name"] for r in res["rows"]] == ["Virtanen", "Korhola"]


def test_finance_unknown_district_exits_2(base, capsys):
    assert cli.main([*base, "finance", "--election", "ek-2023", "--district", "Atlantis"]) == 2
    assert "no area matches" in capsys.readouterr().err


def test_export_to_stdout(base, capsys):
    capsys.readouterr()
    assert cli.main([*base, "export", "--election", "ek-2023", "--table", "contributions"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("id,") and len(lines) == 1 + 8


def test_unknown_election_is_rejected():
    with pytest.raises(SystemExit, match="unknown election"):
        cli._elections("xx-1999")
    assert [e.code for e in cli._elections("ek-2023,kv-2025")] == ["ek-2023", "kv-2025"]
    assert len(cli._elections("all")) == 4


def test_download_command(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(download, "download", lambda e, raw, refresh, log: calls.append((e.code, raw, refresh)))
    assert cli.main(["--raw-dir", str(tmp_path), "download", "--election", "ek-2023", "--refresh"]) == 0
    assert calls == [("ek-2023", tmp_path / "ek-2023", True)]


def test_import_downloads_when_online(tmp_path, raw_dir, monkeypatch, capsys):
    calls = []

    def fake_download(e, raw, refresh, log):
        calls.append(e.code)
        return {}

    monkeypatch.setattr(download, "download", fake_download)
    args = ["--db", str(tmp_path / "cli.sqlite"), "--raw-dir", str(raw_dir.parent)]
    assert cli.main([*args, "import", "--election", E.code]) == 0
    assert calls == [E.code]
    assert "unmatched filings: 2" in capsys.readouterr().out
