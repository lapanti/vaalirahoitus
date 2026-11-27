import io

import pytest

from vaalirahoitus import cli, db, query
from vaalirahoitus.importer import ImportCheckError, import_election
from vaalirahoitus.parse import SourceFormatError
from vaalirahoitus.report import election_report

from .conftest import FILING_HEADER, FINAL, HEL, E, filing_row, write_fixture


def one(con, sql, *args):
    return con.execute(sql, args).fetchone()[0]


def test_candidates_only_nomination_level(con):
    assert one(con, "SELECT count(*) FROM candidate") == 6
    row = con.execute("SELECT * FROM candidate WHERE candidate_key = 'ek-2023:01:0002'").fetchone()
    assert (row["first_name"], row["last_name"], row["votes_total"], row["elected_status"]) == (
        "Aino", "Virtanen", 1200, "elected")
    # latin-1 decoding
    assert one(con, "SELECT last_name FROM candidate WHERE candidate_key = 'ek-2023:02:0007'") == "Sähkö"


def test_filing_match_statuses(con):
    statuses = dict(con.execute(
        "SELECT candidate_number || ' ' || last_name, match_status FROM filing WHERE kind = 'final'"))
    assert statuses == {
        "0002 Virtanen": "matched",
        "0003 Korhola": "name_conflict",
        "0002 Mäkinen": "matched",
        "0005 Mäkinen": "matched",
        "0009 Tuntematon": "no_candidate",
        "0006 Nieminen": "matched",
    }
    assert one(con, "SELECT candidate_key FROM filing WHERE last_name = 'Korhola'") is None


def test_amounts_and_nulls(con):
    r = con.execute("SELECT * FROM filing WHERE kind = 'final' AND last_name = 'Virtanen'").fetchone()
    assert (r["income_total"], r["own_funds"], r["from_persons"]) == (250000, 100000, 150000)
    assert r["from_companies"] is None  # empty cell, not zero
    assert r["received_date"] == "2023-05-05"
    assert r["under_threshold"] is None  # EK has no such field: unknown, not "not ticked"
    assert one(con, "SELECT income_total FROM filing WHERE last_name = 'Nieminen'") is None
    assert one(con, "SELECT named_donor_threshold_eur FROM election WHERE code = 'ek-2023'") == 1500


def test_current_prefers_final(con):
    rows = con.execute(
        "SELECT kind, income_total FROM filing_current WHERE last_name = 'Virtanen'").fetchall()
    assert [tuple(r) for r in rows] == [("final", 250000)]
    assert one(con, "SELECT count(*) FROM filing_current") == 6


def test_contribution_links(con):
    rows = {(r["kind"], r["source_row"]): r for r in con.execute("SELECT * FROM contribution")}
    assert rows[("final", 2)]["link_status"] == "linked"
    assert rows[("final", 2)]["donor_first_name"] == "Erkki"  # trailing space stripped
    assert rows[("final", 3)]["donor_type"] == "company"
    assert rows[("final", 3)]["amount"] == 200000
    assert rows[("final", 4)]["donor_type"] == "loan"
    assert rows[("final", 5)]["link_status"] == "ambiguous"  # two Liisa Mäkinen filings
    assert rows[("final", 6)]["link_status"] == "no_filing"
    assert rows[("final", 8)]["amount"] is None
    assert rows[("advance", 2)]["link_status"] == "linked"
    adv_filing = one(con, "SELECT id FROM filing WHERE kind = 'advance'")
    assert rows[("advance", 2)]["filing_id"] == adv_filing


def test_followups(con):
    rows = con.execute("SELECT item, amount, candidate_key FROM followup_item ORDER BY source_row").fetchall()
    assert [tuple(r) for r in rows] == [
        ("Otetut lainat yhteensä", 50000, "ek-2023:01:0002"),
        ("Lisätiedot", None, "ek-2023:01:0002"),
    ]


def test_report(con):
    rep = election_report(con, "ek-2023")
    assert rep["final"]["filings"] == 6
    assert rep["final"]["matched"] == 4
    assert rep["final"]["match_rate_pct"] == 66.7
    assert rep["final"]["contribution_link_rate_pct"] == 71.4
    assert rep["amount_issues"] == [{"kind": "final", "source_table": "contribution", "source_row": 8,
                                     "column_name": "amount", "raw_value": "11,500"}]
    assert {u["match_status"] for u in rep["unmatched"]} == {"name_conflict", "no_candidate"}
    assert rep["current_filings"] == 6
    assert rep["candidates_with_filing"] == 4  # the two unmatched filings cover no candidate
    assert rep["coverage_pct_of_candidates"] == 66.7


def test_reimport_is_idempotent(con, raw_dir):
    before = [tuple(r) for r in con.execute("SELECT * FROM filing ORDER BY id")]
    import_election(con, E, raw_dir, {})
    after = [tuple(r) for r in con.execute("SELECT * FROM filing ORDER BY kind, source_row")]
    assert len(after) == len(before)
    assert one(con, "SELECT count(*) FROM contribution") == 8
    assert one(con, "SELECT count(*) FROM amount_issue") == 1


def test_empty_totals_fail_loudly(tmp_path):
    raw = tmp_path / "raw"
    blank = [filing_row("0002", "Aino", "Virtanen", HEL, "VIHR", "5.5.2023", "")]
    write_fixture(raw, final=blank)
    c = db.connect(tmp_path / "x.sqlite")
    with pytest.raises(ImportCheckError):
        import_election(c, E, raw, {})
    assert one(c, "SELECT count(*) FROM filing") == 0  # rolled back


def test_unknown_area_is_an_error(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw, final=[filing_row("0002", "Aino", "Virtanen", "Atlantiksen vaalipiiri", "VIHR", "5.5.2023", "1")])
    with pytest.raises(SourceFormatError, match="Atlantiksen"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_unknown_column_is_an_error(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    p = raw / f"E_VI_{E.finance_slug}.csv"
    p.write_text(p.read_text(encoding="utf-8").replace("'Radio'", "'Podcastit'", 1), encoding="utf-8")
    with pytest.raises(SourceFormatError, match="Podcastit"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_finance_query(con):
    res = query.finance(con, "ek-2023", district="uudenmaan", party="vihr")
    assert [r["candidate_number"] for r in res["rows"]] == ["0002", "0005"]
    assert res["totals"]["income_total"] == 310000
    assert res["rows"][0]["top_donors"] == []  # ambiguous contribution is not attributed
    res = query.finance(con, "ek-2023", district="01")
    aino = res["rows"][0]
    assert [d["donor"] for d in aino["top_donors"]] == ["Esimerkki Oy", "Erkki Esimerkki"]  # loan excluded
    text = query.format_finance(res)
    assert "Aino Virtanen *" in text


def test_person_donors_not_merged_across_recipients(con):
    res = query.finance(con, "ek-2023")
    erkki = [d for d in res["top_donors"] if d["donor"] == "Erkki Esimerkki"]
    assert [(d["recipients"], d["amount"]) for d in erkki] == [(1, 150000), (1, 150000)]
    company = [d for d in res["top_donors"] if d["donor"] == "Esimerkki Oy"]
    assert company[0]["business_id"] == "1234567-8"


def test_finance_null_total_not_counted(con):
    res = query.finance(con, "ek-2023", party="SDP")
    assert res["totals"]["income_total"] == 0
    assert res["totals"]["filings_without_income_total"] == 1


def test_export_csv(con):
    buf = io.StringIO()
    n = query.export_csv(con, "current", "ek-2023", buf)
    assert n == 6
    header = buf.getvalue().splitlines()[0].split(",")
    assert "income_total" in header and "candidate_key" in header


def test_cli_offline(tmp_path, raw_dir, capsys):
    dbp = tmp_path / "cli.sqlite"
    base = ["--db", str(dbp), "--raw-dir", str(raw_dir.parent)]
    assert cli.main([*base, "import", "--election", "ek-2023", "--offline"]) == 0
    out = capsys.readouterr().out
    assert "matched" in out and "unmatched filings: 2" in out
    assert cli.main([*base, "finance", "--election", "ek-2023", "--party", "VIHR", "--sort", "total"]) == 0
    assert "Liisa Mäkinen" in capsys.readouterr().out
    out_csv = tmp_path / "out.csv"
    assert cli.main([*base, "export", "--election", "ek-2023", "--format", "csv", "--out", str(out_csv)]) == 0
    assert out_csv.read_text(encoding="utf-8").count("\n") == 7


def test_two_filings_of_one_kind_fail_loudly(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw, final=[*FINAL, FINAL[0]])
    with pytest.raises(ImportCheckError, match="several filings"):
        import_election(db.connect(tmp_path / "x.sqlite"), E, raw, {})


def test_ambiguous_followup_amount_is_recorded(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    p = raw / f"E_JI_{E.finance_slug}.csv"
    p.write_text(p.read_text(encoding="utf-8").replace("'500,00'", "'11,500'"), encoding="utf-8")
    c = db.connect(tmp_path / "x.sqlite")
    import_election(c, E, raw, {})
    assert one(c, "SELECT count(*) FROM followup_item WHERE amount IS NULL") == 2
    assert one(c, "SELECT raw_value FROM amount_issue WHERE source_table = 'followup_item'") == "11,500"


def test_followup_surname_needs_word_boundary(tmp_path):
    raw = tmp_path / "raw"
    write_fixture(raw)
    p = raw / f"E_JI_{E.finance_slug}.csv"
    p.write_text(p.read_text(encoding="utf-8").replace("Aino Virtanen", "Aino Ahovirtanen"), encoding="utf-8")
    c = db.connect(tmp_path / "x.sqlite")
    import_election(c, E, raw, {})
    assert one(c, "SELECT count(candidate_key) FROM followup_item") == 0


def test_district_number_without_padding_and_limit_zero(con):
    assert query.resolve_area(con, "ek-2023", "1") == "01"
    res = query.finance(con, "ek-2023", limit=0)
    assert res["rows"] == [] and res["totals"]["filings"] == 6


def test_candidate_filter_is_literal(con):
    assert query.finance(con, "ek-2023", candidate="_")["rows"] == []
    assert len(query.finance(con, "ek-2023", candidate="aino virt")["rows"]) == 1


def test_fixture_header_matches_schema():
    # every filing column in the fixture maps to a schema column
    from vaalirahoitus.importer import FILING_HEADERS
    from vaalirahoitus.parse import normalise_header

    assert all(normalise_header(h)[0] in FILING_HEADERS for h in FILING_HEADER)
