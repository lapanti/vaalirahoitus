# vaalirahoitus

Imports Finnish election candidates' campaign-finance disclosures (*vaalirahoitusilmoitukset*) into a local
SQLite database. Each filing is linked to the official candidate list, and the package includes a small CLI
for querying and exporting the data.

The point is to make the public registry easy to analyse honestly: who raised and spent how much, from which
kinds of sources, without turning a missing filing into a zero or two people with the same name into one.
The repository holds code only. The data is downloaded from the public sources when you run it.

Supported elections:

| code      | election                        | candidates | final filings | named-donor threshold |
|-----------|---------------------------------|-----------:|--------------:|----------------------:|
| `ek-2023` | Eduskuntavaalit 2023            |      2 424 |           273 |               1 500 € |
| `ep-2024` | Europarlamenttivaalit 2024      |        232 |            29 |               1 500 € |
| `kv-2025` | Kuntavaalit 2025                |     29 950 |        16 388 |                 800 € |
| `av-2025` | Aluevaalit 2025                 |     10 097 |         5 209 |               1 500 € |

Counts are from the source files as published in November 2026. The threshold comes from each file's own
column headers and is stored in `election.named_donor_threshold_eur`.

## Install and run

Requires Python 3.11+ and no third-party packages at runtime. [uv](https://docs.astral.sh/uv/) is the
easiest way to run it; plain `pip` works too.

```bash
git clone https://github.com/lapanti/vaalirahoitus.git
cd vaalirahoitus
uv sync                      # or: python -m venv .venv && .venv/bin/pip install -e .
uv run vaalirahoitus import --election all
uv run vaalirahoitus finance --election ek-2023 --district Uudenmaan --party VIHR --sort total
uv run vaalirahoitus report --election all
uv run vaalirahoitus export --election kv-2025 --format csv --table current --out kv-2025.csv
```

`import` downloads whatever is missing into `data/raw/<election>/` and writes `data/vaalirahoitus.sqlite`. Use
`--offline` to work only from files already downloaded, and `--refresh` to fetch everything again. Running
an import again replaces that election's rows, so repeated runs give the same result. A full download of all
four elections is about 110 MB, and the database about 17 MB. The first import of all four takes a minute or
two, most of it the polite 5 s pause between requests.

The SQLite file can be opened directly with any SQLite client:

```bash
sqlite3 data/vaalirahoitus.sqlite "
  SELECT party, count(*) AS filings, sum(income_total) / 100 AS income_eur
  FROM filing_current WHERE election = 'ek-2023' AND kind = 'final'
  GROUP BY party ORDER BY income_eur DESC"
```

### Commands

- `import --election CODE[,CODE…]|all [--offline] [--refresh] [--list-unmatched]` imports the files and prints
  the quality report.
- `report --election … [--json]` prints the match rate, contribution link rate, coverage and consistency for
  each election, and lists the unmatched filings.
- `finance --election CODE [--district X] [--party P] [--candidate NAME] [--kind current|final|advance]
  [--sort total|expenses|own|votes|name] [--limit N] [--json]` lists filings with their totals and top named
  donors, then the totals and top donors for the whole selection. `--district` accepts the area number or
  part of its name. For kv-2025 the area is the municipality.
- `export --election CODE --format csv --table current|filings|contributions|candidates|followups [--out F]`
  writes CSV for use in other tools.

## Sources

The importer uses bulk files only and makes no per-candidate page requests.

- **Disclosures:** the open-data CSV files that the National Audit Office of Finland (VTV) publishes at
  [vaalirahoitusvalvonta.fi → Explore datasets](https://www.vaalirahoitusvalvonta.fi/en/frontpage/electioncampaignfunding/searchelectionfundingdisclosures/Exploredatasets.html).
  Each election has these files:
  - `E_EI`: advance filings (*ennakkoilmoitus*).
  - `E_VI`: final filings (*vaalirahoitusilmoitus*).
  - `E_JI`: follow-up loan reports (*jälki-ilmoitus*). There is none for kv-2025.
  - `RAHOITUSRIVIT_E_EI` and `RAHOITUSRIVIT_E_VI`: the named contribution and loan lines for each filing.

  The file links are read from the index page on every download, and their `?dl=` version stamps are
  recorded. The importer waits 5 s between requests, as the site's `robots.txt` asks.
- **Candidates:** the candidate files (`*_ehd_maa.csv.zip`) from the Ministry of Justice election results
  service, [tulospalvelu.vaalit.fi](https://tulospalvelu.vaalit.fi/). The fields are described in each
  election's `ohje/` folder.

The `source_file` table records the URL, version stamp, SHA-256, size and row count of every file used.

## Data model

All money is stored as integer **cents**. An empty source cell is stored as `NULL`, never as 0.

- `candidate` holds the official candidate list, using only the rows at nomination level. Its stable key is
  `candidate_key = election:area_code:candidate_number`, for example `ek-2023:02:0062`. The area code
  depends on the election:
  - electoral district number for EK;
  - wellbeing services county number for AV;
  - municipality number for KV;
  - `FI` for EP.

  The table also carries the vote total and elected status from the same file.
- `filing` holds one row per advance or final filing; `kind` is `advance` or `final`. It has the published
  totals:
  - expenses, total and by category;
  - income total, own funds (2.1) and loans (2.2);
  - support from private persons (2.3), companies (2.4), the party (2.5), party associations (2.6) and
    other sources (2.7);
  - intermediated support (2.8).

  It also has the "no single contribution above the threshold" checkboxes, the free-text notes as published,
  the support group's name, and the dates received and modified.
  - The source has no separate amount for money from the support group, so the table stores only the
    group's name.
  - `match_status` is one of:
    - `matched`: the number and area exist in the candidate list and the surname agrees;
    - `name_conflict`: the number exists but the surname differs;
    - `no_candidate`: the number does not exist.

    Only `matched` filings get a `candidate_key`. Nothing is matched on name alone.
- `filing_current` is a view that gives, for each candidate, the final filing if there is one and otherwise
  the advance filing. Use it for totals.
- `contribution` holds each named contribution or loan line.
  - `donor_type` comes from the form section:
    - person (2.3);
    - company (2.4);
    - party (2.5);
    - party_association (2.6);
    - other (2.7);
    - intermediated (2.8);
    - loan (2.2).
  - `finance` merges organisations across recipients by business id. It never merges private persons
    across recipients, because sharing a name does not make two donors the same person.
  - The source files give no candidate number for contributions. They are linked to a filing of the same
    kind by recipient name, area and party. When two filings share all of these, the line is left
    `ambiguous` and is not attributed. Organisation names are sometimes truncated with `...` in the source.
    Use `donor_business_id` (y-tunnus) to group them.
- `amount_issue` lists amounts whose format cannot be read unambiguously. An example is `'11,500'`: the
  source mixes decimal commas with thousands separators, so this could be 11.50 € or 11 500 €. Such cells
  are stored as `NULL` in their table, and the raw text is kept here. ek-2023 has 5 of them; the other
  elections have none.
- `followup_item` holds the follow-up loan reports in long form, one published item per row. It is kept out
  of all totals.

Current match rates: **100 %** of advance and final filings match a candidate in all four elections.
Contribution lines link at 100 % for ek-2023, ep-2024 and kv-2025, and at 99.9 % for av-2025. The unlinked
av-2025 lines are one advance and one final line, both going to two different candidates with the same name
in the same county and party. Run `vaalirahoitus report --election all` to see the current figures.

## Analytical honesty

- **Most candidates never file.** Only candidates who are elected or become deputies (*varajäsen*,
  *varavaltuutettu*) must file a final disclosure. Everyone else files only voluntarily. In ek-2023, 273
  of 2 424 candidates filed. A candidate missing from this data is **not** a candidate who spent or raised
  nothing. `finance` therefore never fills in zero for a missing filing.
- **Advance and final filings are different things.** An advance filing is made before election day and
  covers only part of the campaign. Totals should use `filing_current`, which takes the final filing when
  one exists, or `--kind final`. Never add advance and final together.
- **Joint kv-2025 and av-2025 filings appear twice.** A candidate who ran in both 2025 elections filed one
  combined disclosure. That same disclosure appears in both elections' files: 4 851 final filings, marked
  `in_both_elections = 'Kyllä'`. Never add kv-2025 and av-2025 totals together.
- **An empty cell is not zero.** Some filers leave the income total or individual sections blank. These
  stay `NULL`. `finance` reports how many filings in a selection lack an income total.
- **Under-threshold filings in kv-2025.** These filings tick "my funding did not exceed 800 €"
  (`under_threshold = 1`) and usually leave the breakdown blank.
- **Some amounts are unreadable.** Amounts whose format is ambiguous are stored as `NULL` and listed in
  `amount_issue`; see `vaalirahoitus report`.
- **Sections do not always add up.** In some filings the published sections 2.1–2.8 differ from the
  published income total. The report prints that share; the data is not corrected.
- **Named donors are only the ones the law requires, plus whatever filers add voluntarily.** Contributions
  below the threshold are only in the section totals. For the supported elections the thresholds are
  1 500 € (EK, EP, AV) and 800 € (KV), as printed in each file's own column headers. Later elections may
  use different thresholds; the importer reads them from the headers rather than assuming them. Some filers
  name donors below the threshold voluntarily, and the source publishes those names too.
- **The data is self-reported.** It is what the candidates filed. VTV supervises the filings but does not
  audit every figure.

## Updating the data

VTV updates the CSV files as late and corrected filings arrive, and records the change in each link's `?dl=`
version stamp.

```bash
uv run vaalirahoitus import --election all --refresh   # fetch every file again, then re-import
uv run vaalirahoitus report --election all             # check match and link rates after the update
```

Without `--refresh`, `import` downloads only files that are missing locally and does not look for newer
versions.

Each import replaces the election's rows, so the database always reflects the files on disk. `source_file`
shows which version of each file was used.

To add an election, add it to `src/vaalirahoitus/elections.py`. If its files have columns the importer does
not know, the import stops with `unknown column`. Add the column to the mapping in `db.py` deliberately; the
importer never skips columns silently.

## Data, privacy and terms of use

### What the sources allow

- **Disclosures (VTV).** The filings are public by law: the Act on Candidate Election Funding (*laki
  ehdokkaan vaalirahoituksesta*, 273/2009) requires VTV to publish them in its online service. VTV offers
  the CSV files for anyone to download, but on 3 December 2026 neither the dataset page nor the rest of
  vaalirahoitusvalvonta.fi stated an explicit licence or terms of reuse. Check the dataset page before
  republishing the data; if VTV publishes terms, they take precedence over anything said here.
- **Candidate files (Ministry of Justice).** Likewise public, and published for download without explicit
  licence terms at the time of writing.
- **Retention.** VTV keeps the advance filings of candidates who were neither elected nor appointed
  deputies for only 30 days after the results are confirmed, and then removes them from the CSV files too.
  A database built earlier still holds them. Rebuild with `import --refresh` before you publish anything,
  and do not redistribute old snapshots.

### Personal data

The data names private persons: candidates, and donors who gave at least the threshold amount (or whom a
filer chose to name). It is personal data under the GDPR whatever its licence, and anyone who republishes
it is responsible for doing so lawfully.

This project stores only what the sources publish. It derives nothing about private persons: it does not try
to identify donors beyond the published name and municipality, it never merges two private donors with the
same name, and it does not join them with other data. If you build on this data, please treat donors who are
private persons with the same care.

The repository itself contains no real disclosure data. The test fixtures are synthetic, and `data/` is
excluded from version control.

### Licences

- **Code:** GNU Affero General Public License v3.0 only. See [LICENSE](LICENSE).
- **Derived data** (the database and exports that this code produces): to the extent this project holds
  rights in them, they are licensed under [Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/)
  (CC BY 4.0). See [LICENSE-DATA](LICENSE-DATA). The licence covers this project's own contribution only:
  the structure, the matching and the linking. It grants no rights over the source data beyond what the
  sources themselves allow. Please attribute: "Source: National Audit Office of Finland,
  vaalirahoitusvalvonta.fi; Ministry of Justice, vaalit.fi; processed with vaalirahoitus".

## Development

```bash
uv sync
uv run pytest --cov          # fails below 80 % line coverage
uv run ruff check src tests
```

The tests run on a small synthetic fixture election (`tests/conftest.py`) written in the same formats as the
real files. Every name and number in it is made up. They make no network calls: the download step runs
against a fake HTTP layer.

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md). The short version: keep the
"no guessing" rules above, add a test with synthetic data for every change, and keep runtime dependencies
at zero.
