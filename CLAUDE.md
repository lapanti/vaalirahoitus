# Repo conventions

Python package plus CLI that imports Finnish candidates' campaign-finance disclosures into SQLite. Read the
README first; its "Analytical honesty" section is binding for any feature that reports totals.

## Layout

- `src/vaalirahoitus/elections.py` is the registry of elections: source slugs, nomination level and area kind.
  A new election goes here first.
- `parse.py` holds the CSV dialect, amount, date and name parsing, and the candidate-file field numbers.
- `db.py` holds the schema, plus the mapping from source column headers to database columns.
- `importer.py` loads one election inside a transaction and runs its sanity checks.
- `report.py` computes the match, link, coverage and consistency rates.
- `query.py` and `cli.py` are the read side.
- `tests/conftest.py` builds the synthetic fixture election. Every name and number in it is made up.

## Rules

- **No guessing.** A filing gets a `candidate_key` only when the area and candidate number match and the
  surname agrees. A contribution is linked only when exactly one filing fits. Anything else is stored with a
  status and reported, never resolved heuristically.
- **An empty cell is `NULL`, not 0.** Money is integer cents.
- **Unknown source columns and unknown areas are errors.** Extend the mapping deliberately; don't skip them.
- **Fail loudly on empty imports.** `Importer.check()` must keep asserting that the totals are non-empty. A
  wrong CSV dialect (the files quote with apostrophes) silently blanks every row otherwise.
- **Be polite to the sources.** Download bulk files only, at 5 s between requests on vaalirahoitusvalvonta.fi
  (its robots.txt asks for this), and never scrape per-candidate pages.
- Store only what the sources publish. Derive nothing about private persons (donors).
- Never commit `data/`, raw downloads or the database.
- Keep it deterministic: the stdlib only at runtime, stable sort orders, and re-imports that replace rows.

## Workflow

- `uv run pytest` and `uv run ruff check src tests` must pass before every commit.
- Use Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`). Work on feature branches with
  pull requests to `main`.
- Code, comments and docs are in English. Finnish appears only where it quotes the source.
- Keep the repo standalone: refer to no other local projects or machine paths.
