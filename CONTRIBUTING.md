# Contributing to Ortus

Thank you for your interest in contributing! This document covers the practical workflow for submitting changes.

## Prerequisites

- Python 3.10 or later
- Git

No third-party dependencies are required; the project uses the Python standard library only.

## Getting started

```bash
git clone https://github.com/<your-fork>/project-ortus.git
cd project-ortus
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install ruff pytest
```

## Making changes

1. **Fork** the repository and create a branch from `master`:
   ```bash
   git checkout -b feat/my-change
   ```

2. **Write code.** Keep changes focused and minimal.

3. **Add or update tests** under `tests/` for any behaviour you add or fix.

4. **Run lint and tests** before pushing:
   ```bash
   ruff check scripts/ tests/
   pytest
   ```

5. **Add the Apache 2.0 license header** to any new Python file (copy from an existing file in `scripts/`).

6. **Commit** using [Conventional Commits](https://www.conventionalcommits.org/) style:
   ```
   feat: add governance packet validator
   fix: correct sha256 seed alignment
   docs: update architecture reference
   ```

7. **Open a pull request** against `master`. Fill in the PR template describing what changed and why.

## Code style

- Lint is enforced with [ruff](https://docs.astral.sh/ruff/) (default rules).
- Imports must be one per line (E401).
- No third-party dependencies may be added without discussion in an issue first.

## Reporting bugs

Open a GitHub Issue with:
- A concise description of the problem
- Steps to reproduce
- Expected vs. actual output

## License

By contributing you agree that your contributions will be licensed under the [Apache License 2.0](LICENSE).
