import json
import os
import re
import time
from urllib.parse import quote_plus

import pandas as pd
import requests
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager


REFERENCE_TARGETS = [
    {
        "platform": "Reference",
        "type": "reference",
        "url": "https://th.my-best.com/48815?utm_source=chatgpt.com",
    },
    {
        "platform": "Reference",
        "type": "reference",
        "url": "https://shopee.co.th/blog/lipstick-brands/",
    },
    {
        "platform": "Reference",
        "type": "reference",
        "url": "https://shopee.co.th/blog/update-hottest-lipstick/",
    },
    {
        "platform": "Reference",
        "type": "reference",
        "url": "https://in.bestreviews.guide/thailand-lipsticks?utm_source=chatgpt.com",
    },
]

LAZADA_MAX_PAGE = 60
SHOPEE_MAX_PAGE = 16
DEFAULT_BRANDS = ["maybelline", "loreal", "revlon", "romand", "3ce", "mac"]

STANDARD_COLUMNS = [
    "product_name",
    "price",
    "brand",
    "rating",
    "sold_count",
    "shop_name",
]


def should_skip_target(target):
    platform = (target.get("platform") or "").lower()
    if "shopee" in platform and os.getenv("SKIP_SHOPEE", "").strip() == "1":
        return True
    if "lazada" in platform and os.getenv("SKIP_LAZADA", "").strip() == "1":
        return True
    return False


def get_brand_keywords():
    raw = os.getenv("BRAND_KEYWORDS", "").strip()
    if not raw:
        return DEFAULT_BRANDS
    items = [x.strip().lower() for x in raw.split(",")]
    return [x for x in items if x]


def build_lazada_targets():
    targets = []
    for page in range(1, LAZADA_MAX_PAGE + 1):
        targets.append(
            {
                "platform": "Lazada Thailand",
                "type": "products",
                "query": "lipstick",
                "url": f"https://www.lazada.co.th/catalog/?q=lipstick&page={page}",
            }
        )

    # Related brand pages (first page per brand keyword).
    for brand in get_brand_keywords():
        brand_q = quote_plus(f"{brand} lipstick")
        targets.append(
            {
                "platform": "Lazada Thailand",
                "type": "products",
                "query": f"{brand} lipstick",
                "url": f"https://www.lazada.co.th/catalog/?q={brand_q}&page=1",
            }
        )
    return targets


def build_driver():
    options = webdriver.ChromeOptions()
    options.add_argument("--start-maximized")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)

    # Optional: reuse your personal Chrome session to reduce anti-bot blocks.
    # Example:
    # set CHROME_USER_DATA_DIR=C:\Users\USER\AppData\Local\Google\Chrome\User Data
    # set CHROME_PROFILE_DIR=Default
    user_data_dir = os.getenv("CHROME_USER_DATA_DIR", "").strip()
    profile_dir = os.getenv("CHROME_PROFILE_DIR", "").strip()
    if user_data_dir:
        options.add_argument(f"--user-data-dir={user_data_dir}")
    if profile_dir:
        options.add_argument(f"--profile-directory={profile_dir}")

    return webdriver.Chrome(
        service=Service(ChromeDriverManager().install()),
        options=options,
    )


def parse_number(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)

    text = str(value).strip().replace(",", "")
    if not text:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def normalize_brand(name, fallback):
    if fallback:
        return str(fallback).strip()
    if not name:
        return ""
    # Use first token as rough brand fallback when explicit brand key is absent.
    token = str(name).strip().split(" ")[0]
    return token[:40]


def find_json_payloads(driver):
    payloads = []
    scripts = driver.find_elements(By.TAG_NAME, "script")
    for script in scripts:
        raw = (script.get_attribute("innerHTML") or "").strip()
        if not raw:
            continue

        # Exact JSON scripts
        if raw.startswith("{") or raw.startswith("["):
            try:
                payloads.append(json.loads(raw))
            except json.JSONDecodeError:
                pass

        # Embedded JS object assignment (fallback).
        for match in re.findall(r"(\{.*?\"listItems\".*?\})", raw, re.DOTALL):
            try:
                payloads.append(json.loads(match))
            except json.JSONDecodeError:
                continue
    return payloads


def extract_ld_json_objects(driver):
    objs = []
    scripts = driver.find_elements(By.CSS_SELECTOR, "script[type='application/ld+json']")
    for script in scripts:
        raw = (script.get_attribute("innerHTML") or "").strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                objs.extend(parsed)
            else:
                objs.append(parsed)
        except json.JSONDecodeError:
            continue
    return objs


def walk_objects(payload):
    if isinstance(payload, dict):
        yield payload
        for v in payload.values():
            yield from walk_objects(v)
    elif isinstance(payload, list):
        for v in payload:
            yield from walk_objects(v)


def rows_from_ld_json(driver):
    rows = []
    for root in extract_ld_json_objects(driver):
        for obj in walk_objects(root):
            if not isinstance(obj, dict):
                continue

            name = (obj.get("name") or "").strip() if isinstance(obj.get("name"), str) else ""
            url = (obj.get("url") or "").strip() if isinstance(obj.get("url"), str) else ""
            if not name or not url:
                continue
            if "/products/" not in url and "/pdp-" not in url:
                continue

            offers = obj.get("offers")
            rating_obj = obj.get("aggregateRating")

            price = None
            if isinstance(offers, dict):
                price = parse_number(offers.get("price"))
            rating = None
            reviews = None
            if isinstance(rating_obj, dict):
                rating = parse_number(rating_obj.get("ratingValue"))
                reviews = parse_number(rating_obj.get("reviewCount") or rating_obj.get("ratingCount"))

            rows.append(
                {
                    "platform": "Lazada Thailand",
                    "category": "lipstick",
                    "brand": normalize_brand(name, ""),
                    "product_name": name,
                    "price": price,
                    "rating_score": rating,
                    "review_count": reviews,
                    "sold_count": None,
                    "shop_name": "",
                    "product_url": url,
                }
            )
    return unique_rows(rows)


def parse_price_from_text(text):
    matches = re.findall(r"(?:฿|thb\s*)\s*([0-9][0-9,]*(?:\.\d+)?)", text, re.IGNORECASE)
    if not matches:
        return None
    return parse_number(matches[0])


def parse_rating_from_text(text):
    match = re.search(r"([0-5](?:\.\d+)?)\s*(?:/5|out of 5|ดาว)", text, re.IGNORECASE)
    if not match:
        return None
    return parse_number(match.group(1))


def parse_sold_from_text(text):
    patterns = [
        r"([0-9][0-9,]*(?:\.\d+)?)\s*(?:sold|ขายแล้ว)",
        r"ขายไปแล้ว\s*([0-9][0-9,]*(?:\.\d+)?)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return parse_number(match.group(1))
    return None


def parse_reviews_from_text(text):
    patterns = [
        r"([0-9][0-9,]*)\s*(?:reviews|review)",
        r"([0-9][0-9,]*)\s*(?:ratings|rating)",
        r"([0-9][0-9,]*)\s*รีวิว",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return parse_number(match.group(1))
    return None


def unique_rows(rows):
    dedup = {}
    for row in rows:
        key = (row.get("platform") or "", row.get("product_url") or "", row.get("product_name") or "")
        if key not in dedup:
            dedup[key] = row
    return list(dedup.values())


def quick_scroll(driver, rounds=5, wait_sec=1.2):
    last = 0
    for _ in range(rounds):
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(wait_sec)
        height = driver.execute_script("return document.body.scrollHeight")
        if height == last:
            break
        last = height


def maybe_manual_bypass(driver, platform, url):
    page_text = (driver.page_source or "").lower()
    blocked = (
        ("captcha" in page_text)
        or ("verify" in page_text and "human" in page_text)
        or ("punish?x5secdata" in page_text)
        or ("error\":90309999" in page_text)
    )

    if not blocked:
        return False

    print(f"{platform}: anti-bot detected. Solve challenge manually in browser, then press Enter.")
    print(f"Current URL: {driver.current_url}")
    input("Press Enter after manual verification/login is complete... ")
    driver.get(url)
    time.sleep(3)
    return True


def scrape_lazada_dom(driver):
    # First try structured metadata; this is often present even when visible DOM is obfuscated.
    ld_rows = rows_from_ld_json(driver)
    if ld_rows:
        return ld_rows

    rows = []
    quick_scroll(driver, rounds=8, wait_sec=1.3)

    links = driver.find_elements(By.CSS_SELECTOR, "a[href*='/products/']")
    seen = set()
    for link in links:
        href = (link.get_attribute("href") or "").strip()
        if not href or href in seen:
            continue
        seen.add(href)

        title = (link.get_attribute("title") or link.text or "").strip()
        blob = ""
        try:
            blob = (link.find_element(By.XPATH, "./ancestor::*[self::div or self::li][1]").text or "").strip()
        except Exception:
            blob = title

        rows.append(
            {
                "platform": "Lazada Thailand",
                "category": "lipstick",
                "brand": normalize_brand(title, ""),
                "product_name": title or "Unknown product",
                "price": parse_price_from_text(blob),
                "rating_score": parse_rating_from_text(blob),
                "review_count": parse_reviews_from_text(blob),
                "sold_count": parse_sold_from_text(blob),
                "shop_name": "",
                "product_url": href,
            }
        )

    return unique_rows(rows)


def enrich_lazada_unknown_rows(driver, rows, max_rows=80):
    enriched = []
    target_rows = rows[:max_rows]

    for row in target_rows:
        needs_name = not (row.get("product_name") or "").strip() or row.get("product_name") == "Unknown product"
        needs_price = row.get("price") is None
        needs_rating = row.get("rating_score") is None

        if not (needs_name or needs_price or needs_rating):
            enriched.append(row)
            continue

        url = (row.get("product_url") or "").strip()
        if not url:
            enriched.append(row)
            continue

        try:
            driver.get(url)
            WebDriverWait(driver, 15).until(
                lambda d: d.execute_script("return document.readyState") == "complete"
            )
            time.sleep(1.0)

            # Title: prefer OG metadata then page title.
            if needs_name:
                title = ""
                try:
                    title = (driver.find_element(By.CSS_SELECTOR, "meta[property='og:title']").get_attribute("content") or "").strip()
                except Exception:
                    pass
                if not title:
                    title = (driver.title or "").strip()
                    title = re.sub(r"\s*\|\s*Lazada.*$", "", title, flags=re.IGNORECASE).strip()
                if title:
                    row["product_name"] = title
                    row["brand"] = normalize_brand(title, row.get("brand"))

            # Pull text blob once for basic pattern extraction.
            text_blob = (driver.find_element(By.TAG_NAME, "body").text or "").strip()

            if needs_price:
                price = parse_price_from_text(text_blob)
                if price is not None:
                    row["price"] = price

            if needs_rating:
                rating = parse_rating_from_text(text_blob)
                if rating is not None:
                    row["rating_score"] = rating

            if row.get("review_count") is None:
                row["review_count"] = parse_reviews_from_text(text_blob)
            if row.get("sold_count") is None:
                row["sold_count"] = parse_sold_from_text(text_blob)
        except Exception:
            pass

        enriched.append(row)

    if len(rows) > max_rows:
        enriched.extend(rows[max_rows:])
    return enriched


def scrape_shopee_dom(driver):
    rows = []
    quick_scroll(driver, rounds=8, wait_sec=1.3)

    links = driver.find_elements(By.CSS_SELECTOR, "a[href*='-i.'], a[href*='/product/']")
    seen = set()
    for link in links:
        href = (link.get_attribute("href") or "").strip()
        if not href or href in seen:
            continue
        seen.add(href)

        title = (link.get_attribute("title") or link.text or "").strip()
        blob = ""
        try:
            blob = (link.find_element(By.XPATH, "./ancestor::*[self::div or self::li][1]").text or "").strip()
        except Exception:
            blob = title

        rows.append(
            {
                "platform": "Shopee Thailand",
                "category": "lipstick",
                "brand": normalize_brand(title, ""),
                "product_name": title or "Unknown product",
                "price": parse_price_from_text(blob),
                "rating_score": parse_rating_from_text(blob),
                "review_count": parse_reviews_from_text(blob),
                "sold_count": parse_sold_from_text(blob),
                "shop_name": "",
                "product_url": href,
            }
        )

    return unique_rows(rows)


def parse_lazada_item(item):
    product_url = item.get("productUrl") or ""
    if product_url and product_url.startswith("//"):
        product_url = f"https:{product_url}"
    elif product_url and product_url.startswith("/"):
        product_url = f"https://www.lazada.co.th{product_url}"

    return {
        "platform": "Lazada Thailand",
        "category": "lipstick",
        "brand": normalize_brand(item.get("name"), item.get("brandName")),
        "product_name": item.get("name") or "",
        "price": parse_number(item.get("price")),
        "rating_score": parse_number(item.get("ratingScore")),
        "review_count": parse_number(item.get("review")),
        "sold_count": parse_number(item.get("itemSoldCntShow")),
        "shop_name": item.get("sellerName") or "",
        "product_url": product_url,
    }


def parse_shopee_item(item):
    shop_id = item.get("shopid")
    item_id = item.get("itemid")
    if shop_id and item_id:
        product_url = f"https://shopee.co.th/product/{shop_id}/{item_id}"
    else:
        slug = quote_plus((item.get("name") or "lipstick").strip())
        product_url = f"https://shopee.co.th/search?keyword={slug}"

    rating = None
    item_rating = item.get("item_rating")
    if isinstance(item_rating, dict):
        rating = parse_number(item_rating.get("rating_star"))
    if rating is None:
        rating = parse_number(item.get("rating_star"))

    raw_price = item.get("price") if item.get("price") is not None else item.get("price_min")
    price = parse_number(raw_price)
    if price and price > 100000:
        price = round(price / 100000, 2)

    return {
        "platform": "Shopee Thailand",
        "category": "lipstick",
        "brand": normalize_brand(item.get("name"), item.get("brand")),
        "product_name": item.get("name") or "",
        "price": price,
        "rating_score": rating,
        "review_count": parse_number(item.get("cmt_count")),
        "sold_count": parse_number(item.get("historical_sold") or item.get("sold")),
        "shop_name": str(item.get("shop_name") or ""),
        "shop_location": str(item.get("shop_location") or ""),
        "seller_id": str(item.get("shopid") or ""),
        "product_url": product_url,
    }


def collect_items_from_payload(payload, lazada_items, shopee_items):
    if isinstance(payload, dict):
        if isinstance(payload.get("listItems"), list):
            lazada_items.extend(payload["listItems"])

        if isinstance(payload.get("items"), list):
            for i in payload["items"]:
                if isinstance(i, dict) and (
                    "itemid" in i or "historical_sold" in i or "item_rating" in i
                ):
                    shopee_items.append(i)

        # Some Shopee payloads use item_basic inside sections.
        item_basic = payload.get("item_basic")
        if isinstance(item_basic, dict):
            shopee_items.append(item_basic)

        for value in payload.values():
            collect_items_from_payload(value, lazada_items, shopee_items)
    elif isinstance(payload, list):
        for value in payload:
            collect_items_from_payload(value, lazada_items, shopee_items)


def scrape_products(driver, url, platform):
    records = []
    try:
        driver.get(url)
        WebDriverWait(driver, 25).until(
            lambda d: d.execute_script("return document.readyState") == "complete"
        )
        time.sleep(4)
    except Exception:
        print(f"{platform}: page load failed: {url}")
        return records

    maybe_manual_bypass(driver, platform, url)

    lazada_items = []
    shopee_items = []
    for payload in find_json_payloads(driver):
        collect_items_from_payload(payload, lazada_items, shopee_items)

    if "lazada" in platform.lower():
        for item in lazada_items:
            records.append(parse_lazada_item(item))
    elif "shopee" in platform.lower():
        for item in shopee_items:
            records.append(parse_shopee_item(item))

    # Fallback to DOM extraction when embedded JSON is blocked/obfuscated.
    if not records and "lazada" in platform.lower():
        records = scrape_lazada_dom(driver)
        if records:
            records = enrich_lazada_unknown_rows(driver, records)
    if not records and "shopee" in platform.lower():
        records = scrape_shopee_dom(driver)

    return unique_rows(records)


def _build_shopee_api_headers():
    headers = {
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/145.0.0.0 Safari/537.36"
        ),
        "accept": "application/json, text/plain, */*",
        "referer": "https://shopee.co.th/list/lipstick",
        "x-api-source": "pc",
    }

    cookie = os.getenv("SHOPEE_COOKIE", "").strip()
    if cookie:
        headers["cookie"] = cookie
        csrftoken = ""
        for part in cookie.split(";"):
            piece = part.strip()
            if piece.startswith("csrftoken="):
                csrftoken = piece.split("=", 1)[1]
                break
        if csrftoken:
            headers["x-csrftoken"] = csrftoken
    return headers


def fetch_shopee_curated_search_api(keyword="lipstick", limit=60, offset=0):
    if os.getenv("SKIP_SHOPEE", "").strip() == "1":
        return []

    url = "https://shopee.co.th/api/v4/search/curated_search"
    params = {
        "keyword": keyword,
        "limit": str(limit),
        "offset": str(offset),
    }
    headers = _build_shopee_api_headers()

    try:
        response = requests.get(url, params=params, headers=headers, timeout=25)
        if response.status_code != 200:
            print(f"Shopee curated API blocked: {response.status_code}")
            return []
        payload = response.json()
    except Exception:
        return []

    # Common shapes seen across deployments:
    # - {"items":[{"item_basic":{...}}, ...]}
    # - {"data":{"items":[...]}}
    items = payload.get("items") or []
    if not items and isinstance(payload.get("data"), dict):
        items = payload["data"].get("items") or []

    rows = []
    for entry in items:
        item = None
        if isinstance(entry, dict):
            item = entry.get("item_basic") if isinstance(entry.get("item_basic"), dict) else entry
        if not isinstance(item, dict):
            continue
        if "itemid" not in item and "name" not in item:
            continue
        rows.append(parse_shopee_item(item))
    return unique_rows(rows)


def fetch_shopee_pages(keyword="lipstick", max_pages=16, limit=60):
    rows = []
    for page in range(1, max_pages + 1):
        offset = (page - 1) * limit
        page_rows = fetch_shopee_curated_search_api(keyword=keyword, limit=limit, offset=offset)
        if not page_rows:
            break
        rows.extend(page_rows)
    return unique_rows(rows)


def fetch_shopee_search_api_fallback(keyword="lipstick", limit=60):
    if os.getenv("SKIP_SHOPEE", "").strip() == "1":
        return []

    url = "https://shopee.co.th/api/v4/search/search_items"
    params = {
        "by": "relevancy",
        "keyword": keyword,
        "limit": str(limit),
        "newest": "0",
        "order": "desc",
        "page_type": "search",
        "scenario": "PAGE_GLOBAL_SEARCH",
        "version": "2",
    }
    headers = _build_shopee_api_headers()

    try:
        response = requests.get(url, params=params, headers=headers, timeout=25)
        if response.status_code != 200:
            print(f"Shopee search_items fallback blocked: {response.status_code}")
            return []
        payload = response.json()
    except Exception:
        return []

    items = payload.get("items") or []
    rows = []
    for entry in items:
        item = entry.get("item_basic") if isinstance(entry, dict) else None
        if not isinstance(item, dict):
            continue
        rows.append(parse_shopee_item(item))
    return unique_rows(rows)


def scrape_reference_page(driver, url):
    try:
        driver.get(url)
        WebDriverWait(driver, 20).until(
            lambda d: d.execute_script("return document.readyState") == "complete"
        )
        time.sleep(2)
        title = driver.title or ""
        return {
            "reference_url": url,
            "reference_title": title.strip(),
        }
    except Exception:
        return {
            "reference_url": url,
            "reference_title": "",
        }


def build_ranked(df):
    ranked = df.copy()
    ranked["rating_score"] = pd.to_numeric(ranked["rating_score"], errors="coerce").fillna(0)
    ranked["sold_count"] = pd.to_numeric(ranked["sold_count"], errors="coerce").fillna(0)
    ranked["review_count"] = pd.to_numeric(ranked["review_count"], errors="coerce").fillna(0)
    ranked["price"] = pd.to_numeric(ranked["price"], errors="coerce")

    ranked["analysis_score"] = (
        ranked["rating_score"] * 30
        + ranked["sold_count"].clip(upper=5000) * 0.02
        + ranked["review_count"].clip(upper=2000) * 0.01
    )

    filtered = ranked[
        (ranked["rating_score"] >= 4.0)
        | (ranked["sold_count"] >= 50)
        | (ranked["review_count"] >= 20)
    ].copy()

    filtered = filtered.sort_values(
        by=["analysis_score", "rating_score", "sold_count"],
        ascending=[False, False, False],
    )
    return filtered


def to_standard_dataset(df):
    out = pd.DataFrame(columns=STANDARD_COLUMNS)
    out["product_name"] = df.get("product_name", "")
    out["price"] = pd.to_numeric(df.get("price"), errors="coerce")
    out["brand"] = df.get("brand", "")
    out["rating"] = pd.to_numeric(df.get("rating_score"), errors="coerce")
    out["sold_count"] = pd.to_numeric(df.get("sold_count"), errors="coerce")
    out["shop_name"] = df.get("shop_name", "")
    return out


def main():
    driver = build_driver()
    all_rows = []
    references = []
    lazada_targets = build_lazada_targets()

    try:
        for target in lazada_targets:
            if should_skip_target(target):
                print(f'Skipped: {target["platform"]} ({target["url"]})')
                continue

            if target["type"] == "products":
                rows = scrape_products(driver, target["url"], target["platform"])
                print(f'{target["platform"]} [{target.get("query","")}]: {len(rows)} rows')
                all_rows.extend(rows)
        for target in REFERENCE_TARGETS:
            ref = scrape_reference_page(driver, target["url"])
            references.append(ref)
            print(f'Reference captured: {ref["reference_url"]}')
    finally:
        driver.quit()

    shopee_api_rows = fetch_shopee_pages(keyword="lipstick", max_pages=SHOPEE_MAX_PAGE, limit=60)
    for brand in get_brand_keywords():
        shopee_api_rows.extend(fetch_shopee_pages(keyword=f"{brand} lipstick", max_pages=2, limit=60))

    if not shopee_api_rows:
        shopee_api_rows = fetch_shopee_search_api_fallback(keyword="lipstick", limit=60)

    if shopee_api_rows:
        print(f"Shopee API rows: {len(shopee_api_rows)}")
        all_rows.extend(shopee_api_rows)

    if not all_rows:
        print("No product rows captured. Check anti-bot blocks, selectors, or network.")
        return

    raw_df = pd.DataFrame(all_rows)
    raw_df = raw_df.drop_duplicates(subset=["platform", "product_name", "product_url"])
    raw_df.to_csv("th_lipstick_raw.csv", index=False, encoding="utf-8-sig")

    lipstick_df = to_standard_dataset(raw_df)
    lipstick_df = lipstick_df.drop_duplicates(subset=["product_name", "shop_name"])
    lipstick_df.to_csv("lipstick_data.csv", index=False, encoding="utf-8-sig")

    ranked_df = build_ranked(raw_df)
    ranked_df.to_csv("th_lipstick_ranked.csv", index=False, encoding="utf-8-sig")

    ref_df = pd.DataFrame(references)
    ref_df.to_csv("th_lipstick_references.csv", index=False, encoding="utf-8-sig")

    print(f"RAW rows: {len(raw_df)} -> th_lipstick_raw.csv")
    print(f"DATASET rows: {len(lipstick_df)} -> lipstick_data.csv")
    print(f"RANKED rows: {len(ranked_df)} -> th_lipstick_ranked.csv")
    print("References -> th_lipstick_references.csv")


if __name__ == "__main__":
    main()
