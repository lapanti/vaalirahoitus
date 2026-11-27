"""Read-side queries used by the CLI."""

from __future__ import annotations

import csv
import sqlite3
from typing import IO

SORTS = {
    "total": "f.income_total DESC NULLS LAST, f.last_name, f.first_name",
    "expenses": "f.expenses_total DESC NULLS LAST, f.last_name, f.first_name",
    "own": "f.own_funds DESC NULLS LAST, f.last_name, f.first_name",
    "votes": "c.votes_total DESC NULLS LAST, f.last_name, f.first_name",
    "name": "f.last_name, f.first_name, f.area_name",
}

KIND_SOURCES = {
    "current": "filing_current",
    "final": "(SELECT * FROM filing WHERE kind = 'final')",
    "advance": "(SELECT * FROM filing WHERE kind = 'advance')",
}

DONOR_LABEL = (
    "coalesce(x.donor_name, trim(coalesce(x.donor_first_name, '') || ' ' || coalesce(x.donor_last_name, '')))"
)


class AreaNotFound(LookupError):
    pass


def resolve_area(con: sqlite3.Connection, election: str, district: str) -> str:
    """Resolve --district to one area code: exact code, exact name, or a name prefix matching one area.

    'Kemi' is Kemi, not also Kemijärvi; 'Uudenmaan' resolves only if no other area starts with it.
    """
    areas = dict(con.execute("SELECT DISTINCT area_code, area_name FROM candidate WHERE election = ?", (election,)))
    d = district.strip().casefold()
    for code, name in areas.items():
        if d in (code.casefold(), name.casefold()):
            return code
        if d.isdigit() and code.isdigit() and int(d) == int(code):  # '1' is district '01'
            return code
    hits = sorted(code for code, name in areas.items() if name.casefold().startswith(d))
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise AreaNotFound(f"no area matches {district!r} in {election}")
    raise AreaNotFound(f"{district!r} is ambiguous in {election}: " + ", ".join(areas[h] for h in hits))


def _filters(con, election: str, district: str | None, party: str | None, candidate: str | None):
    where, args = ["f.election = ?"], [election]
    if district:
        where.append("f.area_code = ?")
        args.append(resolve_area(con, election, district))
    if party:
        where.append("upper(f.party) = upper(?)")
        args.append(party)
    if candidate:
        where.append("lower(f.first_name || ' ' || f.last_name) LIKE lower(?) ESCAPE '\\'")
        literal = candidate.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        args.append(f"%{literal}%")
    return " AND ".join(where), args


def finance(
    con: sqlite3.Connection,
    election: str,
    district: str | None = None,
    party: str | None = None,
    candidate: str | None = None,
    kind: str = "current",
    sort: str = "total",
    limit: int | None = None,
    top_donors: int = 3,
) -> dict:
    where, args = _filters(con, election, district, party, candidate)
    src = KIND_SOURCES[kind]
    sql = f"""
        SELECT f.id, f.kind, f.area_name, f.candidate_number, f.first_name, f.last_name, f.party,
               f.candidate_key, f.match_status, f.income_total, f.expenses_total, f.own_funds, f.loans,
               f.from_persons, f.from_companies, f.from_party, f.from_party_assocs, f.from_others,
               f.intermediated, f.support_group, f.under_threshold, f.received_date,
               c.votes_total, c.elected_status
        FROM {src} f LEFT JOIN candidate c ON c.candidate_key = f.candidate_key
        WHERE {where}
        ORDER BY {SORTS[sort]}
    """
    rows = [dict(r) for r in con.execute(sql, args)]
    totals = {
        k: sum(r[k] for r in rows if r[k] is not None)
        for k in ("income_total", "expenses_total", "own_funds", "loans", "from_persons", "from_companies",
                  "from_party", "from_party_assocs", "from_others", "intermediated")
    }
    totals["filings"] = len(rows)
    totals["filings_without_income_total"] = sum(1 for r in rows if r["income_total"] is None)
    if limit is not None:
        rows = rows[:limit]
    for r in rows:
        r["top_donors"] = [
            dict(d)
            for d in con.execute(
                f"""SELECT {DONOR_LABEL} AS donor, x.donor_type, x.amount
                    FROM contribution x WHERE x.filing_id = ? AND x.donor_type != 'loan'
                    ORDER BY x.amount DESC NULLS LAST, donor LIMIT ?""",
                (r["id"], top_donors),
            )
        ]
    agg = [
        dict(d)
        for d in con.execute(
            f"""SELECT min({DONOR_LABEL}) AS donor, x.donor_business_id AS business_id, x.donor_type,
                       count(DISTINCT x.filing_id) AS recipients, sum(x.amount) AS amount
                FROM contribution x JOIN {src} f ON f.id = x.filing_id
                WHERE {where} AND x.donor_type != 'loan'
                -- Organisations are grouped by business id (else name). Private persons are never
                -- merged across recipients: the same name is not evidence of the same person.
                GROUP BY coalesce(x.donor_business_id, {DONOR_LABEL}), x.donor_type,
                         CASE WHEN x.donor_type = 'person' THEN x.filing_id END
                ORDER BY amount DESC, donor LIMIT 10""",
            args,
        )
    ]
    return {"rows": rows, "totals": totals, "top_donors": agg}


def eur(cents: int | None) -> str:
    if cents is None:
        return "–"
    return f"{cents / 100:,.0f}".replace(",", " ")


def format_finance(res: dict) -> str:
    out = []
    hdr = f"{'candidate':32} {'party':6} {'area':26} {'kind':8} {'income €':>10} {'expenses €':>10} {'own €':>9}  top donors"
    out.append(hdr)
    out.append("-" * len(hdr))
    for r in res["rows"]:
        name = f"{r['first_name']} {r['last_name']}"
        if r["elected_status"] == "elected":
            name += " *"
        donors = "; ".join(f"{d['donor']} {eur(d['amount'])}" for d in r["top_donors"])
        out.append(
            f"{name[:32]:32} {(r['party'] or '')[:6]:6} {(r['area_name'] or '')[:26]:26} {r['kind']:8} "
            f"{eur(r['income_total']):>10} {eur(r['expenses_total']):>10} {eur(r['own_funds']):>9}  {donors}"
        )
    t = res["totals"]
    out.append("")
    out.append(
        f"{t['filings']} filings; income {eur(t['income_total'])} €, expenses {eur(t['expenses_total'])} €, "
        f"own funds {eur(t['own_funds'])} €, loans {eur(t['loans'])} €"
    )
    out.append(
        f"  from persons {eur(t['from_persons'])} €, companies {eur(t['from_companies'])} €, "
        f"party {eur(t['from_party'])} €, party associations {eur(t['from_party_assocs'])} €, "
        f"others {eur(t['from_others'])} €, intermediated {eur(t['intermediated'])} €"
    )
    if t["filings_without_income_total"]:
        out.append(f"  {t['filings_without_income_total']} filings left the income total empty (not counted as 0)")
    out.append("  * = elected. Candidates without a filing are not listed; that is not the same as zero money.")
    if res["top_donors"]:
        out.append("")
        out.append("top named donors in this selection:")
        for d in res["top_donors"]:
            out.append(f"  {eur(d['amount']):>10} €  {d['donor']} ({d['donor_type']}, {d['recipients']} recipients)")
    return "\n".join(out)


EXPORTS = {
    "filings": "SELECT * FROM filing WHERE election = ? ORDER BY kind, area_code, candidate_number, id",
    "current": "SELECT * FROM filing_current WHERE election = ? ORDER BY area_code, candidate_number, id",
    "contributions": "SELECT * FROM contribution WHERE election = ? ORDER BY kind, source_row",
    "candidates": "SELECT * FROM candidate WHERE election = ? ORDER BY area_code, candidate_number",
    "followups": "SELECT * FROM followup_item WHERE election = ? ORDER BY source_row",
}


def export_csv(con: sqlite3.Connection, table: str, election: str, out: IO[str]) -> int:
    cur = con.execute(EXPORTS[table], (election,))
    w = csv.writer(out, lineterminator="\n")
    w.writerow([d[0] for d in cur.description])
    n = 0
    for row in cur:
        w.writerow(["" if v is None else v for v in row])
        n += 1
    return n
