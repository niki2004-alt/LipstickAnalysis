import pandas as pd
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager
import time
import re
from urllib.parse import urljoin

options = webdriver.ChromeOptions()
# Use visible browser for debugging; toggle to headless by adding "--headless=new".
options.add_argument("--window-size=1920,1080")

driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=options)

def scroll_page(max_scrolls=20):
    last_height = driver.execute_script("return document.body.scrollHeight")
    for _ in range(max_scrolls):
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        time.sleep(3)
        new_height = driver.execute_script("return document.body.scrollHeight")
        if new_height == last_height:
            break
        last_height = new_height

def _first_text(selectors):
    for sel in selectors:
        try:
            el = driver.find_element(By.CSS_SELECTOR, sel)
            txt = el.get_attribute("content") if el.tag_name == "meta" else el.text
            txt = (txt or "").strip()
            if txt:
                return txt
        except:
            continue
    return ""

def fetch_lipstick_data(url):
    driver.get(url)
    WebDriverWait(driver, 15).until(EC.presence_of_element_located((By.CSS_SELECTOR, "a[href*='/products/']")))
    scroll_page()

    cards = driver.find_elements(By.CSS_SELECTOR, "[data-qa-locator='product-item'], .sku, .c16H9d")
    if not cards:
        cards = driver.find_elements(By.XPATH, "//a[contains(@href,'/products/')]/ancestor::*[self::div or self::li][1]")

    data = []
    seen = set()

    for idx, card in enumerate(cards, 1):
        try:
            href = ""
            for link_sel in ["a[href*='/products/']", "a[href]"]:
                links = card.find_elements(By.CSS_SELECTOR, link_sel)
                if links:
                    href = links[0].get_attribute("href")
                    break
            if not href:
                continue
            href = urljoin(url, href)
            if href in seen:
                continue
            seen.add(href)

            title = ""
            for sel in [
                "[data-qa-locator='product-item-name']",
                ".title",
                ".product-title",
                "a[title]"
            ]:
                els = card.find_elements(By.CSS_SELECTOR, sel)
                if els:
                    title = (els[0].get_attribute("title") or els[0].text or "").strip()
                    if title:
                        break

            price = ""
            for sel in [
                "[data-qa-locator='product-item-price']",
                ".price",
                ".product-price",
                ".price--NVB62"
            ]:
                els = card.find_elements(By.CSS_SELECTOR, sel)
                if els:
                    price = (els[0].text or "").strip()
                    if price:
                        break

            text_blob = " ".join([(e.text or "").strip() for e in card.find_elements(By.XPATH, ".//*") if (e.text or "").strip()])

            sold = ""
            sold_match = re.search(r'(\d+)\s*sold', text_blob, re.IGNORECASE)
            if sold_match:
                sold = sold_match.group(1)

            rating = ""
            rating_match = re.search(r'([0-5](?:\.\d)?)\s*out\s*of\s*5|([0-5](?:\.\d)?)\s*/\s*5', text_blob, re.IGNORECASE)
            if rating_match:
                rating = rating_match.group(1) or rating_match.group(2) or ""

            brand = ""
            if title:
                brand = title.split(" ")[0]
            shade = ""
            location = ""
            
            data.append({
                "Brand": brand,
                "Title": title,
                "Price": price,
                "Sold Count": sold, 
                "Rating": rating,
                "URL": href
            })
            
            print(f"Processed {idx}: {title or href}")
        except:
            continue
    return data

url = "https://www.shop.com.mm/lipsticks/revlon/"
try:
    records = fetch_lipstick_data(url)
    if records:
        df = pd.DataFrame(records)
        df.to_csv("lipsticks-revlon-shop-mm.csv", index=False, encoding="utf-8-sig")
        print(f"Saved {len(records)} items to lipsticks-revlon-shop-mm.csv")
    else:
        print("No data found — check selectors or page load.")
finally:
    driver.quit()
