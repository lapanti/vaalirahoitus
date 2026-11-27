"""Municipal-election layout: Kuntanumero column, 800 € threshold, municipality as the area."""

import io
import zipfile

import pytest

from vaalirahoitus import db, query
from vaalirahoitus.elections import ELECTIONS
from vaalirahoitus.importer import CONTRIBUTION_HEADERS, import_election

from .conftest import FILING_HEADER, candidate_line, q

KV = ELECTIONS["kv-2025"]
UNDER = "Vaalirahoitukseni ei ole ylittanyt 800 euroa"
HEADER = [h.replace(" 1500 ", " 800 ") for h in FILING_HEADER]
HEADER.insert(1, "Kuntanumero")
HEADER.insert(HEADER.index("Ehdokkaan mahdollisen tukiryhman nimi") + 1, UNDER)
HEADER[HEADER.index("Puolue") + 1:HEADER.index("Puolue") + 1] = [
    "Ehdolla molemmissa samanaikaisissa vaaleissa", "Aluevaalit 2025", "Kuntavaalit 2025"]
CONTRIB = [*CONTRIBUTION_HEADERS, "Ehdolla molemmissa samanaikaisissa vaaleissa", "Aluevaalit 2025",
           "Kuntavaalit 2025"]


def frow(number, muni, area, first, last, party, income="", under=""):
    r = dict.fromkeys(HEADER, "")
    r.update({"Ehdokasnumero": number, "Kuntanumero": muni, "Vaalipiiri/Kunta": area, "Etunimet": first,
              "Sukunimi": last, "Puolue": party, "Saapumispaiva": "1.6.2025", UNDER: under,
              "Vaalikampanjan rahoitus yhteensa": income, "Vaalikampanjan kulut yhteensa": income,
              "Kuntavaalit 2025": "Valittu"})
    return [r[h] for h in HEADER]


@pytest.fixture
def kv(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()

    def write(role, header, rows):
        (raw / f"{role}_{KV.finance_slug}.csv").write_text(
            q(header) + ";\n" + "".join(q(r) + "\n" for r in rows), encoding="utf-8")

    write("E_EI", HEADER, [frow("0002", "240", "Kemi", "Anna", "Aalto", "VIHR", "500,00")])
    write("E_VI", HEADER, [
        frow("0002", "240", "Kemi", "Anna", "Aalto", "VIHR", "1 200,00"),
        frow("0002", "320", "Kemijärvi", "Olli", "Ojala", "KESK", under="X"),
    ])
    write("RAHOITUSRIVIT_E_EI", CONTRIB, [])
    write("RAHOITUSRIVIT_E_VI", CONTRIB, [
        ["Esimerkki ry", "1234567-8", "", "", "", "2.7", "", "", "900", "Anna", "Aalto", "Kemi", "VIHR",
         "Ei", "", "Valittu"],
    ])
    body = (candidate_line("K", "13", "Kemi", "0002", "Anna", "Aalto", "VIHR", 80, "1", muni="240")
            + candidate_line("K", "13", "Kemijärvi", "0002", "Olli", "Ojala", "KESK", 60, "1", muni="320")
            + candidate_line("K", "13", "Keminmaa", "0003", "Eero", "Esimerkki", "PS", 5, "3", muni="241"))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("kv-2025_teat_maa.csv", body.encode("latin-1"))
    (raw / KV.candidate_zip).write_bytes(buf.getvalue())
    con = db.connect(tmp_path / "kv.sqlite")
    import_election(con, KV, raw, {})
    return con


def test_kv_matches_by_municipality_number(kv):
    rows = kv.execute("SELECT area_code, candidate_key, match_status FROM filing WHERE kind = 'final' "
                      "ORDER BY area_code").fetchall()
    assert [tuple(r) for r in rows] == [
        ("240", "kv-2025:240:0002", "matched"),
        ("320", "kv-2025:320:0002", "matched"),
    ]
    assert kv.execute("SELECT named_donor_threshold_eur FROM election").fetchone()[0] == 800


def test_kv_under_threshold_flag(kv):
    flags = dict(kv.execute("SELECT last_name, under_threshold FROM filing WHERE kind = 'final'"))
    assert flags == {"Aalto": 0, "Ojala": 1}
    assert kv.execute("SELECT income_total FROM filing WHERE last_name = 'Ojala'").fetchone()[0] is None


def test_kv_contribution_linked_by_municipality_name(kv):
    r = kv.execute("SELECT link_status, donor_type, amount FROM contribution").fetchone()
    assert tuple(r) == ("linked", "other", 90000)


def test_district_filter_is_not_a_substring_match(kv):
    res = query.finance(kv, "kv-2025", district="Kemi")
    assert [r["area_name"] for r in res["rows"]] == ["Kemi"]
    assert [r["area_name"] for r in query.finance(kv, "kv-2025", district="320")["rows"]] == ["Kemijärvi"]
    assert [r["area_name"] for r in query.finance(kv, "kv-2025", district="kemij")["rows"]] == ["Kemijärvi"]
    with pytest.raises(query.AreaNotFound, match="ambiguous"):
        query.finance(kv, "kv-2025", district="Kem")
    with pytest.raises(query.AreaNotFound):
        query.finance(kv, "kv-2025", district="Oulu")
