import requests
import xml.etree.ElementTree as ET
import time
import re
import os
from datetime import datetime

# --- Config ---
FEED_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&output=atom"
USER_AGENT = "SecPoller/1.0 (bsanders.cello@gmail.com)"  # <-- update this
SEEN_ACC_FILE = "seen_accessions.txt"
HITS_FILE = "filing_hits.txt"
POLL_INTERVAL = 1  # seconds

ATOM_NS = "http://www.w3.org/2005/Atom"


def load_seen_accessions():
    if not os.path.exists(SEEN_ACC_FILE):
        return set()
    with open(SEEN_ACC_FILE, "r") as f:
        return set(line.strip() for line in f if line.strip())


def save_accession(acc_number):
    with open(SEEN_ACC_FILE, "a") as f:
        f.write(acc_number + "\n")


def log_hit(cik, form_type, link):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"{timestamp} | CIK: {cik} | Form: {form_type} | Link: {link}\n"
    with open(HITS_FILE, "a") as f:
        f.write(line)
    print(line.strip())


def extract_cik(entry):
    # CIK is in the title: "N-MFP3 - Master Trust (0001403166) (Filer)"
    title_el = entry.find(f"{{{ATOM_NS}}}title")
    if title_el is not None and title_el.text:
        match = re.search(r'\((\d+)\)', title_el.text)
        if match:
            return match.group(1)
    return None


def extract_acc_number(entry):
    id_el = entry.find(f"{{{ATOM_NS}}}id")
    if id_el is not None and id_el.text:
        # Format: urn:tag:sec.gov,2008:accession-number=0001410368-26-042797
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

                # New filing
                seen.add(acc)
                save_accession(acc)

                cik = extract_cik(entry)
                form_type = extract_form_type(entry)
                link = extract_link(entry)

                log_hit(cik, form_type, link)

        except requests.RequestException as e:
            print(f"[{datetime.now()}] Request error: {e}")
        except ET.ParseError as e:
            print(f"[{datetime.now()}] XML parse error: {e}")

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()