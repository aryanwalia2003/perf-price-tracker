#!/usr/bin/env python3
"""Check tracked perfume product prices, record history, ntfy on new lows."""
import datetime
import json
import pathlib
import re
import sys
import urllib.error
import urllib.request

NTFY_TOPIC = "aryan-perfumes-9f2k"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

ROOT = pathlib.Path(__file__).parent
PRODUCTS = json.loads((ROOT / "products.json").read_text())
HISTORY_FILE = ROOT / "history.json"
history = json.loads(HISTORY_FILE.read_text())


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def parse_shopify(url, variant_hint=None):
    try:
        data = json.loads(fetch(url.rstrip("/") + ".json"))
        variants = data["product"]["variants"]
        # some stores (e.g. decant sellers) list several sizes as variants on one
        # product page; without a hint, min(price) would silently grab the
        # cheapest decant instead of the full bottle.
        if variant_hint:
            matched = [v for v in variants if variant_hint.lower() in (v.get("title") or "").lower()]
            if not matched:
                raise RuntimeError(f"no variant matching {variant_hint!r}")
            variants = matched
        prices = [float(v["price"]) for v in variants]
        compares = [float(v["compare_at_price"]) for v in variants if v.get("compare_at_price")]
        return min(prices), (max(compares) if compares else None)
    except Exception:
        pass
    # fallback: product-page ld+json, in case the .json endpoint is blocked/disabled
    html = fetch(url)
    for m in re.finditer(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
        try:
            data = json.loads(m.group(1))
            offers = data.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0]
            return float(offers["price"]), None
        except Exception:
            continue
    raise RuntimeError("could not parse shopify price")


def parse_aarfragrances(url, variant_hint=None):
    html = fetch(url)
    m = re.search(r'text-primary">\s*\u20b9([\d,]+\.\d{2})', html)
    if not m:
        raise RuntimeError("could not parse aarfragrances price")
    price = float(m.group(1).replace(",", ""))
    mrp_m = re.search(r"<del>\s*\u20b9([\d,]+\.\d{2})", html)
    mrp = float(mrp_m.group(1).replace(",", "")) if mrp_m else None
    return price, mrp


PARSERS = {"shopify": parse_shopify, "aarfragrances": parse_aarfragrances}


def notify(title, message, url):
    req = urllib.request.Request(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        headers={"Title": title, "Click": url, "Priority": "high"},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        print(f"  ntfy send failed: {e}", file=sys.stderr)


def main():
    first_run = not history
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    changed = False
    best = {}  # (brand, name) -> (price, site), cheapest source seen this run

    for p in PRODUCTS:
        label = f"{p['brand']} {p['name']} @ {p['site']}"
        try:
            price, mrp = PARSERS[p["parser"]](p["url"], p.get("variant_hint"))
        except Exception as e:
            print(f"[skip] {label}: {e}")
            continue

        key = (p["brand"], p["name"])
        if key not in best or price < best[key][0]:
            best[key] = (price, p["site"])

        prior = history.get(p["id"], [])
        prior_min = min((e["price"] for e in prior), default=None)
        is_new_low = prior_min is not None and price < prior_min

        prior.append({"ts": now, "price": price, "mrp": mrp})
        history[p["id"]] = prior
        changed = True

        off = f" ({round((1 - price / mrp) * 100)}% off MRP \u20b9{mrp:,.0f})" if mrp else ""
        flag = " <-- NEW LOW" if is_new_low else ""
        print(f"[ok] {label}: \u20b9{price:,.0f}{off}{flag}")

        if is_new_low:
            notify(
                f"New low: {p['brand']} {p['name']}",
                f"{p['site']}: \u20b9{price:,.0f}{off} (was \u20b9{prior_min:,.0f})",
                p["url"],
            )

    if changed:
        HISTORY_FILE.write_text(json.dumps(history, indent=2) + "\n")

    if first_run and changed:
        notify("Perfume tracker is live", "Baseline prices recorded for all products.", "https://ntfy.sh/" + NTFY_TOPIC)

    if best:
        lines = [
            f"{brand} {name}: \u20b9{price:,.0f} @ {site}"
            for (brand, name), (price, site) in sorted(best.items())
        ]
        notify(f"Best prices ({len(lines)} perfumes)", "\n".join(lines), "https://ntfy.sh/" + NTFY_TOPIC)


if __name__ == "__main__":
    main()
