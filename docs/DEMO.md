# Two-minute review

Hosted entry: https://product-management-ochre-eight.vercel.app (may be an older revision).

Use a new local database with `DEMO_MODE=true`.

1. Browse the synthetic catalog; inspect a product and export its PDF.
2. Sign in as `editor` / `Editor@12345` and open AI Studio.
3. Choose a text brief such as `Wireless headphones, black, Bluetooth, over-ear` or upload a non-sensitive product image.
4. Generate, inspect the extraction source, edit the draft, save and confirm it appears in the catalog. Export CSV or JSON.

Without an AI provider key, expect a local draft requiring review. Product prices/specifications are examples, not verified commerce data.

Local admin demonstration: `admin` / `Admin@12345`. Demo accounts are off by default; never use them with real customers. Existing deployed databases may retain old default accounts even after demo mode is disabled: delete/rotate those accounts separately before production use.

No demo credential is promised for an existing public deployment. Serverless temporary storage is disposable. The older duplicate code tree is not the entrypoint.
