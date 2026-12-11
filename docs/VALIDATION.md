# Validation — 11 December 2026

- **20 tests passed** using disposable SQLite storage and explicit synthetic fixtures.
- Coverage includes role denial, registration role tampering, session/CSRF behavior, uploads, exports, server-side price validation and serverless boot.
- A new test confirms a fresh non-demo database creates no default accounts.
- Catalog, editor studio and mobile screenshots were captured from the local app with known synthetic demo data.
- A product-only JSON fixture replaces the committed SQLite databases; runtime account/session/transaction tables are no longer distributed in the current tree. Historical Git commits still contain the prior databases.

Run `python -m unittest discover -s tests -v`. CI uses Python 3.12 and a tested dependency snapshot (`requirements-ci.txt`), with no AI key required. Mocked provider outputs test integration behavior, not model quality.

`DEMO_MODE=true` is an explicit opt-in for public demo passwords. In non-demo mode use the interactive `scripts/create_admin.py` helper. Existing deployments can retain prior default accounts; delete/rotate them before real use. Removing databases in this revision does not revoke accounts or credentials in other deployments or Git history.

Persistent shared database, sessions and object storage are required before supporting real users. The current serverless temporary filesystem is a demonstration fallback. The checkout demonstration is not a verified payment gateway. No production compliance, extraction accuracy or guaranteed availability claim is made.

GitHub CI results must be verified on the PR after upload.
