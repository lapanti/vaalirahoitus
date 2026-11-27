"""Quality report for an imported election: match, link, coverage and consistency rates."""

from __future__ import annotations

import sqlite3

from .db import INCOME_PARTS


def _rate(num: int, den: int) -> float | None:
    return round(100.0 * num / den, 1) if den else None


def election_report(con: sqlite3.Connection, code: str) -> dict:
    one = lambda sql, *a: con.execute(sql, (code, *a)).fetchone()[0]

    rep: dict = {"election": code}
    rep["named_donor_threshold_eur"] = one("SELECT named_donor_threshold_eur FROM election WHERE code = ?")
    rep["candidates"] = one("SELECT count(*) FROM candidate WHERE election = ?")
    rep["candidates_elected_or_reserve"] = one(
        "SELECT count(*) FROM candidate WHERE election = ? AND elected_status IN ('elected', 'reserve')"
    )
    for kind in ("advance", "final"):
        n = one("SELECT count(*) FROM filing WHERE election = ? AND kind = ?", kind)
        matched = one("SELECT count(*) FROM filing WHERE election = ? AND kind = ? AND match_status = 'matched'", kind)
        c_n = one("SELECT count(*) FROM contribution WHERE election = ? AND kind = ?", kind)
        c_linked = one(
            "SELECT count(*) FROM contribution WHERE election = ? AND kind = ? AND link_status = 'linked'", kind
        )
        rep[kind] = {
            "filings": n,
            "matched": matched,
            "match_rate_pct": _rate(matched, n),
            "income_total_eur": one(
                "SELECT coalesce(sum(income_total), 0) FROM filing WHERE election = ? AND kind = ?", kind
            ) / 100,
            "contributions": c_n,
            "contributions_linked": c_linked,
            "contribution_link_rate_pct": _rate(c_linked, c_n),
        }
    rep["followup_items"] = one("SELECT count(*) FROM followup_item WHERE election = ?")

    current = one("SELECT count(*) FROM filing_current WHERE election = ?")
    rep["current_filings"] = current
    # Only matched filings cover a candidate; unmatched ones are listed under "unmatched".
    covered = one("SELECT count(DISTINCT candidate_key) FROM filing_current WHERE election = ?")
    rep["candidates_with_filing"] = covered
    rep["coverage_pct_of_candidates"] = _rate(covered, rep["candidates"])

    parts = " + ".join(f"coalesce({c}, 0)" for c in INCOME_PARTS)
    any_part = " OR ".join(f"{c} IS NOT NULL" for c in INCOME_PARTS)
    checked = one(
        f"SELECT count(*) FROM filing WHERE election = ? AND kind = 'final' AND income_total IS NOT NULL AND ({any_part})"
    )
    off = one(
        f"SELECT count(*) FROM filing WHERE election = ? AND kind = 'final' AND income_total IS NOT NULL"
        f" AND ({any_part}) AND abs(({parts}) - income_total) > 100"
    )
    rep["final_income_parts_checked"] = checked
    rep["final_income_parts_mismatch_pct"] = _rate(off, checked)

    rep["amount_issues"] = [
        dict(r)
        for r in con.execute(
            """SELECT kind, source_table, source_row, column_name, raw_value FROM amount_issue
               WHERE election = ? ORDER BY kind, source_table, source_row, column_name""",
            (code,),
        )
    ]
    rep["unmatched"] = [
        dict(r)
        for r in con.execute(
            """SELECT kind, source_row, area_name, candidate_number, first_name, last_name, party,
                      match_status, match_note
               FROM filing WHERE election = ? AND match_status != 'matched'
               ORDER BY kind, area_name, candidate_number""",
            (code,),
        )
    ]
    return rep


def format_report(rep: dict, list_unmatched: bool = True) -> str:
    lines = [f"== {rep['election']}  (named-donor threshold {rep['named_donor_threshold_eur']} €)"]
    lines.append(
        f"candidates {rep['candidates']}, elected or reserve {rep['candidates_elected_or_reserve']}, "
        f"filings in use {rep['current_filings']}, candidates with a matched filing "
        f"{rep['candidates_with_filing']} ({rep['coverage_pct_of_candidates']} %)"
    )
    for kind in ("advance", "final"):
        k = rep[kind]
        lines.append(
            f"{kind:8} filings {k['filings']:6}  matched {k['matched']:6} ({k['match_rate_pct']} %)  "
            f"income {k['income_total_eur']:,.0f} €  contributions {k['contributions']} "
            f"linked {k['contributions_linked']} ({k['contribution_link_rate_pct']} %)".replace(",", " ")
        )
    lines.append(f"follow-up loan report items {rep['followup_items']}")
    lines.append(
        f"final filings whose sections 2.1-2.8 differ from the income total by > 1 €: "
        f"{rep['final_income_parts_mismatch_pct']} % of {rep['final_income_parts_checked']}"
    )
    if rep["amount_issues"]:
        lines.append(f"ambiguous amounts stored as NULL: {len(rep['amount_issues'])}")
        for a in rep["amount_issues"]:
            lines.append(
                f"  {a['kind']:8} {a['source_table']} row {a['source_row']} {a['column_name']}: {a['raw_value']!r}"
            )
    if rep["unmatched"]:
        lines.append(f"unmatched filings: {len(rep['unmatched'])}")
        if list_unmatched:
            for u in rep["unmatched"]:
                lines.append(
                    f"  {u['kind']:8} row {u['source_row']:5}  {u['area_name']} #{u['candidate_number']} "
                    f"{u['first_name']} {u['last_name']} ({u['party']}): {u['match_status']} {u['match_note'] or ''}"
                )
    return "\n".join(lines)
