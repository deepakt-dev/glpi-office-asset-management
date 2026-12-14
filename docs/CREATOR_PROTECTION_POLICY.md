# Creator Attribution Protection & GitHub Governance Policy

## Protected Files
- `app_metadata/creator_credits.json` — Canonical read-only source of official creator names and emails.
- `app/core/credits.py` — Read-only metadata loader (no database or UI edit path).
- `app/ui/settings/settings_view.py` — Renders read-only **About Application** card in **Settings**.
- `tests/test_creator_credits_protection.py` — Automated regression tests verifying exact creator count, names, emails, no phone numbers, no dashboard credits, and preservation across schema upgrades and portable packaging.
- `.github/CODEOWNERS` — Enforces owner review on protected metadata, About UI, tests, and CODEOWNERS itself.

## Honest Limitation & Required GitHub Settings
Automated tests and local metadata files detect accidental changes during builds/CI, **but tests alone cannot prevent someone with direct repository write/push access from modifying files or disabling tests.**
Actual enforcement on GitHub requires the repository owner to configure **Branch Protection Rules** (Settings → Branches → Branch protection rules) for `main` and release branches (`feature/search-and-categories` / release branch):

1. **Require a pull request before merging** (minimum `1` approval).
2. **Require review from Code Owners** (`CODEOWNERS` enforced).
3. **Require status checks to pass before merging** (include pytest suite running `tests/test_creator_credits_protection.py`).
4. **Do not allow bypassing the above settings** (enable "Include administrators" / restrict force-pushes & direct pushes).
5. Ensure `@deepakt-dev` in `.github/CODEOWNERS` matches the actual GitHub username(s) with repository Admin/Maintain review rights.
