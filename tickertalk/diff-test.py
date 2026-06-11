import re
import sys

ANCHOR = "UNITED STATES"  # or use "SECURITIES AND EXCHANGE COMMISSION"

def normalize(path):
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    
    # Anchor: discard everything before the filing proper starts
    idx = text.find(ANCHOR)
    if idx == -1:
        print(f"  WARNING: anchor '{ANCHOR}' not found in {path} — using whole file")
    else:
        text = text[idx:]
    
    # Reduce to lowercase alphanumeric run only
    return re.sub(r'[^a-z0-9]', '', text.lower())

def main(path_a, path_b):
    a = normalize(path_a)
    b = normalize(path_b)
    
    print(f"{path_a}: {len(a)} alphanumeric chars (post-anchor)")
    print(f"{path_b}: {len(b)} alphanumeric chars (post-anchor)")
    
    if a == b:
        print("\nIDENTICAL — substantive content matches. The word-count gap was tokenization noise.")
        return
    
    print("\nDIFFERENT — content is not identical. Locating first divergence...")
    
    # Find first mismatch position
    minlen = min(len(a), len(b))
    diverge = next((i for i in range(minlen) if a[i] != b[i]), minlen)
    
    ctx = 80
    print(f"\nFirst divergence at alphanumeric char {diverge} of {minlen} common.")
    print(f"  {path_a}: ...{a[max(0,diverge-ctx):diverge+ctx]}...")
    print(f"  {path_b}: ...{b[max(0,diverge-ctx):diverge+ctx]}...")
    
    if len(a) != len(b):
        longer = path_a if len(a) > len(b) else path_b
        print(f"\n{longer} has {abs(len(a)-len(b))} extra alphanumeric chars.")

if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python diffcheck.py <file_a> <file_b>")
        sys.exit(1)
    main(sys.argv[1], sys.argv[2])