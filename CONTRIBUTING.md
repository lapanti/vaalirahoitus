# Contributing

Thanks for helping. Bug reports, new elections, better checks and documentation fixes are all welcome.

## Reporting a problem

Open an issue with:

- the command you ran, and its output;
- the election code, and the `version_stamp` of the source file involved (from the `source_file` table or
  `data/raw/<election>/manifest.json`).

If the problem is in the source data itself, such as a filing that looks wrong, report it to the National
Audit Office (VTV) instead. This project publishes what the sources publish and does not correct it.

Do not paste personal data about private donors into issues. A row number in the source file is enough.

## Making a change

1. Fork the repository and create a branch, for example `fix/kv-area-names`.
2. Set up: `uv sync`.
3. Make the change and add a test for it. Tests use the synthetic fixture in `tests/conftest.py`; never add
   real names or real disclosure rows to the tests.
4. Check:

   ```bash
   uv run pytest --cov          # must pass, with line coverage at 80 % or more
   uv run ruff check src tests
   ```

5. Commit with [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`,
   `test:`, `chore:`), and open a pull request against `main`.

## Rules the code follows

These are the project's design rules. A pull request that breaks one needs a very good reason.

- **No guessing.** A filing is matched to a candidate only when the area and candidate number match and the
  surname agrees. A contribution is linked only when exactly one filing fits. Anything else is stored with a
  status and reported.
- **An empty cell is `NULL`, not 0.** Money is integer cents.
- **Unknown columns and unknown areas are errors.** Extend the mapping in `db.py` deliberately.
- **Fail loudly.** `Importer.check()` asserts that an import is not empty. A wrong CSV dialect would
  otherwise blank every row silently.
- **Be polite to the sources.** Bulk files only, 5 s between requests on vaalirahoitusvalvonta.fi as its
  `robots.txt` asks, and no scraping of per-candidate pages.
- **Store only what the sources publish.** Derive nothing about private persons, and never merge two
  private donors because their names match.
- **Never commit data.** `data/`, raw downloads and databases stay out of the repository.
- **Standard library only at runtime.** Development tools (pytest, ruff) are fine.

Code, comments and docs are in English. Finnish appears where it quotes the source, for example column
headers and legal terms.

## Licence

By contributing, you agree that your code is licensed under the AGPL-3.0 (see `LICENSE`) and that any data
you contribute is licensed under CC BY 4.0 (see `LICENSE-DATA`).
