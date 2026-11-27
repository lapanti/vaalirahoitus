"""SQLite schema. Money is stored as integer cents; NULL means the source cell was empty."""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

# Filing amount columns: (column, finance CSV header with the euro threshold replaced by N).
EXPENSE_COLUMNS = [
    ("expenses_total", "Vaalikampanjan kulut yhteensa"),
    ("exp_print_media", "Sanoma- ilmaisjakelu- ja aikakauslehdet"),
    ("exp_radio", "Radio"),
    ("exp_tv", "Televisio"),
    ("exp_online", "Tietoverkot"),
    ("exp_other_media", "Muut viestintavalineet"),
    ("exp_outdoor", "Ulkomainonta"),
    ("exp_printed", "Vaalilehtien esitteiden ja muun painetun materiaalin hankinta"),
    ("exp_ad_design", "Mainonnan suunnittelu"),
    ("exp_events", "Vaalitilaisuudet"),
    ("exp_fundraising", "Vastikeellisen tuen hankintakulut"),
    ("exp_other", "Muut kulut"),
]

INCOME_COLUMNS = [
    ("income_total", "Vaalikampanjan rahoitus yhteensa"),
    ("own_funds", "2.1 Rahoitus sisaltaa omia varoja yhteensa"),
    ("loans", "2.2 Rahoitus sisaltaa ehdokkaan ja tukiryhman ottamia lainoja yhteensa"),
    ("from_persons", "2.3 Rahoitus sisaltaa yksityishenkiloilta saatua tukea yhteensa"),
    ("from_companies", "2.4 Rahoitus sisaltaa yrityksilta saatua tukea yhteensa"),
    ("from_party", "2.5 Rahoitus sisaltaa puolueelta saatua tukea yhteensa"),
    ("from_party_assocs", "2.6 Rahoitus sisaltaa puolueyhdistyksilta saatua tukea yhteensa"),
    ("from_others", "2.7 Rahoitus sisaltaa muilta tahoilta saatua tukea yhteensa"),
    ("intermediated", "2.8 Rahoitus sisaltaa valitettya tukea yhteensa"),
]

# Income sections 2.1-2.8, which should add up to income_total.
INCOME_PARTS = [c for c, _ in INCOME_COLUMNS[1:]]

# "No single contribution of at least N euros from ..." checkboxes, and the free-text
# note next to each section total.
_SECTIONS = [
    ("persons", "2.3", "yksityishenkilolta", "yksityishenkiloilta"),
    ("companies", "2.4", "yrityksilta", "yrityksilta"),
    ("party", "2.5", "puolueelta", "puolueelta"),
    ("party_assocs", "2.6", "puolueyhdistyksilta", "puolueyhdistyksilta"),
    ("others", "2.7", "muilta tahoilta", "muilta tahoilta"),
]
FLAG_COLUMNS = [
    (f"no_named_{key}", f'{sec} Ei sisalla yhtaan vahintaan N euron tukisuoritusta {abl} ("x")')
    for key, sec, abl, _ in _SECTIONS
]
NOTE_COLUMNS = [
    (f"note_{key}", f"{sec} Rahoitus sisaltaa {ela} saatua tukea yhteensa lisatietokentan teksti")
    for key, sec, _, ela in _SECTIONS
]

TEXT_COLUMNS = [
    ("candidate_number", "Ehdokasnumero"),
    ("municipality_code", "Kuntanumero"),
    ("first_name", "Etunimet"),
    ("last_name", "Sukunimi"),
    ("title", "Arvo/ammatti/tehtava"),
    ("area_name", "Vaalipiiri/Kunta"),
    ("party", "Puolue"),
    ("in_both_elections", "Ehdolla molemmissa samanaikaisissa vaaleissa"),
    ("source_status_av_2025", "Aluevaalit 2025"),
    ("source_status_kv_2025", "Kuntavaalit 2025"),
    ("support_group", "Ehdokkaan mahdollisen tukiryhman nimi"),
    ("free_breakdown", "E. vapaaehtoinen erittely"),
]
DATE_COLUMNS = [("received_date", "Saapumispaiva"), ("modified_date", "Muokkauspaiva")]
UNDER_THRESHOLD = ("under_threshold", "Vaalirahoitukseni ei ole ylittanyt N euroa")

FILING_MONEY = [c for c, _ in EXPENSE_COLUMNS + INCOME_COLUMNS]

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS election (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    named_donor_threshold_eur INTEGER,  -- read from the source column headers
    imported_at TEXT
);

CREATE TABLE IF NOT EXISTS source_file (
    election TEXT NOT NULL REFERENCES election(code),
    role TEXT NOT NULL,          -- E_EI, E_VI, E_JI, RAHOITUSRIVIT_E_EI, RAHOITUSRIVIT_E_VI, candidates
    url TEXT NOT NULL,
    version_stamp TEXT,          -- the ?dl= stamp on the finance site, or HTTP Last-Modified
    sha256 TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    fetched_at TEXT,
    rows INTEGER,
    PRIMARY KEY (election, role)
);

-- Official candidate list (vaalit.fi), nomination-level rows only.
CREATE TABLE IF NOT EXISTS candidate (
    candidate_key TEXT PRIMARY KEY,   -- election:area_code:candidate_number
    election TEXT NOT NULL REFERENCES election(code),
    area_code TEXT NOT NULL,          -- electoral district / county / municipality number, FI for EP
    area_name TEXT NOT NULL,
    candidate_number TEXT NOT NULL,
    first_name TEXT,
    last_name TEXT,
    party TEXT,
    votes_total INTEGER,
    elected_status TEXT               -- elected | reserve | not_elected | ineligible
);
CREATE INDEX IF NOT EXISTS candidate_election ON candidate(election, area_code);

CREATE TABLE IF NOT EXISTS filing (
    id INTEGER PRIMARY KEY,
    election TEXT NOT NULL REFERENCES election(code),
    kind TEXT NOT NULL CHECK (kind IN ('advance', 'final')),
    source_row INTEGER NOT NULL,
    area_code TEXT NOT NULL,
    {", ".join(f"{c} TEXT" for c, _ in TEXT_COLUMNS)},
    {", ".join(f"{c} TEXT" for c, _ in DATE_COLUMNS)},
    under_threshold INTEGER,          -- KV 2025: "my funding did not exceed N euros" ticked
    {", ".join(f"{c} INTEGER" for c in FILING_MONEY)},
    {", ".join(f"{c} INTEGER" for c, _ in FLAG_COLUMNS)},
    {", ".join(f"{c} TEXT" for c, _ in NOTE_COLUMNS)},
    candidate_key TEXT REFERENCES candidate(candidate_key),
    match_status TEXT NOT NULL,       -- matched | no_candidate | name_conflict
    match_note TEXT,
    UNIQUE (election, kind, source_row)
);
CREATE INDEX IF NOT EXISTS filing_candidate ON filing(candidate_key);
CREATE INDEX IF NOT EXISTS filing_election ON filing(election, kind);
-- Serves the NOT EXISTS lookup in filing_current; without it that view is quadratic.
CREATE INDEX IF NOT EXISTS filing_number ON filing(election, kind, area_code, candidate_number);

-- One row per named contribution or loan line (RAHOITUSRIVIT files).
CREATE TABLE IF NOT EXISTS contribution (
    id INTEGER PRIMARY KEY,
    election TEXT NOT NULL REFERENCES election(code),
    kind TEXT NOT NULL CHECK (kind IN ('advance', 'final')),
    source_row INTEGER NOT NULL,
    filing_id INTEGER REFERENCES filing(id),
    link_status TEXT NOT NULL,        -- linked | no_filing | ambiguous
    donor_type TEXT NOT NULL,         -- person | company | party | party_association | other | intermediated | loan
    section TEXT NOT NULL,            -- form section 2.2-2.8
    donor_name TEXT,                  -- organisation name as published (may be truncated with ...)
    donor_business_id TEXT,           -- y-tunnus or association register number
    donor_first_name TEXT,
    donor_last_name TEXT,
    donor_municipality TEXT,
    loan_name TEXT,
    loan_term TEXT,
    amount INTEGER,                   -- cents
    recipient_first_name TEXT,
    recipient_last_name TEXT,
    area_name TEXT,
    party TEXT,
    UNIQUE (election, kind, source_row)
);
CREATE INDEX IF NOT EXISTS contribution_filing ON contribution(filing_id);

-- Follow-up loan reports (E_JI), long form, one line per published item.
CREATE TABLE IF NOT EXISTS followup_item (
    id INTEGER PRIMARY KEY,
    election TEXT NOT NULL REFERENCES election(code),
    source_row INTEGER NOT NULL,
    candidate_number TEXT,
    area_name TEXT,
    area_code TEXT,
    candidate_key TEXT REFERENCES candidate(candidate_key),
    filer_name TEXT,
    filer_title TEXT,
    party TEXT,
    support_group TEXT,
    item TEXT,
    value_text TEXT,
    amount INTEGER,                   -- cents, when value_text is an amount
    received_date TEXT,
    modified_date TEXT,
    UNIQUE (election, source_row)
);

-- Amounts whose format is ambiguous (e.g. '11,500': 11.50 or 11 500?). Stored as NULL in
-- their table; the raw text is kept here for manual review.
CREATE TABLE IF NOT EXISTS amount_issue (
    election TEXT NOT NULL REFERENCES election(code),
    kind TEXT NOT NULL,
    source_table TEXT NOT NULL,       -- filing | contribution | followup_item
    source_row INTEGER NOT NULL,
    column_name TEXT NOT NULL,
    raw_value TEXT NOT NULL,
    PRIMARY KEY (election, kind, source_table, source_row, column_name)
);

-- The filing to use for totals: the final filing when one exists, else the advance one.
CREATE VIEW IF NOT EXISTS filing_current AS
SELECT f.* FROM filing f
WHERE f.kind = 'final'
   OR NOT EXISTS (
        SELECT 1 FROM filing g
        WHERE g.kind = 'final' AND g.election = f.election
          AND g.area_code = f.area_code AND g.candidate_number = f.candidate_number);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    con.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
    )
    con.commit()
    return con
