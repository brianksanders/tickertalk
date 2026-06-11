import re
import os
import requests
from bs4 import BeautifulSoup

USER_AGENT = "SecPoller/1.0 (bsanders.cello@gmail.com)"
HEADERS = {"User-Agent": USER_AGENT}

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

OPENAI_MODEL = "gpt-5-nano"
OPENAI_URL = "https://api.openai.com/v1/chat/completions"


# ── EXTRACTOR & CLEANER ──────────────────────────────────────────────────────

def clean_html_content(html_str):
    html_str = re.sub(r'<ix:header[\s\S]*?</ix:header>', '', html_str, flags=re.IGNORECASE)
    
    soup = BeautifulSoup(html_str, "lxml")
    text = soup.get_text(separator="\n")
    
    lines = [line.strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    cleaned = re.sub(r'\(\s*([\d,]+)\s*\)', r'(\1)', cleaned)
    
    return cleaned


def word_count(text):
    return len(text.split())


def process_edgar_txt_file(index_url, form_type):
    txt_url = index_url.replace('-index.htm', '.txt').replace('-index.html', '.txt')
    print(f"Fetching complete SGML dataset from: {txt_url}")
    
    response = requests.get(txt_url, headers=HEADERS)
    response.raise_for_status()
    raw_sgml = response.text
    
    doc_blocks = raw_sgml.split('<DOCUMENT>')
    
    primary_text = None
    exhibits = {}
    
    for block in doc_blocks[1:]:
        block = block.split('</DOCUMENT>')[0]
        
        type_match = re.search(r'<TYPE>([^\n\r]+)', block, re.IGNORECASE)
        if not type_match:
            continue
        doc_type = type_match.group(1).strip().upper()
        
        text_start = block.find('<TEXT>')
        text_end = block.find('</TEXT>')
        
        if text_start == -1 or text_end == -1:
            text_start = block.lower().find('<text>')
            text_end = block.lower().find('</text>')
            
        if text_start == -1 or text_end == -1:
            continue
            
        raw_content = block[text_start+6:text_end].strip()
        
        if doc_type.startswith('EX-') and form_type not in EXHIBIT_FORMS:
            continue
            
        target_form = form_type.upper()
        if (doc_type == target_form or doc_type.startswith(f"{target_form}/A")) and not primary_text:
            primary_text = clean_html_content(raw_content)
        elif form_type in EXHIBIT_FORMS and doc_type.startswith('EX-'):
            exhibits[doc_type] = clean_html_content(raw_content)
            
    return primary_text, exhibits


# ── WORKFLOW ROUTER ─────────────────────────────────────────────────────────

def compile_final_filing(form_type, primary_text, exhibits):
    if not primary_text:
        raise ValueError(f"Extraction failure: Could not find a '{form_type}' document inside the SGML wrapper. Check if the URL points to a different form type.")
        
    if form_type in EXHIBIT_FORMS:
        sections = [f"=== PRIMARY DOCUMENT ===\n\n{primary_text}"]
        for ex_type, ex_text in sorted(exhibits.items()):
            wc = word_count(ex_text)
            if wc > 10000:
                ex_text = " ".join(ex_text.split()[:10000])
                ex_text += "\n\n[NOTE: This exhibit has been truncated at 10,000 words. Full exhibit available at EDGAR.]"
            sections.append(f"=== EXHIBIT {ex_type} ===\n\n{ex_text}")
        return "\n\n".join(sections)
        
    elif form_type in PROSPECTUS_FORMS:
        wc = word_count(primary_text)
        if wc > WORD_LIMIT:
            truncated_text = " ".join(primary_text.split()[:WORD_LIMIT])
            return f"[NOTE: THIS DOCUMENT HAS BEEN TRUNCATED AT {WORD_LIMIT} WORDS. THE ORIGINAL FILING CONTAINS APPROXIMATELY {wc} WORDS. MATERIAL INFORMATION MAY APPEAR IN SECTIONS NOT INCLUDED HERE.]\n\n{truncated_text}"
        return primary_text
        
    else:
        return primary_text


# ── SUMMARIZER ───────────────────────────────────────────────────────────────

def summarize_filing(filing_text, api_key):
    prompt = (
        "Summarize the following SEC filing in exactly 3 sentences. "
        "Then, on separate lines, state the diluted share count and diluted EPS. "
        "Then provide exactly 2 bullet points drawn from the Management's "
        "Discussion and Analysis (MD&A) section. "
        "Only use figures that appear in the filing text below.\n\n"
        f"FILING TEXT:\n{filing_text}"
    )
    
    payload = {
        "model": OPENAI_MODEL,
        "messages": [{"role": "user", "content": prompt}],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    
    print(f"Sending filing to {OPENAI_MODEL} for summarization...")
    response = requests.post(OPENAI_URL, headers=headers, json=payload, timeout=120)
    response.raise_for_status()
    data = response.json()
    
    return data["choices"][0]["message"]["content"]


# ── MAIN EXECUTION ──────────────────────────────────────────────────────────

if __name__ == "__main__":
    try:
        primary, all_exhibits = process_edgar_txt_file(INDEX_URL, FORM_TYPE)
        final_payload = compile_final_filing(FORM_TYPE, primary, all_exhibits)
        
        output_file = "cleaned-filing.txt"
        with open(output_file, "w", encoding="utf-8") as f:
            f.write(final_payload)
        print(f"\nSaved clean output package to {output_file} ({word_count(final_payload)} total words)")
        
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise ValueError("OPENAI_API_KEY not found in environment. Check the variable name.")
        
        summary = summarize_filing(final_payload, api_key)
        
        summary_file = "filing-summary.txt"
        with open(summary_file, "w", encoding="utf-8") as f:
            f.write(summary)
        print(f"Saved summary to {summary_file}")
        
    except Exception as e:
        print(f"Pipeline Execution Failed: {str(e)}")