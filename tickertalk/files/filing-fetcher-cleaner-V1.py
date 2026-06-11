import re
import os
import glob
import requests
from bs4 import BeautifulSoup

USER_AGENT = "SecPoller/1.0 (bsanders.cello@gmail.com)"
HEADERS = {"User-Agent": USER_AGENT}

INDEX_URL = "https://www.sec.gov/Archives/edgar/data/1018724/000101872426000012/0001018724-26-000012-index.htm"
FORM_TYPE = "8-K"
BASE_URL = "https://www.sec.gov"

PROSPECTUS_FORMS = {
    "S-1", "S-3", "S-4", "S-8", "S-11",
    "F-1", "F-3", "F-3ASR",
    "424B1", "424B2", "424B3", "424B4", "424B5",
    "POS AM"
}

EXHIBIT_FORMS = {"8-K", "6-K"}

WORD_LIMIT = 50000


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


def fetch_docs(index_url, form_type):
    primary_url, exhibit_urls = get_doc_urls(index_url, form_type)

    if not primary_url:
        print("Could not find primary document.")
        return False

    print(f"Primary document URL: {primary_url}")
    response = requests.get(primary_url, headers=HEADERS)
    response.raise_for_status()

    with open("primary-doc.html", "w", encoding="utf-8") as f:
        f.write(response.text)
    print("Saved primary-doc.html")

    for doc_type, url in exhibit_urls:
        print(f"Exhibit {doc_type}: {url}")
        response = requests.get(url, headers=HEADERS)
        response.raise_for_status()
        filename = f"exhibit-{doc_type.replace('-', '').replace('.', '_')}.html"
        with open(filename, "w", encoding="utf-8") as f:
            f.write(response.text)
        print(f"Saved {filename}")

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


def clean_standard(output_file):
    with open("primary-doc.html", "r", encoding="utf-8") as f:
        html = f.read()

    cleaned = clean_html(html)

    with open(output_file, "w", encoding="utf-8") as f:
        f.write(cleaned)

    print(f"Saved standard cleaned text to {output_file} ({word_count(cleaned)} words)")


def clean_8k(output_file):
    sections = []

    if os.path.exists("primary-doc.html"):
        with open("primary-doc.html", "r", encoding="utf-8") as f:
            html = f.read()
        cleaned = clean_html(html)
        sections.append("=== PRIMARY DOCUMENT ===\n\n" + cleaned)

    for exhibit_file in sorted(glob.glob("exhibit-EX*.html")):
        exhibit_name = exhibit_file.replace("exhibit-", "").replace(".html", "").replace("_", ".")
        with open(exhibit_file, "r", encoding="utf-8") as f:
            html = f.read()
        cleaned = clean_html(html)
        wc = word_count(cleaned)
        if wc > 10000:
            cleaned = " ".join(cleaned.split()[:10000])
            cleaned += "\n\n[NOTE: This exhibit has been truncated at 10,000 words. Full exhibit available at EDGAR.]"
        sections.append(f"=== EXHIBIT {exhibit_name} ===\n\n" + cleaned)

    combined = "\n\n".join(sections)

    with open(output_file, "w", encoding="utf-8") as f:
        f.write(combined)

    print(f"Saved 8-K cleaned text to {output_file} ({word_count(combined)} words)")


def clean_prospectus(output_file):
    with open("primary-doc.html", "r", encoding="utf-8") as f:
        html = f.read()

    cleaned = clean_html(html)
    wc = word_count(cleaned)
    truncated = False

    if wc > WORD_LIMIT:
        cleaned = " ".join(cleaned.split()[:WORD_LIMIT])
        truncated = True

    header = ""
    if truncated:
        header = f"[NOTE: THIS DOCUMENT HAS BEEN TRUNCATED AT {WORD_LIMIT} WORDS. THE ORIGINAL FILING CONTAINS APPROXIMATELY {wc} WORDS. MATERIAL INFORMATION MAY APPEAR IN SECTIONS NOT INCLUDED HERE.]\n\n"

    with open(output_file, "w", encoding="utf-8") as f:
        f.write(header + cleaned)

    print(f"Saved prospectus cleaned text to {output_file} ({min(wc, WORD_LIMIT)} words, truncated={truncated})")


def clean_filing(form_type, output_file):
    if form_type in EXHIBIT_FORMS:
        clean_8k(output_file)
    elif form_type in PROSPECTUS_FORMS:
        clean_prospectus(output_file)
    else:
        clean_standard(output_file)


# ── MAIN ─────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    success = fetch_docs(INDEX_URL, FORM_TYPE)
    if success:
        clean_filing(FORM_TYPE, "cleaned-filing.txt")