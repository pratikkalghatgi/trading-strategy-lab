#!/usr/bin/env python3
"""Weekly data refresh for the Lab (Valuation Desk).

1. Universe: current S&P 500 constituents (ticker, name, sector, CIK) from
   Wikipedia's constituents table, falling back to the list already saved.
2. Prices: latest daily close from Yahoo Finance's chart endpoint, with Stooq
   as a backup. No API keys.
3. Fundamentals: latest fiscal year figures from SEC EDGAR's XBRL frames API
   (one request per concept covers every filer), turned into P/E, P/B, ROE,
   ROCE, ROIC, operating margin, sales and earnings growth, debt to equity and
   dividend yield.
4. Featured DCF companies: revenue, margin, cash, debt and shares from each
   company's latest 10-K (EDGAR company facts) plus the latest close.

Standard library only. Anything that fails keeps its previous value.
"""

import csv, html, io, json, os, re, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UNIVERSE_FILE = ROOT / "sp500_data.js"
FEATURED_FILE = ROOT / "featured_data.js"
FEATURED = ["AAPL", "MSFT", "GOOGL", "AMZN", "META", "NVDA", "AVGO", "LLY", "COST", "WMT", "KO", "XOM"]
SEC_UA = os.environ.get("SEC_USER_AGENT") or "ValuationDesk weekly data updater (github.com/pratikkalghatgi/trading-strategy-lab)"
WEB_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def log(*a):
    print(*a, flush=True)


def get(url, ua=WEB_UA, timeout=20, tries=1):
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise last


# ---------- universe ----------
def load_saved():
    raw = UNIVERSE_FILE.read_text()
    m = re.search(r"window\.SP500_UNIVERSE\s*=\s*(\[[\s\S]+\]);", raw)
    return json.loads(m.group(1)) if m else []


def fetch_constituents():
    page = get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")
    table = re.search(r'<table[^>]*id="constituents"[\s\S]*?</table>', page)
    if not table:
        raise ValueError("constituents table not found")
    out = []
    for tr in re.findall(r"<tr[\s\S]*?</tr>", table.group(0))[1:]:
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<td[^>]*>([\s\S]*?)</td>", tr)]
        if len(cells) >= 7 and re.fullmatch(r"[A-Z.]{1,6}", cells[0]):
            cik = re.sub(r"\D", "", cells[6]) or None
            out.append({"t": cells[0], "n": cells[1], "s": cells[2], "cik": cik.zfill(10) if cik else None})
    if not 480 <= len(out) <= 520:
        raise ValueError(f"unexpected constituent count {len(out)}")
    return out


# ---------- prices ----------
def yahoo_close(sym):
    y = sym.replace(".", "-")
    data = json.loads(get(f"https://query1.finance.yahoo.com/v8/finance/chart/{y}?range=5d&interval=1d", timeout=12))
    res = data["chart"]["result"][0]
    closes, stamps = res["indicators"]["quote"][0]["close"], res["timestamp"]
    for c, t in zip(reversed(closes), reversed(stamps)):
        if c:
            return round(c, 2), datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")
    return None


def stooq_close(sym):
    text = get("https://stooq.com/q/l/?s=" + sym.lower().replace(".", "-") + ".us&f=sd2t2ohlcv&h&e=csv", timeout=12)
    row = next(csv.DictReader(io.StringIO(text)), None)
    try:
        c = float(row["Close"])
        return (round(c, 2), row["Date"]) if c > 0 else None
    except Exception:  # noqa: BLE001
        return None


SOURCES = [("yahoo", yahoo_close), ("stooq", stooq_close)]


def probe_sources():
    """Try each price source on a few large stocks and keep only the ones that answer."""
    good = []
    for name, fn in SOURCES:
        ok, errs = 0, []
        for sym in ("AAPL", "MSFT", "JPM"):
            t0 = time.time()
            try:
                if fn(sym):
                    ok += 1
            except Exception as e:  # noqa: BLE001
                errs.append(f"{sym}: {type(e).__name__} {e}"[:120])
            log(f"  probe {name} {sym}: {time.time() - t0:.1f}s")
        log(f"Source {name}: {ok}/3 ok {errs}")
        if ok >= 2:
            good.append(fn)
    return good


def stooq_hist_close(sym):
    text = get("https://stooq.com/q/d/l/?s=" + sym.lower().replace(".", "-") + ".us&i=d", timeout=12)
    rows = [r for r in csv.DictReader(io.StringIO(text)) if r.get("Close")]
    if not rows:
        return None
    last = rows[-1]
    return round(float(last["Close"]), 2), last["Date"]


def nasdaq_close(sym):
    s = sym.replace(".", "/")
    data = json.loads(get(f"https://api.nasdaq.com/api/quote/{s}/info?assetclass=stocks", timeout=12))
    info = (data.get("data") or {}).get("primaryData") or {}
    price = info.get("lastSalePrice", "").replace("$", "").replace(",", "")
    return (round(float(price), 2), date.today().isoformat()) if price else None


SOURCES.extend([("stooq history", stooq_hist_close), ("nasdaq", nasdaq_close)])


def one_price(sym, fns):
    for fn in fns:
        try:
            r = fn(sym)
            if r:
                return sym, r
        except Exception:  # noqa: BLE001
            pass
    return sym, None


FINNHUB_KEY = os.environ.get("FINNHUB_API_KEY", "").strip()


def finnhub_prices(symbols):
    """Free Finnhub plan: 60 calls a minute, so go one at a time."""
    prices, missing = {}, []
    for i, sym in enumerate(symbols):
        try:
            q = json.loads(get(f"https://finnhub.io/api/v1/quote?symbol={sym}&token={FINNHUB_KEY}", timeout=15))
            if q.get("c"):
                prices[sym] = (round(float(q["c"]), 2), datetime.fromtimestamp(q.get("t") or time.time(), timezone.utc).strftime("%Y-%m-%d"))
            else:
                missing.append(sym)
        except Exception:  # noqa: BLE001
            missing.append(sym)
        time.sleep(1.05)
        if (i + 1) % 100 == 0:
            log(f"  finnhub {i + 1}/{len(symbols)}")
    log(f"Prices (Finnhub): {len(prices)}/{len(symbols)} fetched; missing {missing[:20]}")
    return prices


def fetch_prices(symbols):
    if FINNHUB_KEY:
        return finnhub_prices(symbols)
    fns = probe_sources()
    if not fns:
        log("No price source answered; leaving prices unchanged.")
        return {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        got = dict(ex.map(lambda x: one_price(x, fns), symbols))
    prices = {k: v for k, v in got.items() if v}
    missing = [k for k, v in got.items() if not v]
    log(f"Prices: {len(prices)}/{len(symbols)} fetched; missing {missing[:20]}")
    return prices


# ---------- SEC frames ----------
def frame(tax, concept, unit, period):
    try:
        data = json.loads(get(f"https://data.sec.gov/api/xbrl/frames/{tax}/{concept}/{unit}/{period}.json", ua=SEC_UA, timeout=60))
    except Exception as e:  # noqa: BLE001
        log(f"  frame {concept} {period} failed: {e}")
        return {}
    time.sleep(0.2)
    return {str(d["cik"]).zfill(10): d["val"] for d in data.get("data", [])}


def first(*maps):
    out = {}
    for m in reversed(maps):
        out.update(m)
    return out


def fundamentals(year):
    y, p = f"CY{year}", f"CY{year - 1}"
    inst = f"CY{year}Q4I"
    rev_c = ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet", "RevenuesNetOfInterestExpense"]
    rev = first(*[frame("us-gaap", c, "USD", y) for c in rev_c])
    rev_p = first(*[frame("us-gaap", c, "USD", p) for c in rev_c])
    f = {
        "rev": rev, "rev_p": rev_p,
        "ni": frame("us-gaap", "NetIncomeLoss", "USD", y), "ni_p": frame("us-gaap", "NetIncomeLoss", "USD", p),
        "ebit": frame("us-gaap", "OperatingIncomeLoss", "USD", y),
        "eq": first(frame("us-gaap", "StockholdersEquity", "USD", inst),
                    frame("us-gaap", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "USD", inst)),
        "debt": frame("us-gaap", "LongTermDebt", "USD", inst),
        "debt_nc": frame("us-gaap", "LongTermDebtNoncurrent", "USD", inst),
        "debt_c": frame("us-gaap", "LongTermDebtCurrent", "USD", inst),
        "cash": frame("us-gaap", "CashAndCashEquivalentsAtCarryingValue", "USD", inst),
        "sh": first(frame("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding", "shares", y),
                    frame("us-gaap", "WeightedAverageNumberOfSharesOutstandingBasic", "shares", y)),
        "dps": first(frame("us-gaap", "CommonStockDividendsPerShareDeclared", "USD-per-shares", y),
                     frame("us-gaap", "CommonStockDividendsPerShareCashPaid", "USD-per-shares", y)),
    }
    return f


def metrics(cik, price, f, old):
    g = lambda k: f[k].get(cik)  # noqa: E731
    m = {}
    sh, ni, eq, rev, ebit = g("sh"), g("ni"), g("eq"), g("rev"), g("ebit")
    parts = (g("debt_nc") or 0) + (g("debt_c") or 0)
    debt = max(g("debt") or 0, parts) if (g("debt") is not None or parts) else None
    cash = g("cash")
    if price:
        m["price"] = price
    if price and sh:
        m["mcap"] = round(price * sh / 1e6)
        if ni and ni > 0:
            m["pe"] = round(price * sh / ni, 1)
        if eq and eq > 0:
            m["pb"] = round(price * sh / eq, 1)
    if ni is not None and eq and eq > 0:
        m["roe"] = round(ni / eq * 100, 1)
    if ebit is not None and eq and eq > 0:
        m["roce"] = round(ebit / (eq + (debt or 0)) * 100, 1)
        invested = eq + (debt or 0) - (cash or 0)
        if invested > 0:
            m["roic"] = round(ebit * 0.79 / invested * 100, 1)
    if ebit is not None and rev:
        m["opm"] = round(ebit / rev * 100, 1)
    if rev and g("rev_p"):
        m["sg"] = round((rev / g("rev_p") - 1) * 100, 1)
    if ni and g("ni_p") and g("ni_p") > 0:
        m["eg"] = round((ni / g("ni_p") - 1) * 100, 1)
    if eq and eq > 0 and debt is not None:
        m["de"] = round(debt / eq, 2)
    dps = g("dps")
    if dps and price:
        m["div"] = round(dps / price * 100, 2)
    if cash is not None and debt is not None:
        m["netCashB"] = round((cash - debt) / 1e9, 1)
    m["src"] = "sec"
    return m


# ---------- featured DCF companies ----------
def annual(facts, concepts):
    """Latest full year 10-K value across all the given concepts (companies switch tags over time)."""
    best = None
    for rank, c in enumerate(concepts):
        for it in facts.get("us-gaap", {}).get(c, {}).get("units", {}).get("USD", []):
            if it.get("form") in ("10-K", "10-K/A") and "start" in it and \
                    350 <= (date.fromisoformat(it["end"]) - date.fromisoformat(it["start"])).days <= 380:
                key = (it["end"], -rank, it.get("filed", ""))
                if best is None or key > best[0]:
                    best = (key, it)
    return best[1] if best else None


def instant(facts, concept, end, tax="us-gaap", unit="USD"):
    vals = [it["val"] for it in facts.get(tax, {}).get(concept, {}).get("units", {}).get(unit, []) if it.get("end") == end and "start" not in it]
    return vals[-1] if vals else None


def edgar_profile(cik):
    facts = json.loads(get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json", ua=SEC_UA, timeout=60))["facts"]
    rev = annual(facts, ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet"])
    if not rev:
        return None
    end = rev["end"]
    op = annual(facts, ["OperatingIncomeLoss"])
    cash = (instant(facts, "CashAndCashEquivalentsAtCarryingValue", end) or 0) + \
        (instant(facts, "MarketableSecuritiesCurrent", end) or instant(facts, "ShortTermInvestments", end) or 0)
    debt = max(instant(facts, "LongTermDebt", end) or 0,
               (instant(facts, "LongTermDebtNoncurrent", end) or 0) + (instant(facts, "LongTermDebtCurrent", end) or 0),
               (instant(facts, "LongTermDebtAndCapitalLeaseObligations", end) or 0) +
               (instant(facts, "LongTermDebtAndCapitalLeaseObligationsCurrent", end) or 0),
               instant(facts, "DebtLongtermAndShorttermCombinedAmount", end) or 0)
    debt += instant(facts, "CommercialPaper", end) or instant(facts, "ShortTermBorrowings", end) or 0
    out = {"fiscalYearEnd": end, "filed": rev.get("filed"), "revenueB": round(rev["val"] / 1e9, 1)}
    if op and op["end"] == end:
        out["operatingMargin"] = round(op["val"] / rev["val"] * 100, 1)
    if cash:
        out["cashB"] = round(cash / 1e9, 1)
    if debt:
        out["debtB"] = round(debt / 1e9, 1)
    items = facts.get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {}).get("shares", [])
    if items:
        last = max(it["end"] for it in items)
        accn = max(it["accn"] for it in items if it["end"] == last)
        out["sharesB"] = round(sum(it["val"] for it in items if it["end"] == last and it["accn"] == accn) / 1e9, 3)
    return out


def plausible(old, new, factor=3.0):
    return old in (None, 0) or new is None or 1 / factor <= new / old <= factor


def update_featured(prices, ciks):
    old = {}
    if FEATURED_FILE.exists():
        m = re.search(r"window\.FEATURED_LIVE\s*=\s*(\{[\s\S]*?\});", FEATURED_FILE.read_text())
        old = json.loads(m.group(1)) if m else {}
    new = {s: dict(old.get(s, {})) for s in FEATURED}
    for sym in FEATURED:
        e = new[sym]
        if sym in prices:
            e["price"], e["priceDate"] = prices[sym]
        cik = ciks.get(sym)
        if not cik:
            continue
        try:
            prof = edgar_profile(cik)
        except Exception as ex:  # noqa: BLE001
            log(f"  EDGAR {sym} failed: {ex}")
            continue
        time.sleep(0.2)
        if prof:
            for k in ("revenueB", "operatingMargin", "cashB", "debtB", "sharesB", "fiscalYearEnd", "filed"):
                e.pop(k, None)
            e.update(prof)
        log(f"  {sym}: {prof}")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    FEATURED_FILE.write_text(
        "// Featured DCF company figures, refreshed weekly by scripts/update_data.py.\n"
        "// Prices: latest daily close. Revenue, margin, cash, debt and shares: latest 10-K on SEC EDGAR.\n"
        f"window.FEATURED_LIVE_UPDATED = \"{stamp}\";\n"
        f"window.FEATURED_LIVE = {json.dumps(new, indent=2, sort_keys=True)};\n")


def main():
    saved = load_saved()
    saved_map = {r[0]: r for r in saved}
    try:
        cons = fetch_constituents()
        log(f"Constituents: {len(cons)} from Wikipedia")
    except Exception as e:  # noqa: BLE001
        log(f"Constituents fetch failed ({e}); keeping the saved list")
        cons = [{"t": r[0], "n": r[1], "s": r[2], "cik": (r[3] or {}).get("cik")} for r in saved]
    try:
        tick = json.loads(get("https://www.sec.gov/files/company_tickers.json", ua=SEC_UA))
        sec_ciks = {v["ticker"].upper().replace("-", "."): str(v["cik_str"]).zfill(10) for v in tick.values()}
    except Exception as e:  # noqa: BLE001
        log(f"SEC ticker map failed: {e}")
        sec_ciks = {}
    for c in cons:
        c["cik"] = c.get("cik") or sec_ciks.get(c["t"])
    symbols = list(dict.fromkeys(FEATURED + [c["t"] for c in cons]))
    prices = fetch_prices(symbols)
    if len(prices) < len(symbols) * 0.6:
        log("Too few prices came back; keeping last week's prices.")
    year = date.today().year - 1
    f = fundamentals(year)
    covered = len(f["rev"])
    if covered < 3000:  # the current year's frame may still be filling; fall back a year
        log(f"CY{year} frame has {covered} filers; using CY{year - 1}")
        year -= 1
        f = fundamentals(year)
    rows, real = [], 0
    for c in cons:
        old = (saved_map.get(c["t"]) or [None] * 4)[3] or {}
        p = prices.get(c["t"])
        m = metrics(c["cik"], p[0] if p else old.get("price"), f, old) if c["cik"] else {}
        if len(m) > 4:
            real += 1
        else:
            m = {"price": p[0]} if p else ({"price": old["price"]} if old.get("price") else {})
        if c["cik"]:
            m["cik"] = c["cik"]
        rows.append([c["t"], c["n"], c["s"], m])
    if not prices:
        log(f"SEC figures found for {real} companies, but no prices came back; leaving the data files unchanged.")
        return
    if real < 300:
        log(f"Only {real} companies got SEC figures; keeping the saved list and updating prices only.")
        rows = []
        for r in saved:
            m = dict(r[3] or {})
            p = prices.get(r[0])
            if p:
                m["price"] = p[0]
            rows.append([r[0], r[1], r[2], m])
    dates = [v[1] for v in prices.values()]
    as_of = max(dates) if dates else ""
    lines = [f"// S&P 500 universe, prices as of {as_of}, fundamentals for fiscal {year} from SEC EDGAR, {len(rows)} stocks",
             "// Refreshed weekly by scripts/update_data.py (GitHub Actions).",
             "window.SP500_UNIVERSE = ["]
    lines += [json.dumps(r, separators=(",", ":"), ensure_ascii=False) + ("," if i < len(rows) - 1 else "") for i, r in enumerate(rows)]
    lines.append("];")
    lines.append(f"window.SP500_META = {json.dumps({'pricesAsOf': as_of, 'fiscalYear': year, 'withSecData': real, 'count': len(rows)})};")
    UNIVERSE_FILE.write_text("\n".join(lines) + "\n")
    log(f"Universe: {len(rows)} stocks, {real} with SEC figures, prices as of {as_of}")
    update_featured(prices, sec_ciks)


if __name__ == "__main__":
    main()
