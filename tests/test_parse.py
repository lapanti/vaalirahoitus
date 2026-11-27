import pytest

from vaalirahoitus import parse
from vaalirahoitus.parse import SourceFormatError


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1 500,00", 150000),
        ("1500", 150000),
        ("9 626,06", 962606),
        ("1 000,5", 100050),
        ("0,00", 0),
        ("", None),
        ("  ", None),
    ],
)
def test_cents(raw, expected):
    assert parse.cents(raw) == expected


@pytest.mark.parametrize("raw", ["11,500", "1.500", "65,000", "1,500,000"])
def test_cents_ambiguous_grouping(raw):
    with pytest.raises(parse.AmbiguousAmount):
        parse.cents(raw)


def test_cents_three_decimals_is_not_grouping():
    assert parse.cents("54408,424") == 5440842
    with pytest.raises(SourceFormatError):
        parse.cents("1.500,00")


def test_cents_rejects_text():
    with pytest.raises(SourceFormatError):
        parse.cents("noin tuhat")


def test_fi_date():
    assert parse.fi_date("16.6.2025") == "2025-06-16"
    assert parse.fi_date("") is None
    with pytest.raises(SourceFormatError):
        parse.fi_date("2025-06-16")


def test_flag():
    assert parse.flag("X") == 1
    assert parse.flag("x") == 1
    assert parse.flag("") == 0
    with pytest.raises(SourceFormatError):
        parse.flag("kyllä")


def test_normalise_header_extracts_threshold():
    h = '2.3 Ei sisalla yhtaan vahintaan 800 euron tukisuoritusta yksityishenkilolta ("x")'
    norm, t = parse.normalise_header(h)
    assert t == 800
    assert "vahintaan N euron" in norm
    assert parse.normalise_header("Aluevaalit 2025") == ("Aluevaalit 2025", None)


def test_read_finance_csv_apostrophe_dialect(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("'a';'b';'c';'d';'e';\n'1';'semi;colon';'x';'';''\n\n'2';'';'y';'';''\n", encoding="utf-8")
    header, rows = parse.read_finance_csv(p)
    assert header == ["a", "b", "c", "d", "e"]
    assert rows == [["1", "semi;colon", "x", "", ""], ["2", "", "y", "", ""]]


def test_read_finance_csv_rejects_wrong_dialect(tmp_path):
    # double-quoted file read with the apostrophe dialect collapses into too few columns
    p = tmp_path / "x.csv"
    p.write_text('"a","b","c","d","e"\n"1","2","3","4","5"\n', encoding="utf-8")
    with pytest.raises(SourceFormatError):
        parse.read_finance_csv(p)


def test_read_finance_csv_rejects_ragged_rows(tmp_path):
    p = tmp_path / "x.csv"
    p.write_text("'a';'b';'c';'d';'e'\n'1';'2'\n", encoding="utf-8")
    with pytest.raises(SourceFormatError):
        parse.read_finance_csv(p)


def test_name_key():
    assert parse.name_key("Tero ", " Leponiemi") == parse.name_key("tero", "LEPONIEMI")
    assert parse.name_key("Keto-Huovinen") == parse.name_key("Keto - Huovinen")


def test_finance_links_reads_index_page():
    from vaalirahoitus.download import finance_links
    from vaalirahoitus.elections import ELECTIONS

    base = "/fi/index/vaalirahoitus/haetietoavaalirahoitusilmoituksista/tutkitietoaineistoja"
    html = (
        f'<a href="{base}/kuntavaalit2025/E_VI_kuntavaalit2025.csv?dl=20260422_072427">x</a>'
        f'<a href="{base}/kuntavaalit2025/RAHOITUSRIVIT_E_VI_kuntavaalit2025.csv?dl=20260422_072427">y</a>'
        f'<a href="{base}/aluevaalit2025/E_VI_aluevaalit2025.csv?dl=1">other election</a>'
    )
    links = finance_links(html, ELECTIONS["kv-2025"])
    assert set(links) == {"E_VI", "RAHOITUSRIVIT_E_VI"}
    url, stamp = links["E_VI"]
    assert url.startswith("https://www.vaalirahoitusvalvonta.fi/fi/") and stamp == "20260422_072427"
