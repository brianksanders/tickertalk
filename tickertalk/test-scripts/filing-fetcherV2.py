import requests
from bs4 import BeautifulSoup

USER_AGENT = "SecPoller/1.0 (bsanders.cello@gmail.com)"
HEADERS = {"User-Agent": USER_AGENT}

INDEX_URL = "https://www.sec.gov/Archives/edgar/data/1810560/000121390025045828/0001213900-25-045828-index.htm"
FORM_TYPE = "S-1"
BASE_URL = "https://www.sec.gov"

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
            elif form_type in ("8-K", "6-K") and doc_type.startswith("EX-"):
                exhibit_urls.append((doc_type, full_url))

    return primary_url, exhibit_urls


def fetch_docs(index_url, form_type):
    primary_url, exhibit_urls = get_doc_urls(index_url, form_type)

    if not primary_url:
        print("Could not find primary document.")
        return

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


if __name__ == "__main__":
    fetch_docs(INDEX_URL, FORM_TYPE)