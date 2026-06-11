import requests
import json
import time
from datetime import datetime, timedelta
from collections import defaultdict

# --- Config ---
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
USER_AGENT = "SecPoller/1.0 (bsanders.cello@gmail.com)"
OUTPUT_FILE = "ticker_filings_backfill.jsonl"
LOOKBACK_DAYS = 365

# Tickers to backfill - edit this list before running
WATCHLIST = [
    "AAPL",
    "TSLA",
    "GDC",
    "MEHA",
    # add more tickers here
]


def load_ticker_to_cik():
    """Build both ticker->CIK and CIK->tickers mappings from SEC JSON."""
    headers = {"User-Agent": USER_AGENT}
    response = requests.get(TICKERS_URL, headers=headers, timeout=10)
    response.raise_for_status()
    data = response.json()

    ticker_to_cik = {}
    cik_to_tickers = defaultdict(list)

    for entry in data.values():
        cik = str(entry["cik_str"]).zfill(10)
        ticker = entry["ticker"].upper()
        ticker_to_cik[ticker] = cik
        cik_to_tickers[cik].append(ticker)

    print(f"Loaded {len(ticker_to_cik)} tickers from SEC dictionary.")
    return ticker_to_cik, dict(cik_to_tickers)


def fetch_company_submissions(cik):
    """Fetch full filing history for a CIK from EDGAR submissions API."""
    url = f"https://data.sec.gov/submissions/CIK{cik}.json"
    headers = {"User-Agent": USER_AGENT}
    response = requests.get(url, headers=headers, timeout=15)
    response.raise_for_status()
    return response.json()


def extract_filings_last_year(submissions, cik, tickers):
    """Extract filings from the last LOOKBACK_DAYS days."""
    cutoff_date = (datetime.utcnow() - timedelta(days=LOOKBACK_DAYS)).date()
    filings = []

    recent = submissions.get("filings", {}).get("recent", {})
    if not recent:
        return filings

    # All fields are parallel arrays in the submissions response
    accession_numbers = recent.get("accessionNumber", [])
    form_types = recent.get("form", [])
    filing_dates = recent.get("filingDate", [])
    primary_documents = recent.get("primaryDocument", [])

    for i, date_str in enumerate(filing_dates):
        try:
            filing_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            continue

        if filing_date < cutoff_date:
            # Filings are newest-first so we can break early
            break

        acc = accession_numbers[i] if i < len(accession_numbers) else None
        form_type = form_types[i] if i < len(form_types) else None
        primary_doc = primary_documents[i] if i < len(primary_documents) else None

        if not acc:
            continue

        # Build index URL from accession number
        acc_clean = acc.replace("-", "")
        index_url = (
            f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
            f"{acc_clean}/{acc}-index.htm"
        )

        filings.append({
            "accession_number": acc,
            "form_type": form_type,
            "filing_date": date_str,
            "filing_url": index_url,
            "tickers": tickers,
            "cik": str(int(cik))  # strip leading zeros for consistency
        })

    return filings


def main():
    print("Starting backfill script...")
    ticker_to_cik, cik_to_tickers = load_ticker_to_cik()

    cutoff_date = (datetime.utcnow() - timedelta(days=LOOKBACK_DAYS)).date()
    print(f"Fetching filings since {cutoff_date}")

    results = {}
    not_found = []

    for ticker in WATCHLIST:
        ticker = ticker.upper()
        cik = ticker_to_cik.get(ticker)

        if not cik:
            print(f"  [{ticker}] NOT FOUND in SEC ticker dictionary — skipping.")
            not_found.append(ticker)
            continue

        print(f"  [{ticker}] CIK: {cik} — fetching submissions...")

        try:
            submissions = fetch_company_submissions(cik)
            company_name = submissions.get("name", "Unknown")
            all_tickers = cik_to_tickers.get(cik, [ticker])
            filings = extract_filings_last_year(submissions, cik, all_tickers)

            results[ticker] = {
                "ticker": ticker,
                "cik": str(int(cik)),
                "company": company_name,
                "all_tickers": all_tickers,
                "filing_count": len(filings),
                "filings": filings
            }

            print(f"  [{ticker}] {company_name} — {len(filings)} filings found.")

        except requests.RequestException as e:
            print(f"  [{ticker}] Request error: {e}")

        # Be polite to SEC servers
        time.sleep(0.5)

    # Write output as a single JSON object keyed by ticker
    with open(OUTPUT_FILE, "w") as f:
        json.dump(results, f, indent=2)

    print(f"\nBackfill complete.")
    print(f"  Tickers processed: {len(results)}")
    print(f"  Tickers not found: {not_found}")
    print(f"  Output written to: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()