import json
import os
import re
import time
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import pandas as pd
import requests


# ===== CONFIG =====
EXCEL_DIR = "excel"
CSV_DIR = "csv"
INPUT_EXCEL = "mac_lipstick_website_links.xlsx"
OUTPUT_FILE = "mac_lipstick.csv"
REQUEST_TIMEOUT = 30
USE_SELENIUM_FALLBACK = True
USE_BROWSER_FIRST = True
COLUMNS = ["page_url", "title", "ratings", "ratings_count", "pieces"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9,th;q=0.8",
    "Referer": "https://www.lazada.co.th/",
}


def choose_url_column(df):
    normalized = {str(c).strip().lower(): c for c in df.columns}
    preferred = [
        "url",
        "urls",
        "link",
        "links",
        "website",
        "web",
        "product_url",
        "page_url",
        "page url",
    ]

    for key in preferred:
        if key in normalized:
            return normalized[key]

    for col in df.columns:
        series = df[col].dropna().astype(str).str.strip()
        if not series.empty and series.str.contains(r"^https?://", regex=True).any():
            return col
    return None


def parse_pieces_from_text(text):
    if not text:
        return None
    m = re.search(
        r"(\d+(?:[\.,]\d+)?)\s*([kmb])?\s*(ชิ้น|pieces?|piece|sold)\b",
        str(text).lower(),
    )
    if not m:
        return None

    num = m.group(1).replace(",", "")
    suffix = (m.group(2) or "").upper()
    return f"{num}{suffix} ชิ้น"


def to_float(value):
    if value is None or value == "":
        return None
    m = re.search(r"\d+(?:\.\d+)?", str(value).replace(",", ""))
    return float(m.group(0)) if m else None


def to_int(value):
    if value is None or value == "":
        return None
    m = re.search(r"\d+", str(value).replace(",", ""))
    return int(m.group(0)) if m else None


def to_ajax_url(page_url):
    p = urlparse(page_url)
    qs = parse_qs(p.query)
    qs["ajax"] = ["true"]
    new_query = urlencode(qs, doseq=True)
    return urlunparse((p.scheme, p.netloc, p.path, "", new_query, ""))


def parse_json_response(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Fallback: recover first JSON object from mixed payload.
    first = text.find("{")
    last = text.rfind("}")
    if first >= 0 and last > first:
        candidate = text[first : last + 1]
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            return None
    return None


def fetch_lazada_items_from_url(session, page_url):
    ajax_url = to_ajax_url(page_url)
    r = session.get(ajax_url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    r.raise_for_status()

    data = parse_json_response(r.text)
    if not data:
        content_type = (r.headers.get("content-type") or "").lower()
        snippet = r.text[:140].replace("\n", " ")
        print(f"  warn: cannot parse JSON. content-type={content_type!r}")
        print(f"  warn: response starts with: {snippet!r}")
        return []

    return data.get("mods", {}).get("listItems", [])


def scrape_by_json(session, page_url):
    rows = []
    items = fetch_lazada_items_from_url(session, page_url)

    for item in items:
        title = item.get("name")
        rating = to_float(item.get("ratingScore"))
        rating_count = to_int(item.get("review"))
        pieces = parse_pieces_from_text(item.get("itemSoldCntShow"))

        # Skip if pieces/ชิ้น is missing.
        if not pieces:
            continue

        rows.append(
            {
                "page_url": page_url,
                "title": title,
                "ratings": rating,
                "ratings_count": rating_count,
                "pieces": pieces,
            }
        )
    return rows


def build_driver():
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service
    from webdriver_manager.chrome import ChromeDriverManager

    options = webdriver.ChromeOptions()
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    options.add_argument("--window-size=1400,900")
    return webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=options)


def get_first_text(parent, selectors):
    for sel in selectors:
        try:
            el = parent.find_element("css selector", sel)
            txt = (el.text or "").strip()
            if txt:
                return txt
        except Exception:
            continue
    return None


def scrape_by_selenium(driver, page_url):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC

    driver.get(page_url)
    time.sleep(3)

    card_selectors = [
        "[data-qa-locator='product-item']",
        ".Bm3ON",
        ".gridItem--Yd0sa",
    ]
    cards = []
    for sel in card_selectors:
        try:
            WebDriverWait(driver, 12).until(
                EC.presence_of_all_elements_located((By.CSS_SELECTOR, sel))
            )
            cards = driver.find_elements(By.CSS_SELECTOR, sel)
            if cards:
                break
        except Exception:
            continue

    rows = []
    for card in cards:
        card_text = (card.text or "").strip()
        pieces = parse_pieces_from_text(card_text)
        if not pieces:
            continue

        title = get_first_text(card, ["a[title]", "h2", "h3", ".RfADt a", "a"])
        if not title:
            try:
                title = card.find_element("css selector", "a").get_attribute("title")
            except Exception:
                title = None

        rating_txt = get_first_text(card, [".score", "[class*='rating']"])
        rating_count_txt = get_first_text(card, [".review-count", "[class*='review']"])

        # Fallback to card text, e.g. "(4919)"
        if not rating_count_txt:
            m = re.search(r"\(([\d,]+)\)", card_text)
            if m:
                rating_count_txt = m.group(1)

        rows.append(
            {
                "page_url": page_url,
                "title": title,
                "ratings": to_float(rating_txt),
                "ratings_count": to_int(rating_count_txt),
                "pieces": pieces,
            }
        )
    return rows


def main():
    os.makedirs(EXCEL_DIR, exist_ok=True)
    os.makedirs(CSV_DIR, exist_ok=True)

    input_path = os.path.join(EXCEL_DIR, INPUT_EXCEL)
    if not os.path.exists(input_path):
        input_path = INPUT_EXCEL

    df_links = pd.read_excel(input_path)
    url_col = choose_url_column(df_links)
    if not url_col:
        raise ValueError(
            "No URL column found. Please include one column with links (example: url/link/website)."
        )
    print(f"Using URL column: {url_col}")

    all_rows = []
    driver = None
    with requests.Session() as session:
        for i, page_url in enumerate(df_links[url_col].dropna().astype(str), start=1):
            try:
                print(f"[{i}] Scraping: {page_url}")
                rows = []
                if USE_BROWSER_FIRST:
                    if driver is None:
                        print("  info: starting browser mode (Selenium)...")
                        driver = build_driver()
                    rows = scrape_by_selenium(driver, page_url)
                    if not rows:
                        print("  warn: browser got 0 cards, trying JSON fallback...")
                        rows = scrape_by_json(session, page_url)
                else:
                    rows = scrape_by_json(session, page_url)
                    if not rows and USE_SELENIUM_FALLBACK:
                        if driver is None:
                            print("  info: starting Selenium fallback...")
                            driver = build_driver()
                        rows = scrape_by_selenium(driver, page_url)
                        print(f"  info: selenium kept {len(rows)} cards")

                print(f"  -> kept {len(rows)} cards")
                all_rows.extend(rows)
                time.sleep(1.2)
            except Exception as e:
                print(f"  !! error: {e}")

    if driver is not None:
        driver.quit()

    output_path = os.path.join(CSV_DIR, OUTPUT_FILE)
    out = pd.DataFrame(all_rows, columns=COLUMNS)
    out.to_csv(output_path, index=False, encoding="utf-8-sig")
    print(f"\nDone. Saved {len(out)} rows to {output_path}")


if __name__ == "__main__":
    main()
