"""Creates data/samples/sample_store.csv, the demo file behind the 'Try sample data' button.

The numbers are made up, but they contain a few stories on purpose (a falling product, a rising one, a
low-margin product and two kinds of complaints) so every page of the app has something to show.
Run:  python tests/make_sample_data.py
"""
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parents[1] / "data" / "samples" / "sample_store.csv"
rng = np.random.default_rng(7)

# name, category, price, cost, weight, month-by-month demand factor (index 0 = Nov 2025 ... 11 = Oct 2026)
FLAT = [1.0] * 12
PRODUCTS = [
    ("Classic Cotton T-Shirt", "Clothing", 599, 250, 1.6, FLAT),
    ("Slim Fit Jeans", "Clothing", 1499, 800, 1.0, [0.8, 0.8, 0.9, 0.9, 1.0, 1.1, 1.3, 1.5, 1.7, 1.9, 2.1, 2.3]),
    ("Winter Hoodie", "Clothing", 1899, 1100, 0.9, [1.6, 2.0, 2.2, 1.6, 0.8, 0.4, 0.3, 0.3, 0.4, 0.8, 1.4, 1.9]),
    ("Running Shoes", "Footwear", 2999, 1800, 1.5, [1.0, 1.0, 1.1, 1.1, 1.2, 1.2, 1.2, 1.1, 0.8, 0.55, 0.45, 0.4]),
    ("Leather Sandals", "Footwear", 1299, 1050, 0.9, FLAT),
    ("Canvas Sneakers", "Footwear", 1799, 1000, 1.0, FLAT),
    ("Leather Wallet", "Accessories", 799, 300, 1.2, FLAT),
    ("Sports Cap", "Accessories", 399, 150, 1.1, FLAT),
    ("Travel Backpack", "Accessories", 1599, 900, 0.9, FLAT),
    ("Table Lamp", "Home", 999, 450, 0.7, FLAT),
    ("Cushion Cover Set", "Home", 699, 280, 0.8, FLAT),
    ("Ceramic Mug Set", "Home", 549, 330, 0.8, FLAT),
]
REGIONS = {"North": 0.28, "South": 0.24, "West": 0.22, "East": 0.16, "Central": 0.10}

POSITIVE = ["Great quality, I love it.", "Very comfortable and the colour is lovely.", "Worth the price, would buy again.",
            "Fits perfectly and looks stylish.", "Excellent value for money, arrived on time.",
            "Soft material and sturdy stitching, very happy.", "Beautiful design, exactly as shown.",
            "The size fit perfectly, true to the size chart.", "Packaging was neat and the parcel arrived safely.",
            "Customer service was helpful and replied quickly.", "Good price and the delivery was fast."]
NEUTRAL = ["It is okay, nothing special.", "Average product for the price.", "Decent, but I expected a little more.",
           "Does the job. Colour is slightly different from the photo.", "Size is fine but the packaging was plain.",
           "Delivery was on time, quality is average."]
NEGATIVE = ["Poor quality, the material feels cheap.", "Too small, the size chart is wrong.",
            "Not worth the price, very expensive for this quality.", "Stitching came apart after a week.",
            "Customer service was slow to answer my return request."]
NEG_DELIVERY = ["Delivery was very late and the courier did not call.", "Arrived late, shipping took two weeks.",
                "Late delivery, I almost cancelled the order."]
NEG_PACKAGING = ["The box was crushed and the packaging was poor.", "Arrived broken, the packaging was not enough.",
                 "Bad packaging, one mug was cracked."]


def review(product, kind):
    if kind == "Positive":
        return rng.choice(POSITIVE)
    if kind == "Neutral":
        return rng.choice(NEUTRAL)
    if product == "Travel Backpack" and rng.random() < 0.7:
        return rng.choice(NEG_DELIVERY)
    if product == "Ceramic Mug Set" and rng.random() < 0.7:
        return rng.choice(NEG_PACKAGING)
    return rng.choice(NEGATIVE)


def main(orders=1700):
    days = pd.date_range("2025-11-01", "2026-10-31")
    day_weights = np.array([1.25 if d.dayofweek >= 5 else 1.0 for d in days])
    day_weights = day_weights / day_weights.sum()
    customers = [f"C{n:04d}" for n in range(1, 701)]
    region_names, region_p = list(REGIONS), list(REGIONS.values())
    rows = []
    for number in range(1, orders + 1):
        date = days[rng.choice(len(days), p=day_weights)]
        month_index = (date.year - 2025) * 12 + date.month - 11
        weights = np.array([p[4] * p[5][month_index] for p in PRODUCTS])
        picks = rng.choice(len(PRODUCTS), size=rng.choice([1, 1, 2, 3]), replace=False, p=weights / weights.sum())
        customer, region = rng.choice(customers), rng.choice(region_names, p=region_p)
        for index in picks:
            name, category, price, cost, _, _ = PRODUCTS[index]
            quantity = int(rng.choice([1, 1, 1, 2, 3]))
            heavy = name == "Leather Sandals"
            rate = rng.choice([0.0, 0.10, 0.20, 0.30], p=[0.2, 0.2, 0.3, 0.3] if heavy else [0.6, 0.2, 0.15, 0.05])
            discount = round(price * quantity * rate, 2)
            row = {"Order ID": f"ORD{number:05d}", "Order Date": date.strftime("%Y-%m-%d"), "Product Name": name,
                   "Category": category, "Region": region, "Customer ID": customer, "Quantity": quantity,
                   "Unit Price": price, "Unit Cost": cost, "Discount": discount,
                   "Sales Amount": round(price * quantity - discount, 2), "Review Text": "", "Rating": np.nan}
            if rng.random() < 0.6:
                bad = 0.45 if name in ("Travel Backpack", "Ceramic Mug Set") else 0.10 if heavy else 0.07
                kind = rng.choice(["Positive", "Neutral", "Negative"], p=[0.85 - bad, 0.15, bad])
                stars = {"Positive": rng.choice([4, 5, 5]), "Neutral": 3, "Negative": rng.choice([1, 2])}[kind]
                row["Review Text"], row["Rating"] = review(name, kind), int(stars)
            rows.append(row)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(OUT, index=False)
    print(f"Wrote {len(rows):,} rows to {OUT}")


if __name__ == "__main__":
    main()
