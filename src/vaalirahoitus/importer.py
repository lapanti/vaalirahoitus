"""Import one election's source files into the database."""

from __future__ import annotations

import sqlite3
import zipfile
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from . import db, parse
from .elections import COUNTRY_AREA_CODE, COUNTRY_AREA_NAME, Election
from .parse import SourceFormatError

KINDS = {"E_EI": "advance", "E_VI": "final"}
DONOR_FILES = {"RAHOITUSRIVIT_E_EI": "advance", "RAHOITUSRIVIT_E_VI": "final"}

SECTION_TYPES = {
    "2.2": "loan",
    "2.3": "person",
    "2.4": "company",
    "2.5": "party",
    "2.6": "party_association",
    "2.7": "other",
    "2.8": "intermediated",
}

FILING_HEADERS: dict[str, tuple[str, str]] = {}
for _col, _hdr in db.TEXT_COLUMNS:
    FILING_HEADERS[_hdr] = (_col, "text")
for _col, _hdr in db.DATE_COLUMNS:
    FILING_HEADERS[_hdr] = (_col, "date")
for _col, _hdr in db.EXPENSE_COLUMNS + db.INCOME_COLUMNS:
    FILING_HEADERS[_hdr] = (_col, "money")
for _col, _hdr in db.FLAG_COLUMNS:
    FILING_HEADERS[_hdr] = (_col, "flag")
for _col, _hdr in db.NOTE_COLUMNS:
    FILING_HEADERS[_hdr] = (_col, "text")
FILING_HEADERS[db.UNDER_THRESHOLD[1]] = (db.UNDER_THRESHOLD[0], "flag")

CONTRIBUTION_HEADERS = {
    "Tukija": "donor_name",
    "Tukijan y-tunnus/yhdistysrekisterinumero jos on": "donor_business_id",
    "Tukijan etunimet": "donor_first_name",
    "Tukijan sukunimi": "donor_last_name",
    "Tukijan kotikunta jos on": "donor_municipality",
    "Tukilahteen lomakenumerot": "section",
    "Lainan nimi": "loan_name",
    "Lainan takaisinmaksuaika/laina-aika": "loan_term",
    "Tuen maara": "amount",
    "Tuen saajan etunimet": "recipient_first_name",
    "Tuen saajan Sukunimi": "recipient_last_name",
    "Vaalipiiri / Kunta": "area_name",
    "Tuen saajan puolue": "party",
}
# Columns present in some donor files that duplicate filing data; read but not stored.
CONTRIBUTION_IGNORED = {"Ehdolla molemmissa samanaikaisissa vaaleissa", "Aluevaalit 2025", "Kuntavaalit 2025"}

FOLLOWUP_HEADERS = {
    "Ehdokasnumero": "candidate_number",
    "Ilmoitusvelvollinen/arvo, ammatti, tehtava": "filer_title",
    "Ilmoitusvelvollinen/nimi": "filer_name",
    "Erittely": "item",
    "Summa €": "value_text",
    "Vaalipiiri/Kunta": "area_name",
    "Puolue": "party",
    "Saapumispaiva": "received_date",
    "Muokkauspaiva": "modified_date",
    "Tukiryhma": "support_group",
}


class ImportCheckError(RuntimeError):
    """Imported data failed a sanity check (e.g. every total is empty)."""


def candidate_key(election: str, area_code: str, number: str) -> str:
    return f"{election}:{area_code}:{number}"


def _num(value: str | None) -> str | None:
    """Candidate numbers are zero-padded to four digits in both sources."""
    if value is None:
        return None
    v = value.strip()
    return v.zfill(4) if v.isdigit() else v or None


def _map_header(header: list[str], known: dict, path: Path, ignored=frozenset()):
    """Map each header cell to a known target; unknown headers are an error."""
    out, thresholds = [], set()
    for h in header:
        norm, threshold = parse.normalise_header(h)
        if threshold is not None:
            thresholds.add(threshold)
        if norm in known:
            out.append(known[norm])
        elif norm in ignored:
            out.append(None)
        else:
            raise SourceFormatError(f"{path.name}: unknown column {h!r}")
    if len(thresholds) > 1:
        raise SourceFormatError(f"{path.name}: several thresholds in headers: {sorted(thresholds)}")
    return out, (thresholds.pop() if thresholds else None)


class Importer:
    def __init__(self, con: sqlite3.Connection, election: Election, raw_dir: Path, manifest: dict):
        self.con = con
        self.e = election
        self.raw_dir = raw_dir
        self.manifest = manifest
        self.area_by_name: dict[str, str] = {}
        self.area_name_by_code: dict[str, str] = {}
        self.candidates: dict[str, sqlite3.Row | dict] = {}
        self.threshold: int | None = None
        self.row_counts: dict[str, int] = {}
        self.issues: list[tuple] = []

    def _money(self, cell: str, kind: str, table: str, row: int, col: str) -> int | None:
        """Parse an amount; an ambiguous one is stored as NULL and recorded, never guessed."""
        try:
            return parse.cents(cell)
        except parse.AmbiguousAmount:
            self.issues.append((self.e.code, kind, table, row, col, cell.strip()))
            return None

    # -- helpers -----------------------------------------------------------

    def _path(self, role: str) -> Path:
        if role in self.manifest:
            return self.raw_dir / self.manifest[role]["file"]
        if role == "candidates":
            return self.raw_dir / self.e.candidate_zip
        return self.raw_dir / f"{role}_{self.e.finance_slug}.csv"

    def _area_code(self, area_name: str | None, municipality_code: str | None, where: str) -> str:
        if self.e.area_kind == "country":
            if area_name != COUNTRY_AREA_NAME:
                raise SourceFormatError(f"{where}: expected area {COUNTRY_AREA_NAME!r}, got {area_name!r}")
            return COUNTRY_AREA_CODE
        if self.e.area_kind == "municipality" and municipality_code:
            code = municipality_code.zfill(3)
            known = self.area_name_by_code.get(code)
            if known is None or known != area_name:
                raise SourceFormatError(
                    f"{where}: municipality {code} {area_name!r} not in candidate list (has {known!r})"
                )
            return code
        code = self.area_by_name.get(area_name or "")
        if code is None:
            raise SourceFormatError(f"{where}: area {area_name!r} not found in candidate list")
        return code

    # -- steps -------------------------------------------------------------

    def clear(self) -> None:
        for table in ("amount_issue", "followup_item", "contribution", "filing", "candidate", "source_file", "election"):
            col = "code" if table == "election" else "election"
            self.con.execute(f"DELETE FROM {table} WHERE {col} = ?", (self.e.code,))

    def load_candidates(self) -> None:
        path = self._path("candidates")
        rows = []
        with zipfile.ZipFile(path) as zf:
            members = [m for m in zf.namelist() if m.lower().endswith(".csv")]
            if len(members) != 1:
                raise SourceFormatError(f"{path.name}: expected one CSV inside, found {members}")
            with zf.open(members[0]) as fh:
                for r in parse.iter_candidate_rows(fh, self.e.nomination_level):
                    if self.e.area_kind == "country":
                        area_code, area_name = COUNTRY_AREA_CODE, COUNTRY_AREA_NAME
                    elif self.e.area_kind == "municipality":
                        area_code, area_name = r["municipality_code"], r["area_name"]
                    else:
                        area_code, area_name = r["area_code"], r["area_name"]
                    number = _num(r["number"])
                    key = candidate_key(self.e.code, area_code, number)
                    if key in self.candidates:
                        raise SourceFormatError(f"{path.name}: duplicate candidate {key}")
                    row = {
                        "candidate_key": key,
                        "election": self.e.code,
                        "area_code": area_code,
                        "area_name": area_name,
                        "candidate_number": number,
                        "first_name": r["first_name"] or None,
                        "last_name": r["last_name"] or None,
                        "party": r["party"] or None,
                        "votes_total": int(r["votes_total"]) if r["votes_total"].isdigit() else None,
                        "elected_status": parse.ELECTED_STATUS.get(r["elected"]),
                    }
                    self.candidates[key] = row
                    rows.append(row)
                    prev = self.area_by_name.setdefault(area_name, area_code)
                    if prev != area_code:
                        raise SourceFormatError(f"{path.name}: area name {area_name!r} has codes {prev}, {area_code}")
                    self.area_name_by_code[area_code] = area_name
        if not rows:
            raise ImportCheckError(f"{path.name}: no candidates at level {self.e.nomination_level}")
        cols = list(rows[0])
        self.con.executemany(
            f"INSERT INTO candidate ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [tuple(r[c] for c in cols) for r in rows],
        )
        self.row_counts["candidates"] = len(rows)

    def load_filings(self, role: str) -> None:
        kind = KINDS[role]
        path = self._path(role)
        header, rows = parse.read_finance_csv(path)
        targets, threshold = _map_header(header, FILING_HEADERS, path)
        if threshold is not None:
            if self.threshold not in (None, threshold):
                raise SourceFormatError(f"{path.name}: threshold {threshold} != {self.threshold}")
            self.threshold = threshold
        out = []
        for i, raw in enumerate(rows, start=2):
            rec: dict[str, object] = {}
            for (col, typ), cell in zip(targets, raw):
                try:
                    if typ == "text":
                        rec[col] = parse.text(cell)
                    elif typ == "date":
                        rec[col] = parse.fi_date(cell)
                    elif typ == "money":
                        rec[col] = self._money(cell, kind, "filing", i, col)
                    else:
                        rec[col] = parse.flag(cell)
                except SourceFormatError as exc:
                    raise SourceFormatError(f"{path.name}:{i} {col}: {exc}") from None
            rec["candidate_number"] = _num(rec.get("candidate_number"))
            where = f"{path.name}:{i}"
            rec["area_code"] = self._area_code(rec.get("area_name"), rec.get("municipality_code"), where)
            if rec.get("municipality_code"):
                rec["municipality_code"] = rec["municipality_code"].zfill(3)
            key = candidate_key(self.e.code, rec["area_code"], rec["candidate_number"])
            cand = self.candidates.get(key)
            if cand is None:
                rec["candidate_key"], rec["match_status"], rec["match_note"] = None, "no_candidate", key
            elif parse.name_key(cand["last_name"]) != parse.name_key(rec.get("last_name")):
                rec["candidate_key"], rec["match_status"] = None, "name_conflict"
                rec["match_note"] = f"{key} is {cand['first_name']} {cand['last_name']}"
            else:
                rec["candidate_key"], rec["match_status"], rec["match_note"] = key, "matched", None
            rec.update(election=self.e.code, kind=kind, source_row=i)
            out.append(rec)
        # An empty advance file is allowed; check() guards the final filings.
        self._insert("filing", out)
        self.row_counts[role] = len(out)

    def load_contributions(self, role: str) -> None:
        kind = DONOR_FILES[role]
        path = self._path(role)
        header, rows = parse.read_finance_csv(path)
        targets, _ = _map_header(header, CONTRIBUTION_HEADERS, path, CONTRIBUTION_IGNORED)

        index: dict[tuple, list[int]] = defaultdict(list)
        for fid, area, party, first, last in self.con.execute(
            "SELECT id, area_name, party, first_name, last_name FROM filing WHERE election = ? AND kind = ?",
            (self.e.code, kind),
        ):
            index[(area, party, parse.name_key(first), parse.name_key(last))].append(fid)

        out = []
        for i, raw in enumerate(rows, start=2):
            rec: dict[str, object] = {}
            for col, cell in zip(targets, raw):
                if col is None:
                    continue
                rec[col] = parse.text(cell) if col != "amount" else cell
            try:
                rec["amount"] = self._money(rec["amount"] or "", kind, "contribution", i, "amount")
            except SourceFormatError as exc:
                raise SourceFormatError(f"{path.name}:{i}: {exc}") from None
            section = rec["section"]
            if section not in SECTION_TYPES:
                raise SourceFormatError(f"{path.name}:{i}: unknown form section {section!r}")
            rec["donor_type"] = SECTION_TYPES[section]
            hits = index.get(
                (
                    rec["area_name"],
                    rec["party"],
                    parse.name_key(rec["recipient_first_name"]),
                    parse.name_key(rec["recipient_last_name"]),
                ),
                [],
            )
            if len(hits) == 1:
                rec["filing_id"], rec["link_status"] = hits[0], "linked"
            else:
                rec["filing_id"], rec["link_status"] = None, ("ambiguous" if hits else "no_filing")
            rec.update(election=self.e.code, kind=kind, source_row=i)
            out.append(rec)
        self._insert("contribution", out)
        self.row_counts[role] = len(out)

    def load_followups(self) -> None:
        path = self._path("E_JI")
        header, rows = parse.read_finance_csv(path)
        targets, _ = _map_header(header, FOLLOWUP_HEADERS, path)
        out = []
        for i, raw in enumerate(rows, start=2):
            rec = {col: parse.text(cell) for col, cell in zip(targets, raw)}
            rec["candidate_number"] = _num(rec["candidate_number"])
            rec["received_date"] = parse.fi_date(rec["received_date"] or "")
            rec["modified_date"] = parse.fi_date(rec["modified_date"] or "")
            rec["area_code"] = self._area_code(rec["area_name"], None, f"{path.name}:{i}")
            try:
                rec["amount"] = self._money(rec["value_text"] or "", "final", "followup_item", i, "amount")
            except SourceFormatError:
                rec["amount"] = None  # free-text item such as "Lisätiedot"
            key = candidate_key(self.e.code, rec["area_code"], rec["candidate_number"])
            cand = self.candidates.get(key)
            filer, surname = parse.name_key(rec["filer_name"]), parse.name_key(cand["last_name"]) if cand else ""
            ok = bool(surname) and (filer == surname or filer.endswith(" " + surname))
            rec["candidate_key"] = key if ok else None
            rec.update(election=self.e.code, source_row=i)
            out.append(rec)
        self._insert("followup_item", out)
        self.row_counts["E_JI"] = len(out)

    def _insert(self, table: str, out: list[dict]) -> None:
        """Insert dict rows; an empty source file (header only) inserts nothing."""
        if not out:
            return
        cols = sorted({c for r in out for c in r})
        self.con.executemany(
            f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [tuple(r.get(c) for c in cols) for r in out],
        )

    def check(self) -> None:
        """Fail loudly if the import produced empty totals (e.g. a CSV dialect regression)."""
        q = self.con.execute(
            """SELECT count(*), count(income_total), coalesce(sum(income_total), 0),
                      count(expenses_total), coalesce(sum(expenses_total), 0)
               FROM filing WHERE election = ? AND kind = 'final'""",
            (self.e.code,),
        ).fetchone()
        n, n_income, s_income, n_exp, s_exp = q
        if n == 0 or n_income == 0 or s_income <= 0 or n_exp == 0 or s_exp <= 0:
            raise ImportCheckError(
                f"{self.e.code}: final filings look empty: rows={n} income_cells={n_income} "
                f"income_sum={s_income} expense_cells={n_exp} expense_sum={s_exp}"
            )
        c = self.con.execute(
            "SELECT count(*), coalesce(sum(amount), 0) FROM contribution WHERE election = ? AND kind = 'final'",
            (self.e.code,),
        ).fetchone()
        if c[0] == 0 or c[1] <= 0:
            raise ImportCheckError(f"{self.e.code}: no named contributions with amounts in final filings")
        named = self.con.execute(
            "SELECT count(*) FROM filing WHERE election = ? AND first_name IS NOT NULL AND last_name IS NOT NULL",
            (self.e.code,),
        ).fetchone()[0]
        total = self.con.execute("SELECT count(*) FROM filing WHERE election = ?", (self.e.code,)).fetchone()[0]
        if named != total:
            raise ImportCheckError(f"{self.e.code}: {total - named} filings without a name")
        # filing_current and every total assume one filing per candidate and kind.
        dup = self.con.execute(
            """SELECT kind, area_code, candidate_number, count(*) FROM filing WHERE election = ?
               GROUP BY kind, area_code, candidate_number HAVING count(*) > 1 ORDER BY 1, 2, 3 LIMIT 5""",
            (self.e.code,),
        ).fetchall()
        if dup:
            raise ImportCheckError(f"{self.e.code}: several filings of one kind for a candidate: {[tuple(d) for d in dup]}")

    def record_sources(self) -> None:
        now = datetime.now(UTC).replace(microsecond=0).isoformat()
        self.con.execute(
            "UPDATE election SET named_donor_threshold_eur = ?, imported_at = ? WHERE code = ?",
            (self.threshold, now, self.e.code),
        )
        for role in (*self.e.finance_files, "candidates"):
            m = self.manifest.get(role)
            if not m:
                continue
            self.con.execute(
                "INSERT INTO source_file (election, role, url, version_stamp, sha256, bytes, fetched_at, rows)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (self.e.code, role, m["url"], m.get("version_stamp"), m["sha256"], m["bytes"],
                 m.get("fetched_at"), self.row_counts.get(role)),
            )

    def run(self) -> None:
        with self.con:
            self.clear()
            self.con.execute("INSERT INTO election (code, name) VALUES (?, ?)", (self.e.code, self.e.name))
            self.load_candidates()
            for role in KINDS:
                self.load_filings(role)
            for role in DONOR_FILES:
                self.load_contributions(role)
            if "E_JI" in self.e.finance_files:
                self.load_followups()
            self.con.executemany(
                "INSERT INTO amount_issue (election, kind, source_table, source_row, column_name, raw_value)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                self.issues,
            )
            self.record_sources()
            self.check()


def import_election(con: sqlite3.Connection, election: Election, raw_dir: Path, manifest: dict) -> dict:
    Importer(con, election, raw_dir, manifest).run()
    from .report import election_report

    return election_report(con, election.code)
