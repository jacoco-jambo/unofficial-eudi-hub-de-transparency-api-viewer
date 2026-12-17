# eudi-hub-de-transparency-api-viewer

A searchable, daily-updated viewer and CSV export for Germany's public register of EUDI Wallet relying parties, built on the EUDI Hub Transparency API.

> **Unofficial.** This project is not affiliated with the EUDI Hub team or the German government. The register is the source of truth; this is a convenience view of its public data.

**Live site:** `https://<your-username>.github.io/eudi-hub-de-transparency-api-viewer/`

## What it shows

For every registered organization (wallet relying party):

- organization details, entitlements and supervisory authority
- each **intended use** (the data it requests from wallet users, and why)
- the **registration certificate** for each intended use and the organization's **access certificate**, with status and validity dates

The page has free-text search, status filters, a click-to-expand detail view per row, and download links for the CSV and JSON files.

## How it works

```
GitHub Actions (daily)
  └─ fetch_eudi_register.py ── reads ──> api.eudi-hub.gov.de/transparency/v1/wallet-relying-parties
        └─ writes site/data/*.csv, *.json
              └─ deployed with site/index.html to GitHub Pages
```

A browser page can't reliably call the API directly (that depends on the API's CORS settings), so the data is fetched on a schedule and published as static files next to the page. The register itself updates about once a day, so a daily refresh keeps the site in step with it.

## Deploy your own copy

1. Create a **public** GitHub repository and upload the contents of this folder (keep the folder structure; `.github/` is a hidden folder).
2. Go to **Settings → Pages** and set the source to **GitHub Actions**.
3. Go to the **Actions** tab, choose **Refresh register site** and click **Run workflow**.
4. After about a minute the run shows the Pages URL. That is the link to share.

The workflow then runs every day at 10:30 UTC. To change the time, edit the `cron` line in `.github/workflows/refresh.yml`.

## Run locally

Requires Python 3.8+. No packages need to be installed.

```bash
python3 fetch_eudi_register.py --out-dir site/data   # download the register
python3 -m http.server --directory site 8000          # then open http://localhost:8000
```

Opening `index.html` directly from disk won't work, because browsers block the page from loading its data file that way. Serve the folder as shown above.

Script options:

| Option | Meaning |
| --- | --- |
| `--out-dir DIR` | Output folder (default `eudi_output`) |
| `--limit N` | Records per request (default 20) |
| `--separate` | Also write `organizations.csv` and `intended_uses.csv` |
| `--base-url URL` | Use a different API endpoint |

## Output files

| File | Contents |
| --- | --- |
| `register_combined.csv` / `.json` | One row per intended use, with the organization and certificate summary alongside. Organizations without intended uses still get one row. |
| `certificates.csv` | One row per certificate. Registration certificates are decoded (claims, purpose, issue and expiry dates). |
| `register_raw.json` | The unmodified API data, including the encoded certificates. |

Column prefixes in `register_combined.csv`:

- `org_*` — organization-level data (`org_accessCert_*` is its access certificate)
- `use_*` — the intended use (`use_regCert_*` is its registration certificate)

If a use has several registration certificates (for example a revoked one and its replacement), the combined file shows the most relevant one (valid first, then newest) and a `_count` column shows how many exist. All of them are listed in `certificates.csv`.

## Data notes and limitations

- **Declared, not verified.** Most of what organizations state about their purposes is declared by the organization and not verified by the registrar.
- **`publicBody` may be wrong at first.** The API calculates it from the legal form stored in ELSTER.
- **Snapshot only.** The API shows the register's current state, not its history. Revoked and expired certificates are included with their status.
- **Interim API.** The Transparency API is not the ETSI-standardised endpoint, and its responses are not signed. The script only talks to `api.eudi-hub.gov.de` over TLS.
- **Certificates are read, not verified.** The registration certificate payload is decoded for display. Its signature is **not** checked, and access certificate (X.509) contents are not parsed beyond the status and dates the API provides.
- **Freshness.** The page shows both the register's snapshot time and when this site was last rebuilt. Changes in the register can take up to a day to appear in the API, plus up to a day more here.

## Troubleshooting

- **The site stopped updating.** GitHub pauses scheduled workflows in public repositories after 60 days without repository activity. Re-enable the workflow in the **Actions** tab, or run it manually.
- **A refresh failed.** If the API is unavailable, the workflow fails and the previously deployed site stays online. Check the run log in the **Actions** tab.
- **"Could not load data" on the page.** The data file is missing (the workflow hasn't run yet) or you opened the file directly from disk. See *Run locally*.

## Source

Data: EUDI Hub Transparency API, `https://api.eudi-hub.gov.de/transparency` (documentation: `https://eudi-hub.gov.de/api/docs`). No account or API key is needed.
