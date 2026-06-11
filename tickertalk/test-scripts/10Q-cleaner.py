import re
from bs4 import BeautifulSoup

def clean_10q(input_file, output_file):
    with open(input_file, "r", encoding="utf-8") as f:
        html = f.read()

    soup = BeautifulSoup(html, "lxml-xml")

    # Remove the ix:header block
    header = soup.find("ix:header")
    if header:
        header.decompose()
        print("Removed ix:header block")
    else:
        print("No ix:header found")

    # Extract text
    text = soup.get_text(separator="\n")

    # Normalize whitespace
    lines = [line.strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)

    # Fix separated parentheses: ( 2,817 ) -> (2,817)
    cleaned = re.sub(r'\(\s*([\d,]+)\s*\)', r'(\1)', cleaned)

    with open(output_file, "w", encoding="utf-8") as f:
        f.write(cleaned)

    print(f"Saved cleaned text to {output_file}")

if __name__ == "__main__":
    clean_10q("primary-doc.html", "cleaned-10q.txt")