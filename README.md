# Valuation Desk

A browser based equity research tool by Pratik Kalghatgi.

- **Screener** (`screener.html`): the S&P 500 with ready made quality, value, growth and dividend screens, simple filters and one sortable table.
- **DCF valuation** (`dcf.html`): ten year free cash flow model for featured companies, with bear, base and bull cases, fair value against price and a buy below price.

Data refreshes every Sunday through `.github/workflows/weekly-data-update.yml`, which runs `scripts/update_data.py`:
S&P 500 constituents from Wikipedia, closing prices from Finnhub (repository secret `FINNHUB_API_KEY`), and fundamentals from SEC EDGAR (repository variable `SEC_USER_AGENT` holds the contact SEC requires).

The repository keeps its original name so existing links keep working. For education only, not investment advice.
