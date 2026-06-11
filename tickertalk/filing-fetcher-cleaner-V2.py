import re
import requests
from bs4 import BeautifulSoup

USER_AGENT = "SecPoller/1.0 (bsanders.cello@gmail.com)"
HEADERS = {"User-Agent": USER_AGENT}

# The script accepts the standard index URL and transforms it internally
INDEX_URL = "https://www.sec.gov/Archives/edgar/data/1018724/000101872426000014/0001018724-26-000014-index.htm"
FORM_TYPE = "10-Q"

PROSPECTUS_FORMS = {
    "S-1", "S-3", "S-4", "S-8", "S-11",
    "F-1", "F-3", "F-3ASR",
    "424B1", "424B2", "424B3", "424B4", "424B5",
    "POS AM"
}

EXHIBIT_FORMS = {"8-K", "6-K"}
WORD_LIMIT = 50000


# ── EXTRACTOR & CLEANER ──────────────────────────────────────────────────────

def clean_html_content(html_str):
    # Fast regex purge of XBRL/XML envelopes if present inside the text body
    html_str = re.sub(r'</?(?:XBRL|XML|ix)[^>]*>', '', html_str, flags=re.IGNORECASE)
    
    soup = BeautifulSoup(html_str, "lxml")
    text = soup.get_text(separator="\n")
    
    lines = [line.strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    cleaned = re.sub(r'\(\s*([\d,]+)\s*\)', r'(\1)', cleaned)
    
    return cleaned


def word_count(text):
    return len(text.split())


def process_edgar_txt_file(index_url, form_type):
    """
    Transforms the endpoint to a single deterministic .txt file request,
    parses the raw legacy SGML document wrappers, and extracts the content blocks.
    """
    # 1. Deterministic text path conversion
    txt_url = index_url.replace('-index.htm', '.txt').replace('-index.html', '.txt')
    print(f"Fetching complete SGML dataset from: {txt_url}")
    
    response = requests.get(txt_url, headers=HEADERS)
    response.raise_for_status()
    raw_sgml = response.text
    
    # 2. Slice out every individual <DOCUMENT> block using regex
    doc_blocks = re.findall(r'<DOCUMENT>(.*?)</DOCUMENT>', raw_sgml, re.DOTALL | re.IGNORECASE)
    
    primary_text = None
    exhibits = {}
    
    for block in doc_blocks:
        # Extract metadata within the document wrapper
        type_match = re.search(r'<TYPE>([^\n\r]+)', block, re.IGNORECASE)
        if not type_match:
            continue
        doc_type = type_match.group(1).strip()
        
        # Isolate text segment payload
        text_match = re.search(r'<TEXT>(.*?)</TEXT>', block, re.DOTALL | re.IGNORECASE)
        if not text_match:
            continue
        raw_content = text_match.group(1).strip()
        
        # Avoid running heavy BeautifulSoup operations on uuencoded binary data attachments
        if doc_type.startswith('EX-') and form_type not in EXHIBIT_FORMS:
            continue
            
        # Separate primary documents from exhibits
        if doc_type == form_type and not primary_text:
            primary_text = clean_html_content(raw_content)
        elif form_type in EXHIBIT_FORMS and doc_type.startswith('EX-'):
            exhibits[doc_type] = clean_html_content(raw_content)
            
    return primary_text, exhibits


# ── WORKFLOW ROUTER ─────────────────────────────────────────────────────────

def compile_final_filing(form_type, primary_text, exhibits):
    if not primary_text:
        raise ValueError("Extraction failure: Could not find matching primary document type inside SGML wrapper.")
        
    # Scenario A: 8-K & 6-K Exhibit Stitching
    if form_type in EXHIBIT_FORMS:
        sections = [f"=== PRIMARY DOCUMENT ===\n\n{primary_text}"]
        
        for ex_type, ex_text in sorted(exhibits.items()):
            wc = word_count(ex_text)
            if wc > 10000:
                ex_text = " ".join(ex_text.split()[:10000])
                ex_text += "\n\n[NOTE: This exhibit has been truncated at 10,000 words. Full exhibit available at EDGAR.]"
            sections.append(f"=== EXHIBIT {ex_type} ===\n\n{ex_text}")
            
        return "\n\n".join(sections)
        
    # Scenario B: Prospectuses with 50,000 Word Cap
    elif form_type in PROSPECTUS_FORMS:
        wc = word_count(primary_text)
        if wc > WORD_LIMIT:
            truncated_text = " ".join(primary_text.split()[:WORD_LIMIT])
            return f"[NOTE: THIS DOCUMENT HAS BEEN TRUNCATED AT {WORD_LIMIT} WORDS. THE ORIGINAL FILING CONTAINS APPROXIMATELY {wc} WORDS. MATERIAL INFORMATION MAY APPEAR IN SECTIONS NOT INCLUDED HERE.]\n\n{truncated_text}"
        return primary_text
        
    # Scenario C: Fallback Standard Processing (Form 4s, 13Ds, 10-Qs)
    else:
        return primary_text


# ── MAIN EXECUTION ──────────────────────────────────────────────────────────

if __name__ == "__main__":
    try:
        # One web trip delivers the entire payload sequence
        primary, all_exhibits = process_edgar_txt_file(INDEX_URL, FORM_TYPE)
        
        # Route logic using the compiled text in-memory
        final_payload = compile_final_filing(FORM_TYPE, primary, all_exhibits)
        
        output_file = "cleaned-filing2.txt"
        with open(output_file, "w", encoding="utf-8") as f:
            f.write(final_payload)
            
        print(f"\nSuccess! Saved clean output package to {output_file} ({word_count(final_payload)} total words)")
        
    except Exception as e:
        print(f"Pipeline Execution Failed: {str(e)}")