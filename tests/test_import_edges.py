"""Importer failure modes, provenance and the nationwide (EP) layout."""

import hashlib
import io
import zipfile

import pytest

from vaalirahoitus import db
from vaalirahoitus.elections import COUNTRY_AREA_NAME, ELECTIONS
from vaalirahoitus.importer import ImportCheckError, import_election
from vaalirahoitus.parse import SourceFormatError

from .conftest import (
    CANDIDATES,
    CONTRIB_HEADER,
    FILING_HEADER,
    FOLLOWUP_HEADER,
    E,
    candidate_line,
    contribution_row,
    filing_row,
    q,
    write_fixture,
)


def one(con, sql, *args):
    return con.execute(sql, args).fetchone()[0]


def rewrite(path, old, new):
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def write_candidates(raw, election, lines, members=("x_teat_maa.csv",)):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for m in members:
            zf.writestr(m, "".join(lines).encode("latin-1"))
    (raw / election.candidate_zip).write_bytes(buf.getvalue())


def test_manifest_is_recorded_as_provenance(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    manifest = {}
    for role in (*E.finance_files, "candidates"):
        name = E.candidate_zip if role == "candidates" else f"{role}_{E.finance_slug}.csv"
        data = (raw / name).read_bytes()
        manifest[role] = {"file": name, "url": f"https://example.invalid/{name}", "version_stamp": "1",
                          "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "fetched_at": "2026-01-01"}
    c = db.connect(tmp_path / "x.sqlite")
    import_election(c, E, raw, manifest)
    rows = {r["role"]: r for r in c.execute("SELECT * FROM source_file")}
    assert set(rows) == set(manifest)
    assert rows["E_VI"]["rows"] == 6 and rows["candidates"]["rows"] == 6
    assert rows["E_VI"]["sha256"] == manifest["E_VI"]["sha256"]


def test_unknown_form_section_is_an_error(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    rewrite(raw / f"RAHOITUSRIVIT_E_VI_{E.finance_slug}.csv", "'2.4'", "'2.9'")
    with pytest.raises(SourceFormatError, match="unknown form section '2.9'"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_unreadable_filing_amount_names_row_and_column(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw, final=[filing_row("0002", "Aino", "Virtanen", "Helsingin vaalipiiri", "VIHR", "5.5.2023",
                                         "paljon")])
    with pytest.raises(SourceFormatError, match=r"E_VI_eduskuntavaalit2023\.csv:2 expenses_total: not an amount"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_unreadable_contribution_amount_is_an_error(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    rewrite(raw / f"RAHOITUSRIVIT_E_VI_{E.finance_slug}.csv", "'2 000,00'", "'2 000,00,00'")
    with pytest.raises(SourceFormatError, match="not an amount"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_conflicting_thresholds_are_an_error(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    rewrite(raw / f"E_EI_{E.finance_slug}.csv", " 1500 ", " 800 ")
    with pytest.raises(SourceFormatError, match="threshold 800 != 1500|threshold 1500 != 800"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_several_thresholds_in_one_file_are_an_error(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    rewrite(raw / f"E_VI_{E.finance_slug}.csv", "vahintaan 1500 euron tukisuoritusta yrityksilta",
            "vahintaan 800 euron tukisuoritusta yrityksilta")
    with pytest.raises(SourceFormatError, match="several thresholds"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_duplicate_candidate_is_an_error(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    write_candidates(raw, E, [candidate_line(*c) for c in [*CANDIDATES, CANDIDATES[0]]])
    with pytest.raises(SourceFormatError, match="duplicate candidate ek-2023:01:0002"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_area_name_with_two_codes_is_an_error(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    lines = [candidate_line(*c) for c in CANDIDATES]
    lines.append(candidate_line("V", "09", "Helsingin vaalipiiri", "0099", "Uusi", "Ehdokas", "VIHR"))
    write_candidates(raw, E, lines)
    with pytest.raises(SourceFormatError, match="has codes 01, 09"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_candidate_zip_must_hold_one_csv(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    write_candidates(raw, E, [candidate_line(*c) for c in CANDIDATES], members=("a.csv", "b.csv"))
    with pytest.raises(SourceFormatError, match="expected one CSV"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_no_candidates_at_nomination_level_fails_loudly(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    write_candidates(raw, E, [candidate_line("A", *c[1:]) for c in CANDIDATES])
    with pytest.raises(ImportCheckError, match="no candidates at level V"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_short_candidate_line_is_an_error(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    write_candidates(raw, E, ["E;01;***;V\n"])
    with pytest.raises(SourceFormatError, match="candidate file line 1"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_no_named_contributions_fails_loudly(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    (raw / f"RAHOITUSRIVIT_E_VI_{E.finance_slug}.csv").write_text(q(CONTRIB_HEADER) + ";\n", encoding="utf-8")
    with pytest.raises(ImportCheckError, match="no named contributions"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_filing_without_name_fails_loudly(tmp_path):
    raw = tmp_path / "raw"
    rows = [filing_row("0002", "Aino", "Virtanen", "Helsingin vaalipiiri", "VIHR", "5.5.2023", "100"),
            filing_row("0006", "", "Nieminen", "Uudenmaan vaalipiiri", "SDP", "5.5.2023", "100")]
    write_fixture(raw, final=rows)
    with pytest.raises(ImportCheckError, match="1 filings without a name"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


# --- nationwide election: every candidate is in area FI ----------------------

EP = ELECTIONS["ep-2024"]


def write_ep(raw, area=COUNTRY_AREA_NAME):
    raw.mkdir(parents=True)

    def finance(role, header, rows):
        (raw / f"{role}_{EP.finance_slug}.csv").write_text(
            q(header) + ";\n" + "".join(q(r) + "\n" for r in rows), encoding="utf-8")

    finance("E_EI", FILING_HEADER, [])
    finance("E_VI", FILING_HEADER, [filing_row("0010", "Eeva", "Eurooppa", area, "VIHR", "1.7.2024", "5 000,00")])
    finance("RAHOITUSRIVIT_E_EI", CONTRIB_HEADER, [])
    finance("RAHOITUSRIVIT_E_VI", CONTRIB_HEADER, [
        contribution_row(donor="Esimerkki Oy", bid="1234567-8", section="2.4", amount="2000", rfirst="Eeva",
                         rlast="Eurooppa", area=area)])
    finance("E_JI", FOLLOWUP_HEADER, [])
    write_candidates(raw, EP, [candidate_line("M", "**", "Koko maa", "0010", "Eeva", "Eurooppa", "VIHR", 5000, "1")])


def test_ep_uses_the_country_area(tmp_path):
    raw = tmp_path / "raw"
    write_ep(raw)
    c = db.connect(tmp_path / "x.sqlite")
    rep = import_election(c, EP, raw, {})
    assert one(c, "SELECT candidate_key FROM filing") == "ep-2024:FI:0010"
    assert one(c, "SELECT link_status FROM contribution") == "linked"
    assert rep["final"]["match_rate_pct"] == 100.0


def test_ep_other_area_is_an_error(tmp_path):
    raw = tmp_path / "raw"
    write_ep(raw, area="Helsingin vaalipiiri")
    with pytest.raises(SourceFormatError, match="expected area 'Koko maa'"):
        import_election(db.connect(tmp_path / "x.sqlite"), EP, raw, {})
