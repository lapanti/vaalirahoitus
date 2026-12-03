"""Synthetic fixture election, written in the same formats as the real source files.

Everything here is made up: names, numbers and amounts do not describe real people.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from vaalirahoitus import db
from vaalirahoitus.elections import ELECTIONS
from vaalirahoitus.importer import CONTRIBUTION_HEADERS, FOLLOWUP_HEADERS

E = ELECTIONS["ek-2023"]
THRESHOLD = "1500"


def _filing_header() -> list[str]:
    cols = [
        "Ehdokasnumero", "Etunimet", "Sukunimi", "Arvo/ammatti/tehtava", "Vaalipiiri/Kunta", "Puolue",
        "Saapumispaiva", "Muokkauspaiva", "Ehdokkaan mahdollisen tukiryhman nimi",
    ]
    cols += [h for _, h in db.EXPENSE_COLUMNS]
    cols += [h for _, h in db.INCOME_COLUMNS[:3]]
    for (_, inc), (_, flag), (_, note) in zip(db.INCOME_COLUMNS[3:8], db.FLAG_COLUMNS, db.NOTE_COLUMNS):
        cols += [inc, flag.replace(" N ", f" {THRESHOLD} "), note]
    cols += [db.INCOME_COLUMNS[8][1], "E. vapaaehtoinen erittely"]
    return cols


FILING_HEADER = _filing_header()


def q(cells) -> str:
    return ";".join(f"'{c}'" for c in cells)


def filing_row(number, first, last, area, party, received, income="", own="", persons="", companies="",
               expenses=None, title="tutkija") -> list[str]:
    r = dict.fromkeys(FILING_HEADER, "")
    r.update({
        "Ehdokasnumero": number, "Etunimet": first, "Sukunimi": last, "Arvo/ammatti/tehtava": title,
        "Vaalipiiri/Kunta": area, "Puolue": party, "Saapumispaiva": received,
        "Vaalikampanjan kulut yhteensa": income if expenses is None else expenses,
        "Vaalikampanjan rahoitus yhteensa": income,
        "2.1 Rahoitus sisaltaa omia varoja yhteensa": own,
        "2.3 Rahoitus sisaltaa yksityishenkiloilta saatua tukea yhteensa": persons,
        "2.4 Rahoitus sisaltaa yrityksilta saatua tukea yhteensa": companies,
    })
    return [r[h] for h in FILING_HEADER]


HEL, UUS = "Helsingin vaalipiiri", "Uudenmaan vaalipiiri"

ADVANCE = [filing_row("0002", "Aino", "Virtanen", HEL, "VIHR", "1.4.2023", "1 000,00", "1000,00")]
FINAL = [
    # matched; amounts in the source's mixed formats
    filing_row("0002", "Aino", "Virtanen", HEL, "VIHR", "5.5.2023", "2 500,00", "1000,00", "1 500,00"),
    # number exists but the surname differs -> name_conflict
    filing_row("0003", "Matti", "Korhola", HEL, "KOK", "6.5.2023", "800,00", "800,00"),
    # two candidates with the same name, district and party -> contributions ambiguous
    filing_row("0002", "Liisa", "Mäkinen", UUS, "VIHR", "7.5.2023", "3000", "1000", "2000"),
    filing_row("0005", "Liisa", "Mäkinen", UUS, "VIHR", "7.5.2023", "100,00", "100,00"),
    # number not in the candidate list -> no_candidate
    filing_row("0009", "Ville", "Tuntematon", UUS, "PS", "8.5.2023", "50,00", "50,00"),
    # income total left empty: must stay NULL, not 0
    filing_row("0006", "Pekka", "Nieminen", UUS, "SDP", "9.5.2023", "", "", expenses="10,00"),
]


def contribution_row(donor="", bid="", dfirst="", dlast="", section="2.3", amount="", rfirst="", rlast="",
                     area=HEL, party="VIHR", loan=""):
    return [donor, bid, dfirst, dlast, "", section, loan, "", amount, rfirst, rlast, area, party]


CONTRIB_HEADER = list(CONTRIBUTION_HEADERS)
CONTRIBUTIONS_FINAL = [
    contribution_row(dfirst="Erkki ", dlast="Esimerkki", amount="1500", rfirst="Aino", rlast="Virtanen"),
    contribution_row(donor="Esimerkki Oy", bid="1234567-8", section="2.4", amount="2 000,00", rfirst="Aino",
                     rlast="Virtanen"),
    contribution_row(section="2.2", loan="Pankkilaina", amount="500", rfirst="Aino", rlast="Virtanen"),
    contribution_row(dfirst="Maija", dlast="Malli", amount="2000", rfirst="Liisa", rlast="Mäkinen", area=UUS),
    contribution_row(dfirst="Kalle", dlast="Kokeilu", amount="1600", rfirst="Nobody", rlast="Here", area=UUS),
    # same donor name, different recipient: must not be merged into one person
    contribution_row(dfirst="Erkki", dlast="Esimerkki", amount="1500", rfirst="Pekka", rlast="Nieminen", area=UUS,
                     party="SDP"),
    # thousands separator or decimal comma? stored as NULL and recorded
    contribution_row(section="2.2", loan="Toinen laina", amount="11,500", rfirst="Aino", rlast="Virtanen"),
]
CONTRIBUTIONS_ADVANCE = [
    contribution_row(donor="Esimerkki Oy", bid="1234567-8", section="2.4", amount="1500", rfirst="Aino",
                     rlast="Virtanen"),
]

FOLLOWUP_HEADER = list(FOLLOWUP_HEADERS)
FOLLOWUPS = [
    ["0002", "tutkija", "Aino Virtanen", "Otetut lainat yhteensä", "500,00", HEL, "VIHR", "1.2.2024", "", ""],
    ["0002", "tutkija", "Aino Virtanen", "Lisätiedot", "Laina maksettu omista varoista.", HEL, "VIHR",
     "1.2.2024", "", ""],
]


def candidate_line(level, area, area_name, number, first, last, party, votes=0, elected="3", muni="091") -> str:
    """One line of a vaalit.fi candidate file: fixed field order, padded, latin-1."""
    f = [""] * 45
    f[0], f[1], f[2], f[3], f[4] = "E   ", area, muni if level != "V" else "***", level, "****"
    f[11], f[14], f[15] = f"{party:6}", number, f"{area_name:40}"
    f[17], f[18] = f"{first:50}", f"{last:50}"
    f[34] = f"{votes:07d}"
    f[38] = elected
    return ";".join(f) + "\n"


CANDIDATES = [
    ("V", "01", HEL, "0002", "Aino", "Virtanen", "VIHR", 1200, "1"),
    ("V", "01", HEL, "0003", "Matti", "Korhonen", "KOK", 300, "2"),
    ("V", "02", UUS, "0002", "Liisa", "Mäkinen", "VIHR", 900, "1"),
    ("V", "02", UUS, "0005", "Liisa", "Mäkinen", "VIHR", 50, "3"),
    ("V", "02", UUS, "0006", "Pekka", "Nieminen", "SDP", 700, "2"),
    ("V", "02", UUS, "0007", "Sanni", "Sähkö", "KESK", 10, "3"),
]


def write_fixture(raw: Path, final=None) -> dict:
    raw.mkdir(parents=True, exist_ok=True)
    slug = E.finance_slug

    def finance(role, header, rows):
        text = q(header) + ";\n" + "".join(q(r) + "\n" for r in rows)
        (raw / f"{role}_{slug}.csv").write_text(text, encoding="utf-8")

    finance("E_EI", FILING_HEADER, ADVANCE)
    finance("E_VI", FILING_HEADER, FINAL if final is None else final)
    finance("RAHOITUSRIVIT_E_EI", CONTRIB_HEADER, CONTRIBUTIONS_ADVANCE)
    finance("RAHOITUSRIVIT_E_VI", CONTRIB_HEADER, CONTRIBUTIONS_FINAL)
    finance("E_JI", FOLLOWUP_HEADER, FOLLOWUPS)

    body = io.StringIO()
    for c in CANDIDATES:
        # polling-station rows that must be skipped, then the nomination-level row
        body.write(candidate_line("A", c[1], "Kallio A", c[3], c[4], c[5], c[6]))
        body.write(candidate_line(*c))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("ekv-2023_teat_maa.csv", body.getvalue().encode("latin-1"))
    (raw / E.candidate_zip).write_bytes(buf.getvalue())
    return {}  # importer falls back to conventional file names without a manifest


@pytest.fixture(autouse=True)
def _close_connections(monkeypatch):
    """Close every database a test opens, so ResourceWarning stays an error (see pyproject.toml)."""
    opened = []
    real = db.connect

    def tracking_connect(path):
        c = real(path)
        opened.append(c)
        return c

    monkeypatch.setattr(db, "connect", tracking_connect)
    yield opened
    for c in opened:
        c.close()


@pytest.fixture
def raw_dir(tmp_path) -> Path:
    raw = tmp_path / "raw" / E.code
    write_fixture(raw)
    return raw


@pytest.fixture
def con(tmp_path, raw_dir):
    from vaalirahoitus.importer import import_election

    c = db.connect(tmp_path / "test.sqlite")
    import_election(c, E, raw_dir, {})
    return c
