# Valuation Desk

A browser based equity research tool by Pratik Kalghatgi.

- **Screener** (`screener.html`): the S&P 500 with ready made quality, value, growth and dividend screens, simple filters and one sortable table.
- **DCF valuation** (`dcf.html`): ten year free cash flow to the firm model for every S&P 500 company the method can value soundly, with bear, base and bull cases, fair value against price, a buy below price and the growth the price implies. Inputs come from `dcf_data.js`, built by `scripts/build_dcf.py` from SEC EDGAR filings and Damodaran's January 2026 industry cost of capital. Banks, insurers, real estate, utilities, carriers, companies with lending arms and companies with negative or erratic cash flow get a stated reason instead of a number.

Data refreshes every Sunday through `.github/workflows/weekly-data-update.yml`, which runs `scripts/update_data.py`:
S&P 500 constituents from Wikipedia, closing prices from Finnhub (repository secret `FINNHUB_API_KEY`), and fundamentals from SEC EDGAR (repository variable `SEC_USER_AGENT` holds the contact SEC requires), then runs `scripts/build_dcf.py` to rebuild the DCF inputs.

The repository keeps its original name so existing links keep working. For education only, not investment advice.
