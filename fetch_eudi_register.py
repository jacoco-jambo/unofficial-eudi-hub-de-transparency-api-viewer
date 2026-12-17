#!/usr/bin/env python3
"""Download the full EUDI Hub Transparency register and save it as CSV.

Uses only the Python standard library, so nothing needs to be installed.

Outputs (in --out-dir, default ./eudi_output):
  register_combined.csv  one row per intended use, with the organization's data
                         and the matching certificates alongside
                         (organizations without intended uses get one row too)
  register_combined.json the same rows as JSON plus syncedAt/fetchedAt (used by the web page)
  certificates.csv       one row per certificate; registration certificates are
                         decoded (claims, purpose, validity) - signature NOT verified
  register_raw.json      the unmodified API data, including the encoded certificates
  organizations.csv, intended_uses.csv   only with --separate

Column prefixes in register_combined.csv:
  org_*          organization-level data (org_accessCert_* = its access certificate)
  use_*          the intended use (data request); use_regCert_* = its registration certificate
"""
import argparse
import base64
import csv
import json
import socket
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE_URL = "https://api.eudi-hub.gov.de/transparency/v1/wallet-relying-parties"
RETRY_STATUS = {429, 500, 502, 503, 504}


# --------------------------------------------------------------------------
# Fetching
# --------------------------------------------------------------------------
def fetch_json(url, retries=4, timeout=30):
    """GET a URL and return parsed JSON, retrying on transient failures."""
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            if e.code in RETRY_STATUS and attempt < retries:
                wait = 2 ** attempt
                print(f"  HTTP {e.code}, retrying in {wait}s...", file=sys.stderr)
                time.sleep(wait)
                continue
            body = e.read().decode("utf-8", "replace")[:300]
            raise SystemExit(f"HTTP {e.code} from {url}\n{body}")
        except (urllib.error.URLError, socket.timeout) as e:
            if attempt < retries:
                wait = 2 ** attempt
                print(f"  Network error ({e}), retrying in {wait}s...", file=sys.stderr)
                time.sleep(wait)
                continue
            raise SystemExit(f"Could not reach {url}: {e}")


def fetch_all(base_url, limit):
    """Follow offset pagination until every record has been read."""
    items, snapshots, offset, total = [], set(), 0, None
    while True:
        page = fetch_json(f"{base_url}?limit={limit}&offset={offset}")
        data = page["data"]
        total = page["pagination"]["total"]
        snapshots.add(page["snapshot"]["syncedAt"])
        items.extend(data)
        offset += len(data)
        print(f"  fetched {len(items)}/{total}")
        if not data or offset >= total:
            break

    # The register updates daily; a change mid-download could skew paging.
    if len(snapshots) > 1:
        print("WARNING: the register was updated while downloading "
              f"({sorted(snapshots)}). Re-run for a consistent copy.", file=sys.stderr)

    unique = {item["id"]: item for item in items}  # drop duplicates from shifted pages
    if len(unique) != total:
        print(f"WARNING: expected {total} records, got {len(unique)}.", file=sys.stderr)
    return list(unique.values()), sorted(snapshots)[-1]


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def join(values, sep=" | "):
    return sep.join(str(v) for v in (values or []) if v is not None)


def add_localized(row, prefix, entries):
    """[{lang, value}, ...] -> columns prefix_en, prefix_de, ..."""
    for entry in entries or []:
        key = f"{prefix}_{entry.get('lang', 'und')}"
        row[key] = f"{row[key]} | {entry['value']}" if key in row else entry["value"]


def last_segment(uri):
    return uri.rstrip("/").rsplit("/", 1)[-1] if uri else ""


def as_json(value):
    return json.dumps(value, ensure_ascii=False) if value else ""


def meta_values(meta):
    """Flatten a credential's meta object (vctValues, doctype_value, ...) to a list."""
    out = []
    for v in (meta or {}).values():
        out.extend(v if isinstance(v, list) else [v])
    return out


def claim_paths(credentials):
    """Readable claim list, e.g. 'given_name | family_name'. Handles 'claims' and 'claim'."""
    paths = []
    for c in credentials or []:
        for claim in c.get("claims") or c.get("claim") or []:
            paths.append("/".join(str(p) for p in claim.get("path", [])))
    return join(paths)


def iso_from_epoch(ts):
    try:
        return datetime.fromtimestamp(int(ts), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OSError):
        return ""


# --------------------------------------------------------------------------
# Organizations and intended uses
# --------------------------------------------------------------------------
def organization_row(org):
    contact = org.get("contact") or {}
    sup = org.get("supervisoryAuthority") or {}
    row = {
        "id": org["id"],
        "displayName": org.get("displayName"),
        "legalNames": join(org.get("legalNames")),
        "country": org.get("country"),
        "status": org.get("status"),
        "isPublicSectorBody": org.get("isPublicSectorBody"),
        "infoUris": join(org.get("infoUris")),
        "supportUris": join(contact.get("supportUris")),
        "emails": join(contact.get("emails")),
        "phones": join(contact.get("phones")),
        "entitlements": join(last_segment(e) for e in org.get("entitlements") or []),
        "supervisoryAuthority_name": join(sup.get("legalNames")),
        "supervisoryAuthority_country": sup.get("country"),
        "supervisoryAuthority_email": sup.get("email"),
        "supervisoryAuthority_phone": sup.get("phone"),
        "supervisoryAuthority_uri": sup.get("uri"),
        "intendedUses_count": len(org.get("intendedUses") or []),
        "providedAttestations_count": len(org.get("providedAttestations") or []),
        "certificates_count": len(org.get("certificates") or []),
    }
    # One column per identifier type, e.g. identifier_Handelsregisternummer
    for ident in org.get("identifiers") or []:
        key = "identifier_" + last_segment(ident.get("typeUri"))
        row[key] = f"{row[key]} | {ident['value']}" if key in row else ident["value"]
    add_localized(row, "serviceDescription", org.get("serviceDescriptions"))
    # Schema of provided attestations is not known yet, so keep them as JSON text.
    row["providedAttestations_json"] = as_json(org.get("providedAttestations"))
    return row


def intended_use_row(use):
    creds = use.get("requestedCredentials") or []
    row = {
        "intendedUseId": use.get("intendedUseId"),
        "status": use.get("status"),
        "privacyPolicy": use.get("privacyPolicy"),
        "createdAt": use.get("createdAt"),
        "revocationDate": use.get("revocationDate"),
        "credential_formats": join(c.get("format") for c in creds),
        "credential_types": join(v for c in creds for v in meta_values(c.get("meta"))),
        "claims": claim_paths(creds),
    }
    add_localized(row, "purpose", use.get("purpose"))
    return row


# --------------------------------------------------------------------------
# Certificates
# --------------------------------------------------------------------------
def decode_jwt_payload(token):
    """Read the payload of a JWT. This does NOT verify the signature."""
    try:
        part = token.split(".")[1]
        part += "=" * (-len(part) % 4)
        return json.loads(base64.urlsafe_b64decode(part))
    except (IndexError, ValueError):
        return {}


def certificate_row(org, cert):
    body = cert.get("certificate") or {}
    row = {
        "org_id": org["id"],
        "org_displayName": org.get("displayName"),
        "certificateType": cert.get("certificateType"),
        "status": cert.get("status"),
        "validFrom": cert.get("validFrom"),
        "validUntil": cert.get("validUntil"),
        "intendedUseId": cert.get("intendedUseId"),
        "tokenId": cert.get("tokenId"),
        "mediaType": body.get("mediaType"),
    }
    if body.get("mediaType") == "application/jose":  # registration certificate (JWT)
        p = decode_jwt_payload(body.get("encoded", ""))
        creds = p.get("credentials") or []
        status_list = (p.get("status") or {}).get("status_list") or {}
        row.update({
            "rc_name": p.get("name"),
            "rc_subject": p.get("sub"),
            "rc_issuedAt": iso_from_epoch(p.get("iat")),
            "rc_expires": iso_from_epoch(p.get("exp")),
            "rc_entitlements": join(last_segment(e) for e in p.get("entitlements") or []),
            "rc_credential_formats": join(c.get("format") for c in creds),
            "rc_credential_types": join(v for c in creds for v in meta_values(c.get("meta"))),
            "rc_claims": claim_paths(creds),
            "rc_privacyPolicy": p.get("privacy_policy"),
            "rc_statusListUri": status_list.get("uri"),
            "rc_statusListIdx": status_list.get("idx"),
        })
        add_localized(row, "rc_purpose", p.get("purpose"))
    return row


def pick_current(certs):
    """Prefer a valid certificate, then the most recently issued one."""
    if not certs:
        return None
    return max(certs, key=lambda c: (c.get("status") == "valid", c.get("validFrom") or ""))


def cert_summary(prefix, certs):
    c = pick_current(certs) or {}
    return {
        f"{prefix}_count": len(certs),
        f"{prefix}_status": c.get("status"),
        f"{prefix}_validFrom": c.get("validFrom"),
        f"{prefix}_validUntil": c.get("validUntil"),
        f"{prefix}_tokenId": c.get("tokenId"),
    }


def combined_rows(org):
    """One row per intended use; organizations without any get a single row."""
    certs = org.get("certificates") or []
    org_cols = {f"org_{k}": v for k, v in organization_row(org).items()}
    access = [c for c in certs if c.get("certificateType") == "access_certificate"]
    org_cols.update(cert_summary("org_accessCert", access))

    for use in org.get("intendedUses") or [{}]:
        regs = [c for c in certs
                if c.get("certificateType") == "registration_certificate"
                and use.get("intendedUseId")
                and c.get("intendedUseId") == use["intendedUseId"]]
        row = dict(org_cols)
        row.update({f"use_{k}": v for k, v in intended_use_row(use).items()})
        row.update(cert_summary("use_regCert", regs))
        yield row


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------
def write_csv(path, rows):
    """Write dict rows; columns are the union of all keys, in first-seen order."""
    fieldnames = list(dict.fromkeys(k for row in rows for k in row))
    # utf-8-sig so Excel on Mac/Windows shows umlauts correctly
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, restval="")
        writer.writeheader()
        writer.writerows(rows)
    print(f"  wrote {len(rows)} rows -> {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", default="eudi_output", help="output folder (default: eudi_output)")
    ap.add_argument("--limit", type=int, default=20, help="records per request (default: 20)")
    ap.add_argument("--base-url", default=BASE_URL, help="override the API endpoint")
    ap.add_argument("--separate", action="store_true",
                    help="also write organizations.csv and intended_uses.csv")
    args = ap.parse_args()

    print(f"Fetching from {args.base_url}")
    orgs, synced_at = fetch_all(args.base_url, args.limit)
    print(f"Register snapshot: {synced_at}")

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    combined = [r for o in orgs for r in combined_rows(o)]
    write_csv(out / "register_combined.csv", combined)
    with open(out / "register_combined.json", "w", encoding="utf-8") as f:
        json.dump({"syncedAt": synced_at,
                   "fetchedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "rows": combined}, f, ensure_ascii=False)
    write_csv(out / "certificates.csv",
              [certificate_row(o, c) for o in orgs for c in o.get("certificates") or []])
    if args.separate:
        write_csv(out / "organizations.csv", [organization_row(o) for o in orgs])
        write_csv(out / "intended_uses.csv",
                  [{"org_id": o["id"], "org_displayName": o.get("displayName"),
                    **intended_use_row(u)} for o in orgs for u in o.get("intendedUses") or []])
    with open(out / "register_raw.json", "w", encoding="utf-8") as f:
        json.dump({"syncedAt": synced_at, "data": orgs}, f, ensure_ascii=False, indent=2)
    print(f"  wrote raw JSON -> {out / 'register_raw.json'}")


if __name__ == "__main__":
    main()
