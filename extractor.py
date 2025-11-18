import requests
from bs4 import BeautifulSoup
import time
import json
import os
import random
import re

# --- CONFIGURATION ---
BASE_URL = "https://medex.com.bd"
OUTPUT_FILE = "medex_deep_dataset.jsonl"
# We keep a log of visited generics to allow resuming if the script crashes
PROGRESS_FILE = "crawler_progress.txt"

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
    'Accept-Language': 'en-US,en;q=0.9',
}

def get_soup(url):
    """Robust requester with retry logic"""
    retries = 3
    for i in range(retries):
        try:
            response = requests.get(url, headers=HEADERS, timeout=20)
            if response.status_code == 200:
                return BeautifulSoup(response.content, "html.parser")
            elif response.status_code == 404:
                return None
        except Exception as e:
            print(f"    ! Error fetching {url}: {e}. Retrying ({i+1}/{retries})...")
            time.sleep(2)
    return None

def clean_text(text):
    if not text: return ""
    return text.strip().replace('\r', '').replace('\n', ' ').replace('  ', ' ')

# --- LEVEL 5: SCRAPE SPECIFIC BRAND PAGE ---
def scrape_individual_brand(url):
    """Visits https://medex.com.bd/brands/175/fona-03-gel"""
    soup = get_soup(url)
    if not soup: return {}
    
    brand_data = {
        "brand_url": url,
        "pack_size_info": "",
        "pack_image_url": "",
        "innovator_monograph_url": ""
    }
    
    # 1. Extract Pack Size/Price Text (Visual container)
    pack_container = soup.find("div", class_="package-container")
    if pack_container:
        brand_data["pack_size_info"] = clean_text(pack_container.get_text())

    # 2. Extract Pack Image
    img_tag = soup.find("img", class_="img-defer") # Or specific ID based on your snippet
    if not img_tag:
        # Fallback to the badge trigger
        img_link = soup.find("a", class_="mp-trigger")
        if img_link and 'href' in img_link.attrs:
            brand_data["pack_image_url"] = img_link['href']
    else:
        brand_data["pack_image_url"] = img_tag.get("data-src") or img_tag.get("src")

    # 3. Innovator Monograph (PDF)
    pdf_link = soup.find("a", title=re.compile("Innovator's Monograph"))
    if pdf_link:
        brand_data["innovator_monograph_url"] = pdf_link.get("href")

    return brand_data

# --- LEVEL 3 & 4: GENERIC DETAILS + BRAND LIST ---
def scrape_generic_deep(generic_url, generic_name):
    soup = get_soup(generic_url)
    if not soup: return None

    # 1. Initialize Data Object
    data = {
        "generic_name": generic_name,
        "generic_url": generic_url,
        "medical_info": {},
        "brands": []
    }

    # 2. Extract Medical Sections (Indications, Pharmacology, etc.)
    # Your HTML shows <h3 class="ac-header">Title</h3> followed by <div class="ac-body">
    headers = soup.find_all(class_="ac-header")
    for h in headers:
        title = h.text.strip().lower().replace(" ", "_").replace("&", "and")
        content_div = h.find_next_sibling("div", class_="ac-body")
        if content_div:
            # Get text, but preserve spacing for readability
            data["medical_info"][title] = content_div.get_text(separator="\n").strip()

    # 3. Construct Brand List URL
    # The pattern is usually generic_url + "/brand-names"
    # E.g., https://medex.com.bd/generics/14/adapalene/brand-names
    brand_list_url = f"{generic_url}/brand-names"
    
    brand_soup = get_soup(brand_list_url)
    if brand_soup:
        # Find the rows in the table
        rows = brand_soup.find_all("tr", class_="brand-row")
        
        print(f"    > Found {len(rows)} brands. Scraping details...")
        
        for row in rows:
            # Extract Metadata from TR attributes (Fastest way)
            brand_meta = {
                "name": row.get("data-name"),
                "strength": row.get("data-strength"),
                "dosage_form": row.get("data-dosage-form"), # This is often an ID
                "price_approx": row.get("data-price"),
                "company_id": row.get("data-company"),
                "brand_detail_url": row.get("data-href")
            }
            
            # Refine Dosage Form (Text)
            dosage_col = row.find_all("td")[1] # 2nd column usually
            if dosage_col:
                brand_meta["dosage_form_text"] = clean_text(dosage_col.get_text())

            # Refine Company Name (Text)
            company_col = row.find_all("td")[3] # 4th column
            if company_col:
                brand_meta["company_name"] = clean_text(company_col.get_text())
            
            # --- DEEP DIVE: Visit the specific brand page ---
            if brand_meta["brand_detail_url"]:
                # Rate limit check before deep diving
                # time.sleep(0.2) 
                deep_details = scrape_individual_brand(brand_meta["brand_detail_url"])
                brand_meta.update(deep_details)
            
            data["brands"].append(brand_meta)

    return data

# --- LEVEL 1 & 2: MAIN CRAWLER ---
def main():
    # 1. Load Progress
    completed_urls = set()
    if os.path.exists(PROGRESS_FILE):
        with open(PROGRESS_FILE, "r") as f:
            completed_urls = set(line.strip() for line in f)
    
    print(f"Resuming... {len(completed_urls)} generics already scraped.")

    # 2. Loop A-Z
    alphabet = "abcdefghijklmnopqrstuvwxyz"
    
    for char in alphabet:
        page = 1
        while True:
            index_url = f"{BASE_URL}/generics?alpha={char}&page={page}"
            print(f"\n--- Indexing: {char.upper()} (Page {page}) ---")
            
            soup = get_soup(index_url)
            if not soup: break
            
            # Find Generic Links
            links = soup.select("a[href^='https://medex.com.bd/generics/']")
            
            # Filter valid links (exclude /brand-names or other sub-links in the index)
            valid_links = []
            for l in links:
                href = l['href']
                # We only want the main ID link: .../generics/123/name
                # We exclude if it already has /brand-names or if we already scraped it
                if "/brand-names" not in href and href not in completed_urls:
                    valid_links.append({
                        "name": l.find("div", class_="dcind-title").text.strip() if l.find("div", class_="dcind-title") else "Unknown",
                        "url": href
                    })
            
            if not valid_links:
                print("No new generics found on this page.")
                # Check if "Next" button exists, otherwise break letter loop
                next_btn = soup.find("a", attrs={"aria-label": "Next"})
                if not next_btn:
                    break 
                page += 1
                continue

            # 3. Process Each Generic
            for item in valid_links:
                print(f"  Processing: {item['name']}")
                
                try:
                    full_data = scrape_generic_deep(item['url'], item['name'])
                    
                    if full_data:
                        # Save to JSONL immediately
                        with open(OUTPUT_FILE, "a", encoding="utf-8") as f:
                            f.write(json.dumps(full_data, ensure_ascii=False) + "\n")
                        
                        # Mark as done
                        with open(PROGRESS_FILE, "a", encoding="utf-8") as f:
                            f.write(item['url'] + "\n")
                        
                        completed_urls.add(item['url'])
                        
                except Exception as e:
                    print(f"  !!! Failed to scrape {item['name']}: {e}")

                # Polite sleep
                time.sleep(random.uniform(1.0, 2.0))
            
            # Check pagination at bottom of loop
            next_btn = soup.find("a", attrs={"aria-label": "Next"})
            if not next_btn:
                break
            page += 1

if __name__ == "__main__":
    main()