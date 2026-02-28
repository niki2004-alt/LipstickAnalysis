import requests
import pandas as pd
import time
import re
import random

BASE = "https://www.lazada.co.th/catalog/"

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "Referer": "https://www.lazada.co.th/shop-lipsticks/",
    "Accept-Language": "en-US,en;q=0.9"
}

def clean_sold(text):
    if not text:
        return 0
    
    text = text.lower().replace("sold","").strip()
    
    if "k" in text:
        return int(float(text.replace("k","")) * 1000)
    return int(re.sub(r"\D","",text) or 0)

all_products = []

for page in range(1,11):   # scrape 10 pages
    
    params = {
        "ajax": "true",
        "page": page,
        "category": "4105",
        "sort": "popularity"
    }

    try:
        res = requests.get(BASE, headers=headers, params=params, timeout=20)
        res.raise_for_status()

        data = res.json()
        items = data["mods"]["listItems"]

        if not items:
            print("No more products found")
            break

        for item in items:
            sold = clean_sold(item.get("itemSoldCntShow"))

            # keep only BEST SELLERS
            if sold < 50:
                continue

            all_products.append({
                "platform": "Lazada",
                "brand": item.get("brandName"),
                "product": item.get("name"),
                "price": float(item.get("price",0)),
                "rating": float(item.get("ratingScore",0)),
                "reviews": int(item.get("review",0)),
                "sold": sold,
                "shop": item.get("sellerName"),
                "location": item.get("location"),
                "url": "https:" + item.get("productUrl","")
            })

        print("Page",page,"done")
        time.sleep(random.uniform(2,4))

    except Exception as e:
        print("Error on page",page,":",e)

df = pd.DataFrame(all_products)

df.sort_values(by="sold", ascending=False, inplace=True)

df.to_csv("lazada_best_selling_lipstick.csv", index=False, encoding="utf-8-sig")

print("DONE ✅ Saved best-selling lipstick dataset")