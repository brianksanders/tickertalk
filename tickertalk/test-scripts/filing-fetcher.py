import requests
from bs4 import BeautifulSoup

USER_AGENT = "SecPoller/1.0 (bsanders.cello@gmail.com)" 
HEADERS = {"User-Agent": USER_AGENT}

INDEX_URL = "https://www.sec.gov/Archives/edgar/data/1018724/000101872426000012/0001018724-26-000012-index.htm"
BASE_URL = "https://www.sec.gov"

def get_primary_doc_url(index_url):
    response = requests.get(index_url, headers=HEADERS)
    response.raise_for_status()
    
    soup = BeautifulSoup(response.text, "html.parser")
    
    for table in soup.find_all("table", class_="tableFile"):
        if table.get("summary") == "Document Format Files":
            for row in table.find_all("tr"):
                cells = row.find_all("td")
                if cells and cells[0].get_text(strip=True) == "1":
                    link = cells[2].find("a")
                    if link:
                        href = link["href"]
                        if href.startswith("/ix?doc="):
                            href = href[len("/ix?doc="):]
                        return BASE_URL + href
    
    return None

def fetch_primary_doc(index_url):
    primary_url = get_primary_doc_url(index_url)
    if not primary_url:
        print("Could not find primary document.")
        return
    
    print(f"Primary document URL: {primary_url}")
    
    response = requests.get(primary_url, headers=HEADERS)
    response.raise_for_status()
    
    with open("primary-doc.html", "w", encoding="utf-8") as f:
        f.write(response.text)
    
    print("Saved to primary-doc.html")

if __name__ == "__main__":
    fetch_primary_doc(INDEX_URL)