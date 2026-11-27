"""Low-level parsing of the source files.

The finance CSVs are UTF-8, semicolon separated, with every field quoted in
apostrophes (``'a';'b'``). Parsing them with the default double-quote setting
silently produces garbage, so the dialect is fixed here and nowhere else.
"""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Iterator
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

_SPACES = re.compile(r"[\s  ]+")
_THRESHOLD = re.compile(r"\b\d{3,5}\b")


class SourceFormatError(ValueError):
    """The source file does not look like what the importer expects."""


class AmbiguousAmount(SourceFormatError):
    """An amount such as ``'11,500'`` that may use a thousands separator or a decimal comma."""


# 1-3 digits followed by groups of exactly three: '11,500', '1.500', '1,500,000'.
_GROUPED = re.compile(r"^\d{1,3}([.,])\d{3}(\1\d{3})*$")


def read_finance_csv(path: Path) -> tuple[list[str], list[list[str]]]:
    """Return (header, rows) of a finance CSV. Trailing empty header cells are dropped."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh, delimiter=";", quotechar="'")
        try:
            header = next(reader)
        except StopIteration:
            raise SourceFormatError(f"{path.name}: empty file") from None
        while header and header[-1] == "":
            header.pop()
        rows = []
        for lineno, row in enumerate(reader, start=2):
            if not any(cell.strip() for cell in row):
                continue
            while len(row) > len(header) and row[-1] == "":
                row.pop()
            if len(row) != len(header):
                raise SourceFormatError(
                    f"{path.name}:{lineno}: {len(row)} fields, header has {len(header)}"
                )
            rows.append(row)
    if len(header) < 5:
        raise SourceFormatError(f"{path.name}: header has only {len(header)} fields; wrong dialect?")
    return header, rows


def normalise_header(h: str) -> tuple[str, int | None]:
    """Replace the euro threshold in a header with N and return it separately.

    ``'2.3 Ei sisalla yhtaan vahintaan 800 euron ...'`` -> (``'2.3 Ei sisalla yhtaan vahintaan N euron ...'``, 800)
    """
    h = _SPACES.sub(" ", h).strip()
    m = _THRESHOLD.search(h)
    if m and "euro" in h:
        return h[: m.start()] + "N" + h[m.end():], int(m.group())
    return h, None


def text(value: str) -> str | None:
    """Strip a text cell; empty means NULL."""
    v = _SPACES.sub(" ", value).strip()
    return v or None


def cents(value: str) -> int | None:
    """Parse a Finnish-formatted euro amount into integer cents.

    ``'1 500,00'`` -> 150000. Empty cell -> None (unknown, *not* zero).
    ``'11,500'`` or ``'1.500'`` raise AmbiguousAmount: the source has both decimal commas and
    thousands separators, and these shapes cannot be told apart.
    """
    v = _SPACES.sub("", value).replace("€", "")
    if not v:
        return None
    if _GROUPED.match(v):
        raise AmbiguousAmount(f"ambiguous amount: {value!r}")
    if v.count(",") + v.count(".") > 1:
        raise SourceFormatError(f"not an amount: {value!r}")
    v = v.replace(",", ".")
    try:
        d = Decimal(v)
    except InvalidOperation:
        raise SourceFormatError(f"not an amount: {value!r}") from None
    return int((d * 100).quantize(Decimal(1)))


def fi_date(value: str) -> str | None:
    """``'16.6.2025'`` -> ``'2025-06-16'``; empty -> None."""
    v = value.strip()
    if not v:
        return None
    try:
        d, m, y = (int(p) for p in v.split("."))
        return date(y, m, d).isoformat()
    except ValueError:
        raise SourceFormatError(f"not a date: {value!r}") from None


def flag(value: str) -> int:
    """Checkbox cell: 'x'/'X' -> 1, empty -> 0."""
    v = value.strip().lower()
    if v in ("", "-"):
        return 0
    if v == "x":
        return 1
    raise SourceFormatError(f"not a checkbox value: {value!r}")


def name_key(*parts: str | None) -> str:
    """Normalised key for comparing personal names: casefolded, single-spaced, hyphens spaced."""
    s = " ".join(p for p in parts if p)
    s = s.replace("-", " - ")
    return _SPACES.sub(" ", s).strip().casefold()


# --- vaalit.fi candidate files --------------------------------------------

# 1-based field numbers from the vaalit.fi "CSV record description" for the
# candidate file (ehd_maa). Only fields we use are listed.
CAND_FIELDS = {
    "area_code": 2,
    "municipality_code": 3,
    "level": 4,
    "party": 12,
    "number": 15,
    "area_name": 16,
    "first_name": 18,
    "last_name": 19,
    "votes_total": 35,
    "elected": 39,
}

ELECTED_STATUS = {"1": "elected", "2": "reserve", "3": "not_elected", "4": "ineligible"}


def iter_candidate_rows(binary: io.BufferedIOBase, level: str) -> Iterator[dict[str, str]]:
    """Stream nomination-level rows from a vaalit.fi candidate file (ISO-8859-1)."""
    stream = io.TextIOWrapper(binary, encoding="latin-1", newline="")
    need = max(CAND_FIELDS.values())
    for lineno, line in enumerate(stream, start=1):
        fields = line.rstrip("\r\n").split(";")
        if len(fields) < need:
            raise SourceFormatError(f"candidate file line {lineno}: {len(fields)} fields")
        if fields[3].strip() != level:
            continue
        yield {k: fields[i - 1].strip() for k, i in CAND_FIELDS.items()}
