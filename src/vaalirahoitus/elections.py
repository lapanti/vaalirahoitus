"""Registry of supported elections and where their source files live."""

from __future__ import annotations

from dataclasses import dataclass

FINANCE_BASE = "https://www.vaalirahoitusvalvonta.fi"
FINANCE_INDEX = (
    FINANCE_BASE
    + "/en/frontpage/electioncampaignfunding/searchelectionfundingdisclosures/Exploredatasets.html"
)
CANDIDATE_BASE = "https://tulospalvelu.vaalit.fi"

# robots.txt of vaalirahoitusvalvonta.fi asks for Crawl-delay: 5.
FINANCE_DELAY_S = 5.0
CANDIDATE_DELAY_S = 1.0


@dataclass(frozen=True)
class Election:
    code: str  # CLI code, e.g. "ek-2023"
    name: str
    finance_slug: str  # folder/file stem on vaalirahoitusvalvonta.fi
    result_code: str  # folder on tulospalvelu.vaalit.fi, e.g. "EKV-2023"
    # Area level at which candidates are nominated, as the fourth field of the
    # vaalit.fi candidate file: V = electoral district, K = municipality,
    # R = wellbeing services county, M = whole country.
    nomination_level: str
    # How a filing's area is identified: "district" (by name), "municipality"
    # (by the Kuntanumero column), "country" (single nationwide area).
    area_kind: str
    # Report files expected on the finance site. KV 2025 has no E_JI.
    finance_files: tuple[str, ...]

    @property
    def candidate_zip(self) -> str:
        return f"{self.result_code.lower()}_ehd_maa.csv.zip"

    @property
    def candidate_url(self) -> str:
        return f"{CANDIDATE_BASE}/{self.result_code}/{self.candidate_zip}"


_ALL_FILES = ("E_EI", "E_VI", "E_JI", "RAHOITUSRIVIT_E_EI", "RAHOITUSRIVIT_E_VI")
_NO_JI = ("E_EI", "E_VI", "RAHOITUSRIVIT_E_EI", "RAHOITUSRIVIT_E_VI")

ELECTIONS: dict[str, Election] = {
    e.code: e
    for e in (
        Election("ek-2023", "Eduskuntavaalit 2023", "eduskuntavaalit2023", "EKV-2023", "V", "district", _ALL_FILES),
        Election("ep-2024", "Europarlamenttivaalit 2024", "europarlamenttivaalit2024", "EPV-2024", "M", "country", _ALL_FILES),
        Election("kv-2025", "Kuntavaalit 2025", "kuntavaalit2025", "KV-2025", "K", "municipality", _NO_JI),
        Election("av-2025", "Aluevaalit 2025", "aluevaalit2025", "AV-2025", "R", "district", _ALL_FILES),
    )
}

COUNTRY_AREA_CODE = "FI"
COUNTRY_AREA_NAME = "Koko maa"


def get(code: str) -> Election:
    try:
        return ELECTIONS[code]
    except KeyError:
        raise SystemExit(f"unknown election {code!r}; choose from {', '.join(ELECTIONS)}") from None
