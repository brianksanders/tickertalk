import re
import os
import glob
from bs4 import BeautifulSoup

PROSPECTUS_FORMS = {
    "S-1", "S-3", "S-4", "S-8", "S-11",
    "F-1", "F-3", "F-3ASR",
    "424B1", "424B2", "424B3", "424B4", "424B5",
    "POS AM"
}

EXHIBIT_FORMS = {"8-K", "6-K"}

WORD_LIMIT = 50000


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

    # Primary doc first
    if os.path.exists("primary-doc.html"):
        with open("primary-doc.html", "r", encoding="utf-8") as f:
            html = f.read()
        cleaned = clean_html(html)
        sections.append("=== PRIMARY DOCUMENT ===\n\n" + cleaned)

    # Exhibits in numerical order
    exhibit_files = sorted(glob.glob("exhibit-EX*.html"))
    for exhibit_file in exhibit_files:
        exhibit_name = exhibit_file.replace("exhibit-", "").replace(".html", "").replace("_", ".")
        with open(exhibit_file, "r", encoding="utf-8") as f:
            html = f.read()
        cleaned = clean_html(html)
        wc = word_count(cleaned)
        if wc > 10000:
            words = cleaned.split()
            cleaned = " ".join(words[:10000])
            cleaned += f"\n\n[NOTE: This exhibit has been truncated at 10,000 words. Full exhibit available at EDGAR.]"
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
        words = cleaned.split()
        cleaned = " ".join(words[:WORD_LIMIT])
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


if __name__ == "__main__":
    # Test with 8-K
    clean_filing("S-1", "cleaned-filing.txt")