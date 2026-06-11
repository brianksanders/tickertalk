import requests
import xml.etree.ElementTree as ET
import time
import re
import os
import json
from datetime import datetime
from collections import defaultdict
import boto3

# --- Config ---
FEED_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&output=atom"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
USER_AGENT = "SecPoller/1.0 (bsanders.cello@gmail.com)"
SEEN_ACC_FILE = "seen_accessions.txt"
HITS_FILE = "filing_hits.jsonl"
POLL_INTERVAL = 1  # seconds

ATOM_NS = "http://www.w3.org/2005/Atom"

sqs = boto3.client("sqs", region_name="us-east-1")
SQS_URL = "https://sqs.us-east-1.amazonaws.com/527274894823/sec-poller-data"


def load_ticker_dictionary():
    headers = {"User-Agent": USER_AGENT}
    response = requests.get(TICKERS_URL, headers=headers, timeout=10)
    response.raise_for_status()
    data = response.json()

    cik_to_tickers = defaultdict(list)
    for entry in data.values():
        cik = str(entry["cik_str"]).zfill(10)
        ticker = entry["ticker"]
        cik_to_tickers[cik].append(ticker)

    print(f"Loaded ticker dictionary: {len(cik_to_tickers)} unique CIKs.")
    return dict(cik_to_tickers)


def load_seen_accessions():
    if not os.path.exists(SEEN_ACC_FILE):
        return set()
    with open(SEEN_ACC_FILE, "r") as f:
        return set(line.strip() for line in f if line.strip())


def save_accession(acc_number):
    with open(SEEN_ACC_FILE, "a") as f:
        f.write(acc_number + "\n")


def build_payload(cik, company, form_type, link, tickers, accession_number):
    return {
        "accession_number": accession_number,
        "cik": cik,
        "company": company,
        "form_type": form_type,
        "filing_url": link,
        "tickers": tickers,
        "timestamp_utc": datetime.utcnow().isoformat() + "Z"
    }


def log_hit(payload):
    with open(HITS_FILE, "a") as f:
        f.write(json.dumps(payload) + "\n")
    print(json.dumps(payload))


def send_to_sqs(payload):
    sqs.send_message(
        QueueUrl=SQS_URL,
        MessageBody=json.dumps(payload)
    )


def extract_cik_and_company(entry):
    title_el = entry.find(f"{{{ATOM_NS}}}title")
    cik, company = None, None
    if title_el is not None and title_el.text:
        text = title_el.text.strip()
        cik_match = re.search(r'\((\d+)\)', text)
        if cik_match:
            cik = cik_match.group(1)
        company_match = re.search(r' - (.+?)\s*\(\d+\)', text)
        if company_match:
            company = company_match.group(1).strip()
    return cik, company


def extract_acc_number(entry):
    id_el = entry.find(f"{{{ATOM_NS}}}id")
    if id_el is not None and id_el.text:
        match = re.search(r'accession-number=(.+)$', id_el.text)
        if match:
            return match.group(1)
    return None


def extract_form_type(entry):
    cat_el = entry.find(f"{{{ATOM_NS}}}category")
    if cat_el is not None:
        return cat_el.get("term")
    return None


def extract_link(entry):
    link_el = entry.find(f"{{{ATOM_NS}}}link")
    if link_el is not None:
        return link_el.get("href")
    return None


def fetch_feed():
    timestamp = int(time.time() * 1000)
    url = f"{FEED_URL}&_={timestamp}"
    headers = {
        "User-Agent": USER_AGENT,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    response = requests.get(url, headers=headers, timeout=10)
    response.raise_for_status()
    return response.text


def parse_entries(xml_text):
    root = ET.fromstring(xml_text)
    return root.findall(f"{{{ATOM_NS}}}entry")


def main():
    print("Starting SEC EDGAR poller...")
    ticker_dict = load_ticker_dictionary()
    seen = load_seen_accessions()
    print(f"Loaded {len(seen)} previously seen accession numbers.")

    while True:
        try:
            xml_text = fetch_feed()
            entries = parse_entries(xml_text)

            for entry in entries:
                acc = extract_acc_number(entry)
                if not acc or acc in seen:
                    continue

                # Always record accession to prevent reprocessing on restart
                seen.add(acc)
                save_accession(acc)

                cik, company = extract_cik_and_company(entry)
                form_type = extract_form_type(entry)
                link = extract_link(entry)

                cik_padded = cik.zfill(10) if cik else None
                tickers = ticker_dict.get(cik_padded, [])

                # No ticker match - accession saved but filing silently dropped
                if not tickers:
                    continue

                payload = build_payload(cik, company, form_type, link, tickers, acc)
                log_hit(payload)
                send_to_sqs(payload)

        except requests.RequestException as e:
            print(f"[{datetime.now()}] Request error: {e}")
        except ET.ParseError as e:
            print(f"[{datetime.now()}] XML parse error: {e}")

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()