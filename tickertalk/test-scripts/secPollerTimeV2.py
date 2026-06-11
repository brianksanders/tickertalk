import requests
import xml.etree.ElementTree as ET
import time
import re
import os
import json
from datetime import datetime, timezone
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

# --- Config ---
FEED_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&output=atom"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
USER_AGENT = "SecPoller/1.0 (bsanders.cello@gmail.com)"

SEEN_ACC_FILE = "seen_accessions_test.txt"
HITS_FILE = "filing_hits_test.jsonl"
OUTBOUND_QUEUE_FILE = "outbound_events_test.jsonl"

POLL_INTERVAL = 1  # seconds

# Feed polling should fail fast so slow SEC responses do not freeze the heartbeat.
FEED_CONNECT_TIMEOUT = 2
FEED_READ_TIMEOUT = 4

# Ticker dictionary can tolerate a longer timeout because it only runs at startup.
TICKER_CONNECT_TIMEOUT = 5
TICKER_READ_TIMEOUT = 20

ATOM_NS = "http://www.w3.org/2005/Atom"


def utc_now():
    return datetime.now(timezone.utc)


def iso_z(dt):
    """Return UTC ISO-8601 with Z suffix, or None."""
    if dt is None:
        return None

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def seconds_between(start_dt, end_dt):
    """Return seconds from start_dt to end_dt, or None if either is missing/unparseable."""
    if not start_dt or not end_dt:
        return None

    try:
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=timezone.utc)

        return round(
            (end_dt.astimezone(timezone.utc) - start_dt.astimezone(timezone.utc)).total_seconds(),
            2,
        )
    except Exception:
        return None


def load_ticker_dictionary():
    headers = {"User-Agent": USER_AGENT}
    response = requests.get(
        TICKERS_URL,
        headers=headers,
        timeout=(TICKER_CONNECT_TIMEOUT, TICKER_READ_TIMEOUT),
    )
    response.raise_for_status()
    data = response.json()

    cik_to_tickers = defaultdict(list)
    for entry in data.values():
        cik = str(entry["cik_str"]).zfill(10)
        ticker = entry["ticker"]
        cik_to_tickers[cik].append(ticker)

    print(f"Loaded ticker dictionary: {len(cik_to_tickers)} unique CIKs.", flush=True)
    return dict(cik_to_tickers)


def load_seen_accessions():
    if not os.path.exists(SEEN_ACC_FILE):
        return set()

    with open(SEEN_ACC_FILE, "r", encoding="utf-8") as f:
        return set(line.strip() for line in f if line.strip())


def save_accession(acc_number):
    with open(SEEN_ACC_FILE, "a", encoding="utf-8") as f:
        f.write(acc_number + "\n")
        f.flush()
        os.fsync(f.fileno())


def parse_edgar_timestamp(ts_str):
    """Parse EDGAR ISO-8601 timestamp, e.g. 2026-05-07T14:28:11-04:00."""
    if not ts_str:
        return None

    try:
        return datetime.fromisoformat(ts_str)
    except ValueError:
        return None


def append_jsonl(path, payload):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(payload, separators=(",", ":")) + "\n")
        f.flush()
        os.fsync(f.fileno())


def queue_outbound_event(payload):
    """
    Local durable handoff queue.

    Local testing only. This writes the exact payload that can later be forwarded
    to SQS/EventBridge/Lambda by a separate sender process.
    """
    append_jsonl(OUTBOUND_QUEUE_FILE, payload)


def extract_cik_and_company(entry):
    title_el = entry.find(f"{{{ATOM_NS}}}title")
    cik, company = None, None

    if title_el is not None and title_el.text:
        text = title_el.text.strip()

        cik_match = re.search(r"\((\d+)\)", text)
        if cik_match:
            cik = cik_match.group(1)

        company_match = re.search(r" - (.+?)\s*\(\d+\)", text)
        if company_match:
            company = company_match.group(1).strip()

    return cik, company


def extract_acc_number(entry):
    id_el = entry.find(f"{{{ATOM_NS}}}id")

    if id_el is not None and id_el.text:
        match = re.search(r"accession-number=(.+)$", id_el.text)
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


def extract_atom_entry_updated_time(entry):
    """Extract the Atom entry <updated> field."""
    updated_el = entry.find(f"{{{ATOM_NS}}}updated")

    if updated_el is not None and updated_el.text:
        return parse_edgar_timestamp(updated_el.text.strip())

    return None


def extract_sec_acceptance_time(entry):
    """
    Try to extract a true SEC acceptance time if it is explicitly present.

    The Atom <updated> timestamp is logged separately as atom_entry_updated_time.
    If no explicit acceptance timestamp is present in the feed entry, this returns None.
    """
    possible_text = []

    for tag in ("summary", "content"):
        el = entry.find(f"{{{ATOM_NS}}}{tag}")
        if el is not None and el.text:
            possible_text.append(el.text)

    text = " ".join(possible_text)

    patterns = [
        r"Accepted:\s*([0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2})",
        r"Acceptance Date(?:time)?:\s*([0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2})",
        r"Acceptance\s+Date:\s*([0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}:[0-9]{2}:[0-9]{2})",
    ]

    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            raw = match.group(1).replace(" ", "T")
            try:
                # If the feed gives no timezone, keep it as naive.
                # seconds_between()/iso_z() will treat naive values as UTC rather than inventing Eastern.
                return datetime.fromisoformat(raw)
            except ValueError:
                return None

    return None


def fetch_feed():
    """Fetch the Atom feed and return XML plus request diagnostics."""
    request_started_utc = utc_now()
    request_started_monotonic = time.monotonic()

    timestamp = int(time.time() * 1000)
    url = f"{FEED_URL}&_={timestamp}"

    headers = {
        "User-Agent": USER_AGENT,
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }

    response = requests.get(
        url,
        headers=headers,
        timeout=(FEED_CONNECT_TIMEOUT, FEED_READ_TIMEOUT),
    )

    response_received_utc = utc_now()
    response_ms = round((time.monotonic() - request_started_monotonic) * 1000, 2)

    response.raise_for_status()

    return {
        "xml_text": response.text,
        "request_url": url,
        "request_started_utc": request_started_utc,
        "response_received_utc": response_received_utc,
        "response_ms": response_ms,
        "http_status_code": response.status_code,
        "response_bytes": len(response.content),
    }


def parse_feed(xml_text):
    """Parse feed-level updated time plus entries."""
    root = ET.fromstring(xml_text)

    atom_feed_updated_time = None
    updated_el = root.find(f"{{{ATOM_NS}}}updated")
    if updated_el is not None and updated_el.text:
        atom_feed_updated_time = parse_edgar_timestamp(updated_el.text.strip())

    entries = root.findall(f"{{{ATOM_NS}}}entry")
    return atom_feed_updated_time, entries


def build_payload(
    cik,
    company,
    form_type,
    link,
    tickers,
    accession_number,
    sec_acceptance_time,
    atom_entry_updated_time,
    atom_feed_updated_time,
    request_started_utc,
    response_received_utc,
    system_hit_utc,
    response_ms,
    http_status_code,
    response_bytes,
):
    return {
        "accession_number": accession_number,
        "cik": cik,
        "company": company,
        "form_type": form_type,
        "filing_url": link,
        "tickers": tickers,

        # Raw timestamps
        "sec_acceptance_time": iso_z(sec_acceptance_time),
        "atom_entry_updated_time": iso_z(atom_entry_updated_time),
        "atom_feed_updated_time": iso_z(atom_feed_updated_time),
        "request_started_utc": iso_z(request_started_utc),
        "response_received_utc": iso_z(response_received_utc),
        "system_hit_utc": iso_z(system_hit_utc),

        # HTTP/request diagnostics
        "response_ms": response_ms,
        "http_status_code": http_status_code,
        "response_bytes": response_bytes,

        # Lag breakdowns
        "acceptance_to_atom_entry_seconds": seconds_between(sec_acceptance_time, atom_entry_updated_time),
        "acceptance_to_system_hit_seconds": seconds_between(sec_acceptance_time, system_hit_utc),
        "atom_entry_to_system_hit_seconds": seconds_between(atom_entry_updated_time, system_hit_utc),
        "atom_feed_to_system_hit_seconds": seconds_between(atom_feed_updated_time, system_hit_utc),
        "request_start_to_system_hit_seconds": seconds_between(request_started_utc, system_hit_utc),
        "response_to_system_hit_seconds": seconds_between(response_received_utc, system_hit_utc),
    }


def log_hit(payload):
    append_jsonl(HITS_FILE, payload)

    atom_lag = payload.get("atom_entry_to_system_hit_seconds")
    feed_lag = payload.get("atom_feed_to_system_hit_seconds")
    acceptance_lag = payload.get("acceptance_to_system_hit_seconds")
    response_ms = payload.get("response_ms")

    atom_lag_str = f"{atom_lag}s atom-entry→hit" if atom_lag is not None else "atom-entry→hit unknown"
    feed_lag_str = f"{feed_lag}s atom-feed→hit" if feed_lag is not None else "atom-feed→hit unknown"
    acceptance_lag_str = (
        f"{acceptance_lag}s acceptance→hit"
        if acceptance_lag is not None
        else "acceptance→hit unavailable"
    )

    print(
        f"[{payload['system_hit_utc']}] {payload['company']} | {payload['form_type']} | "
        f"Tickers: {', '.join(payload['tickers'])} | "
        f"{atom_lag_str} | {feed_lag_str} | {acceptance_lag_str} | response={response_ms}ms",
        flush=True,
    )


def process_feed_result(feed_result, ticker_dict, seen):
    atom_feed_updated_time, entries = parse_feed(feed_result["xml_text"])

    for entry in entries:
        acc = extract_acc_number(entry)
        if not acc or acc in seen:
            continue

        system_hit_utc = utc_now()

        cik, company = extract_cik_and_company(entry)
        form_type = extract_form_type(entry)
        link = extract_link(entry)
        sec_acceptance_time = extract_sec_acceptance_time(entry)
        atom_entry_updated_time = extract_atom_entry_updated_time(entry)

        cik_padded = cik.zfill(10) if cik else None
        tickers = ticker_dict.get(cik_padded, [])

        # Preserve current behavior: don't log/send entries without tickers.
        if not tickers:
            seen.add(acc)
            save_accession(acc)
            continue

        payload = build_payload(
            cik=cik,
            company=company,
            form_type=form_type,
            link=link,
            tickers=tickers,
            accession_number=acc,
            sec_acceptance_time=sec_acceptance_time,
            atom_entry_updated_time=atom_entry_updated_time,
            atom_feed_updated_time=atom_feed_updated_time,
            request_started_utc=feed_result["request_started_utc"],
            response_received_utc=feed_result["response_received_utc"],
            system_hit_utc=system_hit_utc,
            response_ms=feed_result["response_ms"],
            http_status_code=feed_result["http_status_code"],
            response_bytes=feed_result["response_bytes"],
        )

        # Safer local-test order: write first, then mark seen.
        log_hit(payload)
        queue_outbound_event(payload)

        seen.add(acc)
        save_accession(acc)


def main():
    print("Starting SEC EDGAR poller [TEST MODE - full timing diagnostics enabled]...", flush=True)

    ticker_dict = load_ticker_dictionary()
    seen = load_seen_accessions()
    print(f"Loaded {len(seen)} previously seen accession numbers.", flush=True)

    executor = ThreadPoolExecutor(max_workers=1)
    in_flight = None
    in_flight_started_at = None

    skipped_tick_count = 0
    last_skip_log_time = 0

    while True:
        loop_started = time.monotonic()

        try:
            # If there is no active SEC request, start one.
            if in_flight is None:
                in_flight = executor.submit(fetch_feed)
                in_flight_started_at = time.monotonic()

            # If the request is done, process it immediately.
            elif in_flight.done():
                try:
                    feed_result = in_flight.result()
                    process_feed_result(feed_result, ticker_dict, seen)

                except requests.RequestException as e:
                    print(f"[{datetime.now()}] Request error: {e}", flush=True)

                except ET.ParseError as e:
                    print(f"[{datetime.now()}] XML parse error: {e}", flush=True)

                except Exception as e:
                    print(f"[{datetime.now()}] Unexpected feed-processing error: {e}", flush=True)

                finally:
                    in_flight = None
                    in_flight_started_at = None

            # If the request is still pending, do not start another.
            else:
                skipped_tick_count += 1

                # Avoid log spam. This gives visibility without burying hit logs.
                now = time.monotonic()
                if now - last_skip_log_time >= 30:
                    age = round(now - in_flight_started_at, 2) if in_flight_started_at else "unknown"
                    print(
                        f"[{datetime.now()}] Feed request still pending; skipped ticks={skipped_tick_count}; "
                        f"in-flight age={age}s",
                        flush=True,
                    )
                    last_skip_log_time = now

        except Exception as e:
            print(f"[{datetime.now()}] Unexpected poller-loop error: {e}", flush=True)

            # Reset request state if the outer loop itself gets weird.
            in_flight = None
            in_flight_started_at = None

        elapsed = time.monotonic() - loop_started
        sleep_for = max(0, POLL_INTERVAL - elapsed)
        time.sleep(sleep_for)


if __name__ == "__main__":
    main()

