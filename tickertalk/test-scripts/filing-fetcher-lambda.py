import re
import os
import json
import glob
import boto3
import requests
from bs4 import BeautifulSoup

USER_AGENT = "SecPoller/1.0 (bsanders.cello@gmail.com)"
HEADERS = {"User-Agent": USER_AGENT}
BASE_URL = "https://www.sec.gov"
TMP_DIR = "/tmp"

PROSPECTUS_FORMS = {
    "S-1", "S-3", "S-4", "S-8", "S-11",
    "F-1", "F-3", "F-3ASR",
    "424B1", "424B2", "424B3", "424B4", "424B5",
    "POS AM"
}

EXHIBIT_FORMS = {"8-K", "6-K"}
WORD_LIMIT = 50000

s3 = boto3.client("s3")
dynamodb = boto3.resource("dynamodb")

S3_BUCKET = os.environ["S3_BUCKET"]
DDB_TABLE = os.environ["DDB_TABLE"]
DDB_INDEX = os.environ["DDB_INDEX"]


# ── DYNAMO ───────────────────────────────────────────────────────────────────

def get_users_for_ticker(ticker):
    table = dynamodb.Table(DDB_TABLE)
    response = table.query(
        IndexName=DDB_INDEX,
        KeyConditionExpression=boto3.dynamodb.conditions.Key("ticker").eq(ticker)
    )
    return [item["user_id"] for item in response.get("Items", [])]


# ── FETCHER ──────────────────────────────────────────────────────────────────

def get_doc_urls(index_url, form_type):
    response = requests.get(index_url, headers=HEADERS)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    primary_url = None
    exhibit_urls = []

    for table in soup.find_all("table", class_="tableFile"):
        if table.get("summary") != "Document Format Files":
            continue
        for row in table.find_all("tr"):
            cells = row.find_all("td")
            if not cells:
                continue

            seq = cells[0].get_text(strip=True)
            doc_type = cells[3].get_text(strip=True) if len(cells) > 3 else ""
            link = cells[2].find("a") if len(cells) > 2 else None

            if not link:
                continue

            href = link["href"]
            if href.startswith("/ix?doc="):
                href = href[len("/ix?doc="):]
            full_url = BASE_URL + href

            if seq == "1":
                primary_url = full_url
            elif form_type in EXHIBIT_FORMS and doc_type.startswith("EX-"):
                exhibit_urls.append((doc_type, full_url))

    return primary_url, exhibit_urls


def fetch_docs(index_url, form_type, accession_number):
    primary_url, exhibit_urls = get_doc_urls(index_url, form_type)

    if not primary_url:
        print(f"Could not find primary document for {accession_number}")
        return False

    primary_path = os.path.join(TMP_DIR, "primary-doc.html")
    response = requests.get(primary_url, headers=HEADERS)
    response.raise_for_status()
    with open(primary_path, "w", encoding="utf-8") as f:
        f.write(response.text)

    for doc_type, url in exhibit_urls:
        response = requests.get(url, headers=HEADERS)
        response.raise_for_status()
        filename = f"exhibit-{doc_type.replace('-', '').replace('.', '_')}.html"
        with open(os.path.join(TMP_DIR, filename), "w", encoding="utf-8") as f:
            f.write(response.text)

    return True


# ── CLEANER ──────────────────────────────────────────────────────────────────

def clean_html(html):
    soup = BeautifulSoup(html, "lxml-xml")
    header = soup.find("ix:header")
    if header:
        header.decompose()
    text = soup.get_text(separator="\n")
    lines = [line.strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    cleaned = re.sub(r'\(\s*([\d,]+)\s*\)', r'(\1)', cleaned)
    return cleaned


def word_count(text):
    return len(text.split())


def clean_standard():
    with open(os.path.join(TMP_DIR, "primary-doc.html"), "r", encoding="utf-8") as f:
        html = f.read()
    return clean_html(html)


def clean_8k():
    sections = []
    primary_path = os.path.join(TMP_DIR, "primary-doc.html")
    if os.path.exists(primary_path):
        with open(primary_path, "r", encoding="utf-8") as f:
            html = f.read()
        sections.append("=== PRIMARY DOCUMENT ===\n\n" + clean_html(html))

    for exhibit_file in sorted(glob.glob(os.path.join(TMP_DIR, "exhibit-EX*.html"))):
        exhibit_name = os.path.basename(exhibit_file).replace("exhibit-", "").replace(".html", "").replace("_", ".")
        with open(exhibit_file, "r", encoding="utf-8") as f:
            html = f.read()
        cleaned = clean_html(html)
        wc = word_count(cleaned)
        if wc > 10000:
            cleaned = " ".join(cleaned.split()[:10000])
            cleaned += "\n\n[NOTE: This exhibit has been truncated at 10,000 words. Full exhibit available at EDGAR.]"
        sections.append(f"=== EXHIBIT {exhibit_name} ===\n\n" + cleaned)

    return "\n\n".join(sections)


def clean_prospectus():
    with open(os.path.join(TMP_DIR, "primary-doc.html"), "r", encoding="utf-8") as f:
        html = f.read()
    cleaned = clean_html(html)
    wc = word_count(cleaned)
    if wc > WORD_LIMIT:
        cleaned = " ".join(cleaned.split()[:WORD_LIMIT])
        cleaned = f"[NOTE: THIS DOCUMENT HAS BEEN TRUNCATED AT {WORD_LIMIT} WORDS. THE ORIGINAL FILING CONTAINS APPROXIMATELY {wc} WORDS. MATERIAL INFORMATION MAY APPEAR IN SECTIONS NOT INCLUDED HERE.]\n\n" + cleaned
    return cleaned


def clean_filing(form_type):
    if form_type in EXHIBIT_FORMS:
        return clean_8k()
    elif form_type in PROSPECTUS_FORMS:
        return clean_prospectus()
    else:
        return clean_standard()


# ── S3 ───────────────────────────────────────────────────────────────────────

def save_to_s3(ticker, accession_number, text):
    key = f"filings/{ticker}/{accession_number}.txt"
    s3.put_object(
        Bucket=S3_BUCKET,
        Key=key,
        Body=text.encode("utf-8"),
        ContentType="text/plain"
    )
    print(f"Saved to S3: {key}")
    return key


# ── HANDLER ──────────────────────────────────────────────────────────────────

def lambda_handler(event, context):
    for record in event["Records"]:
        body = json.loads(record["body"])

        accession_number = body["accession_number"]
        cik = body["cik"]
        company = body["company"]
        form_type = body["form_type"]
        filing_url = body["filing_url"]
        tickers = body["tickers"]
        timestamp = body["timestamp_utc"]

        print(f"Processing {accession_number} - {company} - {form_type}")

        # Check watchlists for all tickers in this filing
        matched_users = set()
        matched_tickers = []
        for ticker in tickers:
            users = get_users_for_ticker(ticker)
            if users:
                matched_users.update(users)
                matched_tickers.append(ticker)

        if not matched_users:
            print(f"No watchlist matches for {accession_number}, skipping.")
            continue

        print(f"Matched {len(matched_users)} users for tickers {matched_tickers}")

        # Fetch and clean
        success = fetch_docs(filing_url, form_type, accession_number)
        if not success:
            print(f"Failed to fetch docs for {accession_number}")
            continue

        cleaned_text = clean_filing(form_type)

        if word_count(cleaned_text) < 50:
            print(f"Cleaned text too short for {accession_number}, possible error.")
            continue

        # Save to S3 using first matched ticker
        s3_key = save_to_s3(matched_tickers[0], accession_number, cleaned_text)

        # TODO: send alerts to matched_users via SNS/SES
        print(f"Alert pending for users: {matched_users}")
        print(f"Filing: {company} | {form_type} | {filing_url}")
        print(f"S3 key: {s3_key}")

    return {"statusCode": 200}