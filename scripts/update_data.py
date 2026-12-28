#!/usr/bin/env python3
"""Weekly data refresh for Trading Strategy Lab.

1. Latest daily closing prices for every stock in sp500_data.js and for the
   featured DCF companies, from Stooq's free CSV service (no API key).
2. Latest annual report figures (revenue, operating margin, cash, debt,
   shares) for the featured DCF companies, from SEC EDGAR company facts.

Standard library only, so it runs on a plain GitHub Actions runner.
A value that fails to download, or that moves implausibly, keeps its old value.
"""

import csv, io, json, os, re, sys, time, urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UNIVERSE_FILE = ROOT / "sp500_data.js"
FEATURED_FILE = ROOT / "featured_data.js"
FEATURED = ["AAPL", "MSFT", "GOOGL", "AMZN", "META", "NVDA", "AVGO", "LLY", "COST", "WMT", "KO", "XOM"]
SEC_UA = os.environ.get("SEC_USER_AGENT") or "TradingStrategyLab weekly data updater (github.com/pratikkalghatgi/trading-strategy-lab)"


def get(url, headers=None, tries=3):
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=headers or {"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            if attempt == tries - 1:
                raise
            time.sleep(2 * (attempt + 1))


# ---------- prices ----------
def stooq_symbol(sym):
    return sym.lower().replace(".", "-") + ".us"


def fetch_close(sym):
    text = get("https://stooq.com/q/l/?s=" + stooq_symbol(sym) + "&f=sd2t2ohlcv&h&e=csv")
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        return None
    row = rows[0]
    try:
        close = float(row.get("Close", ""))
    except ValueError:
        return None
    if close <= 0:
        return None
    return round(close, 2), row.get("Date", "")


def fetch_prices(symbols):
    prices, failed = {}, []
    for i, sym in enumerate(symbols):
        try:
            res = fetch_close(sym)
        except Exception:  # noqa: BLE001
            res = None
        if res:
            prices[sym] = res
        else:
            failed.append(sym)
        time.sleep(0.25)
        if (i + 1) % 100 == 0:
            print(f"  prices {i + 1}/{len(symbols)}")
    print(f"Prices: {len(prices)} fetched, {len(failed)} failed {failed[:15]}")
    return prices


def plausible(old, new, factor=3.0):
    if old in (None, 0) or new is None:
        return new is not None
    ratio = new / old
    return 1 / factor <= ratio <= factor


# ---------- sp500_data.js ----------
def update_universe(prices):
    raw = UNIVERSE_FILE.read_text()
    m = re.search(r"window\.SP500_UNIVERSE\s*=\s*(\[[\s\S]+\]);", raw)
    universe = json.loads(m.group(1))
    dates, changed = [], 0
    for row in universe:
        f = row[3]
        p = prices.get(row[0])
        if not p:
            continue
        new, d = p
        old = f.get("price")
        if not plausible(old, new, factor=10):
            print(f"  skip {row[0]}: price {old} -> {new} looks wrong")
            continue
        if old:
            ratio = new / old
            # The screener's ratios are sample figures; keep them consistent with the new price.
            if f.get("pe"): f["pe"] = round(f["pe"] * ratio, 1)
            if f.get("pb"): f["pb"] = round(f["pb"] * ratio, 1)
            if f.get("mcap"): f["mcap"] = round(f["mcap"] * ratio)
            if f.get("div"): f["div"] = round(f["div"] / ratio, 2)
        f["price"] = new
        dates.append(d)
        changed += 1
    as_of = max(dates) if dates else re.search(r"prices as of (\S+)", raw).group(1)
    lines = [f"// S&P 500 universe, prices as of {as_of}, {len(universe)} stocks",
             "// Prices refreshed weekly by scripts/update_data.py (GitHub Actions). Fundamentals are sample figures.",
             "window.SP500_UNIVERSE = ["]
    lines += [json.dumps(r, separators=(",", ":"), ensure_ascii=False) + ("," if i < len(universe) - 1 else "")
              for i, r in enumerate(universe)]
    lines.append("];")
    UNIVERSE_FILE.write_text("\n".join(lines) + "\n")
    print(f"Universe: {changed} prices updated, as of {as_of}")


# ---------- SEC EDGAR ----------
def cik_map():
    data = json.loads(get("https://www.sec.gov/files/company_tickers.json", {"User-Agent": SEC_UA}))
    return {v["ticker"].upper(): str(v["cik_str"]).zfill(10) for v in data.values()}


def annual_facts(facts, concepts, unit="USD"):
    """Latest full year value from a 10-K across the first concept that has data."""
    best = None
    for c in concepts:
        items = facts.get("us-gaap", {}).get(c, {}).get("units", {}).get(unit, [])
        for it in items:
            if it.get("form") not in ("10-K", "10-K/A") or "start" not in it:
                continue
            days = (date.fromisoformat(it["end"]) - date.fromisoformat(it["start"])).days
            if not 350 <= days <= 380:
                continue
            if best is None or it["end"] > best["end"]:
                best = it
        if best:
            return best
    return None


def instant(facts, concept, end, taxonomy="us-gaap", unit="USD"):
    items = facts.get(taxonomy, {}).get(concept, {}).get("units", {}).get(unit, [])
    vals = [it["val"] for it in items if it.get("end") == end and "start" not in it]
    return vals[-1] if vals else None


def shares_outstanding(facts):
    items = facts.get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {}).get("shares", [])
    if not items:
        return None
    last_end = max(it["end"] for it in items)
    # Several share classes (for example GOOGL) are reported separately on the same date; add them.
    accn = max(it["accn"] for it in items if it["end"] == last_end)
    return sum(it["val"] for it in items if it["end"] == last_end and it["accn"] == accn)


def edgar_profile(cik):
    facts = json.loads(get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json", {"User-Agent": SEC_UA}))["facts"]
    rev = annual_facts(facts, ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
                               "RevenueFromContractWithCustomerIncludingAssessedTax"])
    if not rev:
        return None
    end = rev["end"]
    op = annual_facts(facts, ["OperatingIncomeLoss"])
    op_val = op["val"] if op and op["end"] == end else None
    cash = instant(facts, "CashAndCashEquivalentsAtCarryingValue", end) or 0
    cash += instant(facts, "MarketableSecuritiesCurrent", end) or instant(facts, "ShortTermInvestments", end) or 0
    debt = instant(facts, "LongTermDebt", end)
    if debt is None:
        debt = (instant(facts, "LongTermDebtNoncurrent", end) or 0) + (instant(facts, "LongTermDebtCurrent", end) or 0)
    debt += instant(facts, "CommercialPaper", end) or instant(facts, "ShortTermBorrowings", end) or 0
    out = {"fiscalYearEnd": end, "filed": rev.get("filed"), "revenueB": round(rev["val"] / 1e9, 1)}
    if op_val is not None:
        out["operatingMargin"] = round(op_val / rev["val"] * 100, 1)
    if cash:
        out["cashB"] = round(cash / 1e9, 1)
    if debt:
        out["debtB"] = round(debt / 1e9, 1)
    sh = shares_outstanding(facts)
    if sh:
        out["sharesB"] = round(sh / 1e9, 3)
    return out


def read_featured():
    if not FEATURED_FILE.exists():
        return {}
    m = re.search(r"window\.FEATURED_LIVE\s*=\s*(\{[\s\S]*?\});", FEATURED_FILE.read_text())
    return json.loads(m.group(1)) if m else {}


def update_featured(prices):
    old = read_featured()
    new = {s: dict(old.get(s, {})) for s in FEATURED}
    try:
        ciks = cik_map()
    except Exception as e:  # noqa: BLE001
        print(f"SEC ticker list failed: {e}")
        ciks = {}
    for sym in FEATURED:
        entry = new[sym]
        if sym in prices:
            entry["price"], entry["priceDate"] = prices[sym]
        cik = ciks.get(sym)
        if not cik:
            continue
        try:
            prof = edgar_profile(cik)
        except Exception as e:  # noqa: BLE001
            print(f"  EDGAR {sym} failed: {e}")
            prof = None
        time.sleep(0.3)
        if not prof:
            continue
        for k, v in prof.items():
            if isinstance(v, (int, float)) and k in entry and not plausible(entry[k], v):
                print(f"  skip {sym} {k}: {entry[k]} -> {v} looks wrong")
                continue
            entry[k] = v
        print(f"  {sym}: {prof}")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    body = json.dumps(new, indent=2, sort_keys=True)
    FEATURED_FILE.write_text(
        "// Featured DCF company figures, refreshed weekly by scripts/update_data.py.\n"
        "// Prices: Stooq daily close. Revenue, margin, cash, debt and shares: latest 10-K on SEC EDGAR.\n"
        f"window.FEATURED_LIVE_UPDATED = \"{stamp}\";\n"
        f"window.FEATURED_LIVE = {body};\n")


def main():
    raw = UNIVERSE_FILE.read_text()
    symbols = [r[0] for r in json.loads(re.search(r"window\.SP500_UNIVERSE\s*=\s*(\[[\s\S]+\]);", raw).group(1))]
    symbols = list(dict.fromkeys(FEATURED + symbols))
    prices = fetch_prices(symbols)
    if len(prices) < len(symbols) * 0.5:
        print("Fewer than half the prices came back; leaving the data unchanged.")
        sys.exit(1)
    update_universe(prices)
    update_featured(prices)


if __name__ == "__main__":
    main()
