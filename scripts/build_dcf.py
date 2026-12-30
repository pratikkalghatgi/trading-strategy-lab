#!/usr/bin/env python3
"""Build the DCF inputs for every S&P 500 company the method can value soundly.

Method (same for every company, so results are comparable and auditable):
  Free cash flow to the firm (FCFF) = operating cash flow - capital spending
                                       + interest expense x (1 - tax rate)
  Starting FCFF = median FCFF margin of the last five fiscal years (at least
                  three) x latest revenue, so one off years do not drive it
  Growth, years 1 to 5 = average of the three year revenue CAGR and the latest
                  year's revenue growth, held between 0% and 15%
  Growth, years 6 to 10 = halfway between that and terminal growth
  Terminal growth = 2.5%
  Discount rate = Damodaran's January 2026 cost of capital for the company's
                  industry, averaged with the market's 7.72%, held between 7% and 10%
  Equity value = enterprise value + cash and short term investments
                 - total debt - noncontrolling interest
  Fair value per share = equity value / shares outstanding (SEC cover page,
                         checked against Finnhub)

Left out, with a reason: banks, insurers, brokers, asset managers and REITs
(SIC 6000 to 6799), utilities, real estate, manufacturers with large lending
arms, companies with negative or erratic cash flow, recent spin offs, large
recent acquisitions, stale filings, debt or share counts that cannot be
confirmed, and results more than twice or under 30% of the price, where public DCFs
checked by hand often disagree with a history based model.

Standard library only. Needs SEC_USER_AGENT and FINNHUB_API_KEY in the
environment (GitHub Actions secrets).
"""

import html, json, os, re, sys, time, urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UNIVERSE_FILE = ROOT / "sp500_data.js"
OUT_FILE = ROOT / "dcf_data.js"
REVIEW_FILE = ROOT / "scripts" / "dcf_review.json"
SEC_UA = os.environ.get("SEC_USER_AGENT") or "ValuationDesk data builder (github.com/pratikkalghatgi/trading-strategy-lab)"
WEB_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
FINNHUB_KEY = os.environ.get("FINNHUB_API_KEY", "").strip()
FEATURED = ["AAPL", "MSFT", "GOOGL", "AMZN", "META", "NVDA", "AVGO", "LLY", "COST", "WMT", "KO", "XOM"]
TERMINAL_GROWTH = 2.5
WACC_FLOOR, WACC_CAP = 7.0, 10.0
GROWTH_FLOOR, GROWTH_CAP = 0.0, 15.0
TODAY = date.today()

# Damodaran, Cost of Capital by Industry (US), January 2026, cost of capital column.
DAMODARAN = {
    "Advertising": 7.81, "Aerospace/Defense": 7.60, "Air Transport": 6.72, "Apparel": 7.13,
    "Auto & Truck": 9.38, "Auto Parts": 8.18, "Beverage (Alcoholic)": 6.48, "Beverage (Soft)": 6.33,
    "Broadcasting": 5.09, "Building Materials": 7.85, "Business & Consumer Services": 7.23,
    "Cable TV": 5.20, "Chemical (Basic)": 6.22, "Chemical (Diversified)": 5.23, "Chemical (Specialty)": 7.25,
    "Computer Services": 7.83, "Computers/Peripherals": 9.71, "Construction Supplies": 8.29,
    "Diversified": 7.30, "Drugs (Biotechnology)": 8.49, "Drugs (Pharmaceutical)": 7.85,
    "Electrical Equipment": 8.99, "Electronics (Consumer & Office)": 7.63, "Electronics (General)": 7.85,
    "Engineering/Construction": 8.69, "Entertainment": 7.13, "Environmental & Waste Services": 7.43,
    "Farming/Agriculture": 7.27, "Financial Svcs. (Non-bank & Insurance)": 5.00, "Food Processing": 5.79,
    "Food Wholesalers": 6.53, "Furn/Home Furnishings": 6.53, "Green & Renewable Energy": 6.04,
    "Healthcare Products": 7.54, "Healthcare Support Services": 6.83,
    "Heathcare Information and Technology": 8.22, "Homebuilding": 7.27,
    "Hospitals/Healthcare Facilities": 6.19, "Hotel/Gaming": 7.36, "Household Products": 7.03,
    "Information Services": 7.00, "Machinery": 7.70, "Metals & Mining": 8.20,
    "Office Equipment & Services": 7.92, "Oil/Gas (Integrated)": 5.07,
    "Oil/Gas (Production and Exploration)": 6.25, "Oil/Gas Distribution": 5.78,
    "Oilfield Svcs/Equip.": 7.04, "Packaging & Container": 6.75, "Paper/Forest Products": 6.93,
    "Power": 5.01, "Precious Metals": 7.47, "Publishing & Newspapers": 5.95, "Recreation": 6.76,
    "Restaurant/Dining": 7.16, "Retail (Automotive)": 6.78, "Retail (Building Supply)": 9.51,
    "Retail (Distributors)": 7.22, "Retail (General)": 7.27, "Retail (Grocery and Food)": 7.24,
    "Retail (Special Lines)": 8.01, "Semiconductor": 10.55, "Semiconductor Equip": 9.89,
    "Shoe": 8.01, "Software (Entertainment)": 8.44, "Software (Internet)": 10.66,
    "Software (System & Application)": 9.34, "Steel": 7.76, "Telecom (Wireless)": 5.48,
    "Telecom. Equipment": 7.72, "Telecom. Services": 5.39, "Tobacco": 6.94, "Transportation": 6.72,
    "Transportation (Railroads)": 7.27, "Trucking": 7.52, "Real Estate (Operations & Services)": 7.41,
    "Total Market (without financials)": 7.72,
}

# GICS sub industry (from the S&P 500 constituents table) -> Damodaran industry.
# Matched in order; the first pattern that appears in the sub industry name wins.
SUB_MAP = [
    ("Semiconductor Materials", "Semiconductor Equip"), ("Semiconductor Equipment", "Semiconductor Equip"),
    ("Semiconductor", "Semiconductor"),
    ("Interactive Media", "Software (Internet)"), ("Internet Services", "Software (Internet)"),
    ("Broadline Retail", "Retail (General)"), ("Internet & Direct Marketing", "Retail (General)"),
    ("Systems Software", "Software (System & Application)"), ("Application Software", "Software (System & Application)"),
    ("Interactive Home Entertainment", "Software (Entertainment)"),
    ("IT Consulting", "Computer Services"), ("Data Processing", "Computer Services"),
    ("Technology Distributors", "Computer Services"), ("Transaction & Payment", "Computer Services"),
    ("Technology Hardware", "Computers/Peripherals"), ("Electronic Components", "Electronics (General)"),
    ("Electronic Equipment", "Electronics (General)"), ("Electronic Manufacturing", "Electronics (General)"),
    ("Communications Equipment", "Telecom. Equipment"), ("Consumer Electronics", "Electronics (Consumer & Office)"),
    ("Pharmaceuticals", "Drugs (Pharmaceutical)"), ("Biotechnology", "Drugs (Biotechnology)"),
    ("Life Sciences Tools", "Healthcare Products"), ("Health Care Equipment", "Healthcare Products"),
    ("Health Care Supplies", "Healthcare Products"), ("Health Care Technology", "Heathcare Information and Technology"),
    ("Health Care Distributors", "Healthcare Support Services"), ("Health Care Services", "Healthcare Support Services"),
    ("Managed Health Care", "Healthcare Support Services"), ("Health Care Facilities", "Hospitals/Healthcare Facilities"),
    ("Consumer Staples Merchandise", "Retail (General)"), ("Hypermarkets", "Retail (General)"),
    ("Food Retail", "Retail (Grocery and Food)"), ("Drug Retail", "Retail (Grocery and Food)"),
    ("Food Distributors", "Food Wholesalers"), ("Soft Drinks", "Beverage (Soft)"),
    ("Brewers", "Beverage (Alcoholic)"), ("Distillers", "Beverage (Alcoholic)"),
    ("Packaged Foods", "Food Processing"), ("Agricultural Products", "Farming/Agriculture"),
    ("Household Products", "Household Products"), ("Personal Care", "Household Products"), ("Tobacco", "Tobacco"),
    ("Home Improvement Retail", "Retail (Building Supply)"), ("Automotive Retail", "Retail (Automotive)"),
    ("Apparel Retail", "Retail (Special Lines)"), ("Other Specialty Retail", "Retail (Special Lines)"),
    ("Computer & Electronics Retail", "Retail (Special Lines)"), ("Homefurnishing Retail", "Retail (Special Lines)"),
    ("Specialty Stores", "Retail (Special Lines)"), ("Distributors", "Retail (Distributors)"),
    ("Restaurants", "Restaurant/Dining"), ("Casinos", "Hotel/Gaming"), ("Hotels", "Hotel/Gaming"),
    ("Leisure", "Recreation"), ("Footwear", "Shoe"), ("Apparel, Accessories", "Apparel"),
    ("Textiles", "Apparel"), ("Homebuilding", "Homebuilding"), ("Household Appliances", "Furn/Home Furnishings"),
    ("Home Furnishings", "Furn/Home Furnishings"), ("Housewares", "Furn/Home Furnishings"),
    ("Automobile Manufacturers", "Auto & Truck"), ("Automotive Parts", "Auto Parts"),
    ("Education", "Business & Consumer Services"),
    ("Aerospace & Defense", "Aerospace/Defense"), ("Building Products", "Building Materials"),
    ("Construction & Engineering", "Engineering/Construction"),
    ("Electrical Components", "Electrical Equipment"), ("Heavy Electrical", "Electrical Equipment"),
    ("Industrial Conglomerates", "Diversified"), ("Construction Machinery", "Machinery"),
    ("Agricultural & Farm Machinery", "Machinery"), ("Industrial Machinery", "Machinery"),
    ("Trading Companies", "Retail (Distributors)"), ("Environmental", "Environmental & Waste Services"),
    ("Diversified Support Services", "Business & Consumer Services"), ("Security & Alarm", "Business & Consumer Services"),
    ("Human Resource", "Business & Consumer Services"), ("Research & Consulting", "Information Services"),
    ("Data & Analytics", "Information Services"), ("Office Services", "Office Equipment & Services"),
    ("Air Freight", "Transportation"), ("Passenger Airlines", "Air Transport"), ("Airlines", "Air Transport"),
    ("Rail Transportation", "Transportation (Railroads)"), ("Railroads", "Transportation (Railroads)"),
    ("Cargo Ground Transportation", "Trucking"), ("Trucking", "Trucking"),
    ("Passenger Ground Transportation", "Transportation"), ("Marine", "Transportation"),
    ("Integrated Oil", "Oil/Gas (Integrated)"), ("Exploration & Production", "Oil/Gas (Production and Exploration)"),
    ("Refining & Marketing", "Oil/Gas Distribution"), ("Storage & Transportation", "Oil/Gas Distribution"),
    ("Equipment & Services", "Oilfield Svcs/Equip."), ("Coal", "Metals & Mining"),
    ("Specialty Chemicals", "Chemical (Specialty)"), ("Commodity Chemicals", "Chemical (Basic)"),
    ("Diversified Chemicals", "Chemical (Diversified)"), ("Fertilizers", "Chemical (Basic)"),
    ("Industrial Gases", "Chemical (Specialty)"), ("Construction Materials", "Construction Supplies"),
    ("Containers", "Packaging & Container"), ("Packaging", "Packaging & Container"),
    ("Paper", "Paper/Forest Products"), ("Forest Products", "Paper/Forest Products"),
    ("Gold", "Precious Metals"), ("Copper", "Metals & Mining"), ("Diversified Metals", "Metals & Mining"),
    ("Steel", "Steel"), ("Aluminum", "Metals & Mining"),
    ("Integrated Telecommunication", "Telecom. Services"), ("Alternative Carriers", "Telecom. Services"),
    ("Wireless Telecommunication", "Telecom (Wireless)"), ("Cable & Satellite", "Cable TV"),
    ("Broadcasting", "Broadcasting"), ("Publishing", "Publishing & Newspapers"), ("Advertising", "Advertising"),
    ("Movies & Entertainment", "Entertainment"),
    ("Independent Power", "Power"), ("Renewable Electricity", "Green & Renewable Energy"),
    ("Real Estate Services", "Real Estate (Operations & Services)"),
    ("Financial Exchanges & Data", "Information Services"), ("Specialized Consumer Services", "Business & Consumer Services"),
]

FINANCIAL_SIC = range(6000, 6800)
CAPTIVE_FINANCE = {"GM", "F", "CAT", "DE", "PCAR"}
CARRIER_SUBS = ("Integrated Telecommunication", "Wireless Telecommunication", "Cable & Satellite", "Alternative Carriers")
HOLD_HIGH, HOLD_LOW = 2.0, 0.3
HELD = {}
EXCLUDED_SECTORS = {"Utilities": "Utilities are valued on their regulated asset base and dividends; heavy building programs keep free cash flow negative in many years.",
                    "Real Estate": "Real estate companies are valued on funds from operations and property values; property purchases make free cash flow misleading."}
FIN_REASON = "Banks, insurers, brokers and asset managers are valued on book value and earnings; their debt and deposits are raw material, not financing, so a free cash flow DCF does not fit."


def log(*a):
    print(*a, flush=True)


def get(url, ua=WEB_UA, timeout=30, tries=3):
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (attempt + 1))
    raise last


def load_universe():
    raw = UNIVERSE_FILE.read_text()
    rows = json.loads(re.search(r"window\.SP500_UNIVERSE\s*=\s*(\[[\s\S]+\]);", raw).group(1))
    meta = json.loads(re.search(r"window\.SP500_META\s*=\s*(\{.*\});", raw).group(1))
    return rows, meta


def sub_industries():
    page = get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")
    table = re.search(r'<table[^>]*id="constituents"[\s\S]*?</table>', page).group(0)
    out = {}
    for tr in re.findall(r"<tr[\s\S]*?</tr>", table)[1:]:
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<td[^>]*>([\s\S]*?)</td>", tr)]
        if len(cells) >= 4:
            out[cells[0]] = cells[3]
    return out


def industry_for(sub):
    for pat, ind in SUB_MAP:
        if pat.lower() in (sub or "").lower():
            return ind
    return None


# ---------- SEC company facts helpers ----------
def days(it):
    return (date.fromisoformat(it["end"]) - date.fromisoformat(it["start"])).days


def annual_series(facts, concepts, unit="USD", tax="us-gaap"):
    """{fiscal year end: value} from 10-K full year figures; for each year the first concept
    in the list that has it, latest filing wins (picks up restatements)."""
    out = {}
    for c in concepts:
        best = {}
        for it in facts.get(tax, {}).get(c, {}).get("units", {}).get(unit, []):
            if it.get("form") in ("10-K", "10-K/A", "10-KT") and "start" in it and 350 <= days(it) <= 380:
                k = it["end"]
                if k not in best or it.get("filed", "") > best[k][0]:
                    best[k] = (it.get("filed", ""), it["val"])
        for k, (_, v) in best.items():
            out.setdefault(k, v)
    return out


def instants(facts, concept, tax="us-gaap", unit="USD"):
    best = {}
    for it in facts.get(tax, {}).get(concept, {}).get("units", {}).get(unit, []):
        if "start" not in it and it.get("form") in ("10-K", "10-K/A", "10-Q", "10-Q/A", "10-KT"):
            k = it["end"]
            if k not in best or it.get("filed", "") > best[k][0]:
                best[k] = (it.get("filed", ""), it["val"])
    return {k: v for k, (_, v) in best.items()}


def at(facts, concepts, end):
    for c in concepts:
        v = instants(facts, c).get(end)
        if v is not None:
            return v
    return None


def match_year(series, end, tol=20):
    """Value whose period end is within tol days of end (companies with 52/53 week years shift)."""
    d0 = date.fromisoformat(end)
    for k, v in series.items():
        if abs((date.fromisoformat(k) - d0).days) <= tol:
            return v
    return None


REV = ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues", "SalesRevenueNet",
       "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueGoodsNet"]
CFO = ["NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"]
CAPEX_SETS = [["PaymentsToAcquirePropertyPlantAndEquipment"], ["PaymentsToAcquireProductiveAssets"], ["PaymentsForCapitalImprovements"],
              ["PaymentsToAcquireOilAndGasPropertyAndEquipment", "PaymentsToAcquireOtherPropertyPlantAndEquipment"],
              ["PaymentsToExploreAndDevelopOilAndGasProperties", "PaymentsToAcquireOtherPropertyPlantAndEquipment"],
              ["PaymentsToAcquireOilAndGasProperty", "PaymentsToExploreAndDevelopOilAndGasProperties", "PaymentsToAcquireOtherPropertyPlantAndEquipment"],
              ["PaymentsToAcquireOtherPropertyPlantAndEquipment"]]
SOFTWARE = ["PaymentsToDevelopSoftware", "PaymentsForSoftware"]
INTEREST = ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt", "InterestAndDebtExpense",
            "InterestExpenseNet", "InterestPaidNet"]
TAX = ["IncomeTaxExpenseBenefit"]
PRETAX = ["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
          "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
          "IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic"]
CASH = ["CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash"]
SECURITIES = ["MarketableSecuritiesCurrent", "ShortTermInvestments", "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
              "AvailableForSaleSecuritiesCurrent", "HeldToMaturitySecuritiesCurrent"]
SHORT_DEBT = ["ShortTermBorrowings", "CommercialPaper", "OtherShortTermBorrowings", "DebtCurrent"]


def total_debt(facts, end):
    g = lambda c: instants(facts, c).get(end)  # noqa: E731
    z = lambda c: g(c) or 0  # noqa: E731
    short = max(z("ShortTermBorrowings"), z("CommercialPaper"), z("OtherShortTermBorrowings"))
    notes = z("NotesPayable") or (z("LongTermNotesPayable") + z("NotesPayableCurrent")) or z("SeniorNotes") or z("SeniorLongTermNotes")
    cands = [
        z("LongTermDebt") + short,
        z("LongTermDebtNoncurrent") + z("LongTermDebtCurrent") + short,
        z("LongTermDebtNoncurrent") + z("DebtCurrent"),
        z("LongTermDebtAndCapitalLeaseObligations") + z("LongTermDebtAndCapitalLeaseObligationsCurrent") + short,
        z("DebtLongtermAndShorttermCombinedAmount"),
        z("LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities") + short,
        notes + short,
        z("LongTermDebtNoncurrent") + z("DebtCurrent") + z("OperatingLeaseLiabilityNoncurrent") * 0,
        z("LongTermDebtNoncurrent") + z("LongTermDebtCurrent") + z("ShortTermBorrowings") + z("CommercialPaper"),
        z("LongTermDebtNoncurrent") + z("LongTermDebtCurrent") + z("FinanceLeaseLiabilityNoncurrent") + z("FinanceLeaseLiabilityCurrent") + short,
    ]
    return max(cands)


def profile(cik):
    facts = json.loads(get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json", ua=SEC_UA, timeout=90))["facts"]
    rev = annual_series(facts, REV)
    cfo = annual_series(facts, CFO)
    capex_sets = [[annual_series(facts, [c]) for c in group] for group in CAPEX_SETS]
    soft = annual_series(facts, SOFTWARE)
    intr = annual_series(facts, INTEREST)
    tax = annual_series(facts, TAX)
    pre = annual_series(facts, PRETAX)
    years = sorted(k for k in cfo if match_year(rev, k) is not None)
    years = [y for y in years if y >= (TODAY.replace(year=TODAY.year - 6)).isoformat()]
    rows = []
    for y in years:
        r, c = match_year(rev, y), cfo[y]
        # Companies split capital spending across tags; take the largest complete reading so none is missed.
        k = None
        for group in capex_sets:
            vals = [match_year(ser, y) for ser in group]
            if vals[0] is not None:
                tot = sum(v or 0 for v in vals)
                k = tot if k is None else max(k, tot)
        if not r or r <= 0 or k is None:
            continue
        i = match_year(intr, y) or 0
        t, p = match_year(tax, y), match_year(pre, y)
        rate = min(30.0, max(10.0, t / p * 100)) if (t is not None and p and p > 0) else 21.0
        s = match_year(soft, y) or 0
        cap = k + s
        fcff = c - cap + max(i, 0) * (1 - rate / 100)
        rows.append({"fy": y, "rev": r, "cfo": c, "capex": cap, "int": i, "tax": round(rate, 1), "fcff": fcff})
    # balance sheet at the latest reported date
    cash_dates = {}
    for c in CASH:
        for k, v in instants(facts, c).items():
            cash_dates.setdefault(k, v)
    bs = None
    if cash_dates:
        end = max(cash_dates)
        sec = max([instants(facts, c).get(end) or 0 for c in SECURITIES])
        debt = total_debt(facts, end)
        fy_end = rows[-1]["fy"] if rows else None
        fy_debt = total_debt(facts, fy_end) if fy_end else 0
        mi = instants(facts, "MinorityInterest").get(end) or 0
        gw = instants(facts, "Goodwill")
        bs = {"date": end, "cash": cash_dates[end], "securities": sec, "debt": debt, "fyDebt": fy_debt, "minority": mi,
              "goodwill": gw.get(end), "fyGoodwill": gw.get(fy_end) if fy_end else None}
        dump = {}
        for c, v in facts.get("us-gaap", {}).items():
            if re.search(r"Debt|Notes|Borrow|FinanceLease|Securities|ShortTermInvest|MinorityInterest|Goodwill|^Cash", c):
                vals = instants(facts, c)
                if end in vals or (fy_end and fy_end in vals):
                    dump[c] = [vals.get(end), vals.get(fy_end)]
        bs["dump"] = dump
    # shares: cover page of the latest filing, all classes summed
    sh = None
    items = facts.get("dei", {}).get("EntityCommonStockSharesOutstanding", {}).get("units", {}).get("shares", [])
    if items:
        last = max(it["end"] for it in items)
        accn = max(it["accn"] for it in items if it["end"] == last)
        sh = {"date": last, "val": sum(it["val"] for it in items if it["end"] == last and it["accn"] == accn)}
    if sh and (TODAY - date.fromisoformat(sh["date"])).days > 280:
        sh = None
    dil = annual_series(facts, ["WeightedAverageNumberOfDilutedSharesOutstanding"], unit="shares")
    dil = {k: v for k, v in dil.items() if v and v > 1e7}
    q = {}
    for it in facts.get("us-gaap", {}).get("WeightedAverageNumberOfDilutedSharesOutstanding", {}).get("units", {}).get("shares", []):
        if "start" in it and 80 <= days(it) <= 100 and it.get("val", 0) > 1e7:
            q[it["end"]] = it["val"]
    if not sh and q and (TODAY - date.fromisoformat(max(q))).days <= 280:
        sh = {"date": max(q), "val": q[max(q)], "kind": "diluted"}
    qrev = {}
    for c in REV:
        for it in facts.get("us-gaap", {}).get(c, {}).get("units", {}).get("USD", []):
            if "start" in it and 80 <= days(it) <= 100 and it.get("form", "").startswith("10-"):
                qrev.setdefault(it["end"], it["val"])
    qcheck = None
    if qrev:
        qe = max(qrev)
        prior = match_year({k: v for k, v in qrev.items() if k != qe}, (date.fromisoformat(qe).replace(year=date.fromisoformat(qe).year - 1)).isoformat())
        if prior:
            qcheck = {"end": qe, "ratio": qrev[qe] / prior}
    concepts = None
    if len(rows) < 4:
        concepts = {}
        for c in facts.get("us-gaap", {}):
            if re.search(r"Revenue|OperatingActivities|PropertyPlant|Capital|Sales|Interest|IncomeTax|Shares", c):
                ser = annual_series(facts, [c]) or annual_series(facts, [c], unit="shares")
                if ser:
                    concepts[c] = {k: ser[k] for k in sorted(ser)[-4:]}
    return {"years": rows, "bs": bs, "shares": sh, "diluted": dil.get(max(dil)) if dil else None, "concepts": concepts, "qcheck": qcheck}


def sic_for(cik):
    d = json.loads(get(f"https://data.sec.gov/submissions/CIK{cik}.json", ua=SEC_UA, timeout=60))
    try:
        return int(d.get("sic") or 0), d.get("sicDescription") or ""
    except ValueError:
        return 0, ""


def finnhub_shares(sym):
    if not FINNHUB_KEY:
        return None
    try:
        p = json.loads(get(f"https://finnhub.io/api/v1/stock/profile2?symbol={sym}&token={FINNHUB_KEY}", timeout=20, tries=2))
        v = p.get("shareOutstanding")
        return v * 1e6 if v else None
    except Exception:  # noqa: BLE001
        return None


# ---------- valuation ----------
def value(fcf0, g1, g2, tg, r, net, shares):
    f, pv = fcf0, 0.0
    for y in range(1, 11):
        f *= 1 + (g1 if y <= 5 else g2)
        pv += f / (1 + r) ** y
    tv = f * (1 + tg) / (r - tg)
    ev = pv + tv / (1 + r) ** 10
    return (ev + net) / shares, ev


def evaluate(t, name, sector, sub, sic, prof, price, fh_shares):
    """Returns (model, None) or (None, reason)."""
    if t in CAPTIVE_FINANCE:
        return None, "Has a large in house lending arm, so its debt and cash flow mix a finance company with a manufacturer, which a plain DCF misreads."
    if sector in EXCLUDED_SECTORS:
        return None, EXCLUDED_SECTORS[sector]
    if any(k in (sub or "") for k in CARRIER_SUBS):
        return None, "Phone and cable carriers buy spectrum and pay for equipment on credit outside capital spending, so reported free cash flow overstates what owners keep."
    if sic in FINANCIAL_SIC:
        return None, FIN_REASON
    if not price:
        return None, "No current price came back this week."
    ys = prof["years"]
    if len(ys) < 3:
        return None, "Three full years of revenue, operating cash flow and capital spending could not be read from SEC EDGAR's structured data, usually because the company is newly listed or spun off, or files capital spending under its own label."
    last3 = ys[-3:]
    latest = last3[-1]
    if (TODAY - date.fromisoformat(latest["fy"])).days > 460:
        return None, "The latest annual report on SEC EDGAR is more than 15 months old."
    if latest["rev"] < 0.75 * last3[-2]["rev"]:
        return None, "Revenue fell more than 25% in the latest year, usually a spin off or a large sale, so past cash flow does not describe the business that is left."
    qc = prof.get("qcheck")
    if qc and qc["end"] > latest["fy"] and qc["ratio"] < 0.7:
        return None, "Revenue in the latest quarter is more than 30% below the same quarter a year earlier, usually after a spin off or a sale, so past cash flow does not describe the business that is left."
    margins = [y["fcff"] / y["rev"] for y in last3]
    if sum(1 for m in margins if m <= 0) >= 1 or latest["fcff"] <= 0:
        return None, "Free cash flow was negative in at least one of the last three years, so a cash flow DCF has no stable starting point."
    hist = [y["fcff"] / y["rev"] for y in ys[-5:]]
    w = sorted(hist)[len(hist) // 2] if len(hist) % 2 else sum(sorted(hist)[len(hist) // 2 - 1:len(hist) // 2 + 1]) / 2
    if max(margins) > 3 * min(margins):
        return None, "Free cash flow swung by more than three times over the last three years, too erratic for a reliable starting point."
    bs, sh = prof["bs"], prof["shares"]
    if not bs:
        return None, "Cash and debt could not be read from the latest balance sheet."
    if not sh or not sh["val"]:
        return None, "Shares outstanding are missing from the latest SEC filing."
    shares = sh["val"]
    if fh_shares and not (0.9 <= shares / fh_shares <= 1.1):
        return None, "Share counts from the SEC filing and from the market data provider differ by more than 10%, so per share value cannot be confirmed."
    if prof["diluted"] and not (0.6 <= shares / prof["diluted"] <= 1.6):
        return None, "The share count on the latest filing is far from last year's diluted shares, often a stock split or a multiple share class issue."
    if prof["diluted"] and shares / prof["diluted"] > 1.15:
        return None, "Shares outstanding rose more than 15% since the last annual report, usually a large acquisition paid in stock, so past cash flow no longer matches the company."
    gw, gw0 = bs.get("goodwill"), bs.get("fyGoodwill")
    if gw and gw0 and gw > 1.3 * gw0 and gw - gw0 > 0.1 * price * shares:
        return None, "Goodwill jumped since the last annual report by more than a tenth of the company's market value, a sign of a large acquisition whose cash flow is not in the history yet."
    debt_seen = max(bs["debt"], bs["fyDebt"] or 0)
    if latest["int"] > 1e8 and debt_seen < latest["int"] / 0.15:
        return None, "Debt on the latest balance sheet looks incomplete next to the interest the company pays, so it could not be read reliably."
    if bs["fyDebt"] and bs["debt"] < 0.4 * bs["fyDebt"]:
        return None, "Debt on the latest balance sheet is less than half of the year end figure, so it could not be confirmed."
    if (TODAY - date.fromisoformat(bs["date"])).days > 280:
        return None, "The latest balance sheet on SEC EDGAR is more than nine months old."
    # growth: three year revenue CAGR (or two year if only three years are available)
    base = ys[-4] if len(ys) >= 4 else ys[-3]
    n = 3 if len(ys) >= 4 else 2
    cagr = ((latest["rev"] / base["rev"]) ** (1 / n) - 1) * 100
    yoy = (latest["rev"] / last3[-2]["rev"] - 1) * 100
    graw = (cagr + yoy) / 2
    g1 = min(GROWTH_CAP, max(GROWTH_FLOOR, graw))
    tg = TERMINAL_GROWTH
    g2 = (g1 + tg) / 2
    ind = industry_for(sub)
    raw_wacc = DAMODARAN.get(ind) if ind else None
    market = DAMODARAN["Total Market (without financials)"]
    # Industry averages from small groups are noisy, so pull halfway toward the market (a Blume style adjustment).
    blended = (raw_wacc + market) / 2 if raw_wacc else market
    wacc = min(WACC_CAP, max(WACC_FLOOR, blended))
    # Round to what the page shows, then value from those exact numbers so page and screener agree.
    g1, g2, wacc = round(g1, 1), round((round(g1, 1) + tg) / 2, 2), round(wacc, 2)
    fcf_b = round(w * latest["rev"] / 1e9, 3)
    cash_b, debt_b, mi_b = round((bs["cash"] + bs["securities"]) / 1e9, 2), round(bs["debt"] / 1e9, 2), round(bs["minority"] / 1e9, 2)
    sh_b = round(shares / 1e9, 4)
    fv, ev = value(fcf_b, g1 / 100, g2 / 100, tg / 100, wacc / 100, cash_b - debt_b - mi_b, sh_b)
    model = {
        "symbol": t, "name": name, "sector": sector, "subIndustry": sub, "industry": ind or "Total Market (without financials)",
        "featured": t in FEATURED,
        "price": price, "sharesB": sh_b, "sharesDate": sh["date"],
        "cashB": cash_b, "debtB": debt_b, "minorityB": mi_b, "balanceDate": bs["date"],
        "fcfB": fcf_b, "fcfMargin": round(w * 100, 2), "marginYears": len(hist), "sharesKind": sh.get("kind", "cover"),
        "growth": g1, "growthRaw": round(graw, 1), "cagr3": round(cagr, 1), "yoy": round(yoy, 1), "growthMid": g2, "terminalGrowth": tg,
        "wacc": wacc, "waccRaw": raw_wacc, "waccBlend": round(blended, 2), "marginOfSafety": 15,
        "history": [{"fy": y["fy"], "revB": round(y["rev"] / 1e9, 2), "cfoB": round(y["cfo"] / 1e9, 2),
                     "capexB": round(y["capex"] / 1e9, 2), "intB": round(y["int"] / 1e9, 2), "tax": y["tax"],
                     "fcffB": round(y["fcff"] / 1e9, 2)} for y in ys[-5:]],
        "fairValue": round(fv, 2), "evB": round(ev, 1),
    }
    ratio = fv / price
    if ratio > HOLD_HIGH or ratio < HOLD_LOW:
        HELD[t] = model
        return None, ("The model value is more than twice the share price" if ratio > HOLD_HIGH else "The model value is less than 30% of the share price") + \
            ". A gap that wide usually comes from something a plain DCF misses, such as a one off year, a business in transition or minority owners, so it is held back rather than shown."
    return model, None


def main():
    rows, meta = load_universe()
    try:
        subs = sub_industries()
        log(f"Sub industries: {len(subs)}")
    except Exception as e:  # noqa: BLE001
        log(f"Sub industry fetch failed: {e}")
        subs = {}
    models, excluded, review = {}, {}, {}
    seen_cik = {}
    for i, (t, name, sector, m) in enumerate(rows):
        m = m or {}
        cik = m.get("cik")
        price = m.get("price")
        sub = subs.get(t, "")
        if not cik:
            excluded[t] = {"name": name, "reason": "No SEC filer number for this company."}
            continue
        try:
            if cik in seen_cik:
                sic, prof = seen_cik[cik]
            else:
                sic, _ = sic_for(cik)
                time.sleep(0.12)
                prof = profile(cik)
                time.sleep(0.12)
                seen_cik[cik] = (sic, prof)
        except Exception as e:  # noqa: BLE001
            log(f"  {t}: SEC fetch failed {e}")
            excluded[t] = {"name": name, "reason": "SEC filing data could not be read this week."}
            continue
        fh = finnhub_shares(t)
        time.sleep(1.05 if FINNHUB_KEY else 0)
        model, reason = evaluate(t, name, sector, sub, sic, prof, price, fh)
        review[t] = {"sic": sic, "sub": sub, "fhShares": fh, "prof": prof, "reason": reason}
        if model:
            model["shareCheck"] = round(fh / 1e9, 4) if fh else None
            models[t] = model
        else:
            excluded[t] = {"name": name, "sector": sector, "reason": reason}
        if (i + 1) % 50 == 0:
            log(f"  {i + 1}/{len(rows)}: {len(models)} valued, {len(excluded)} left out")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out_meta = {"built": stamp, "pricesAsOf": meta.get("pricesAsOf"), "valued": len(models), "excluded": len(excluded),
                "terminalGrowth": TERMINAL_GROWTH, "waccSource": "Damodaran, cost of capital by industry, US, January 2026",
                "waccMarket": DAMODARAN["Total Market (without financials)"], "waccFloor": WACC_FLOOR, "waccCap": WACC_CAP, "growthFloor": GROWTH_FLOOR, "growthCap": GROWTH_CAP}
    OUT_FILE.write_text(
        "// DCF inputs for every S&P 500 company the method can value soundly. Built by scripts/build_dcf.py\n"
        "// from SEC EDGAR filings (cash flow, balance sheet, shares), Finnhub prices and share counts, and\n"
        "// Damodaran's January 2026 industry cost of capital.\n"
        f"window.DCF_META = {json.dumps(out_meta)};\n"
        f"window.DCF_MODELS = {json.dumps(models, separators=(',', ':'), sort_keys=True)};\n"
        f"window.DCF_EXCLUDED = {json.dumps(excluded, separators=(',', ':'), sort_keys=True)};\n")
    for t, mdl in HELD.items():
        review[t]["held"] = mdl
    REVIEW_FILE.write_text(json.dumps(review, separators=(",", ":"), default=str))
    unmapped = sorted({v["sub"] for v in review.values() if v["sub"] and not industry_for(v["sub"])})
    log(f"Valued {len(models)}, left out {len(excluded)}. Unmapped sub industries: {unmapped}")


if __name__ == "__main__":
    main()
