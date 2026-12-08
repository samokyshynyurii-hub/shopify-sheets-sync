# Shopify → Google Sheets: your sales dashboard, updated in one click

**Stop rebuilding the same spreadsheet every week.** This tool takes your Shopify orders export and turns it into a clean
Google Sheet with every order, daily sales, best-selling products, and a list of orders that need your attention.

Built for small Shopify stores that track sales in spreadsheets by hand.

[![Shopify → Sheets demo video (1 min)](media/shopify-sheets-thumbnail.png)](media/shopify-sheets-demo.mp4)



https://github.com/user-attachments/assets/66d7f033-1687-40d7-9863-346996bdcc1d



## What it does

```
Shopify "Export orders" CSV ──► clean up & merge ──► Google Sheet (5 tabs) ──► run again any time: only changes are applied
```

- **Fixes Shopify's messy export.** Shopify writes one row per product and leaves order totals only on the first row.
  The tool rebuilds proper orders: one row per order with customer, items, discount, shipping, tax, refunds and net sales.
- **5 ready tabs:**
  | Tab | What you see |
  |---|---|
  | **Summary** | net sales, average order, refunds, discount codes used, best day, top product, orders needing attention |
  | **Orders** | one row per order, problem orders highlighted |
  | **Daily Sales** | orders, units, net sales and average order per day — ready for a chart |
  | **Top Products** | products ranked by sales |
  | **Line Items** | every product sold, by SKU |
- **Flags problems:** orders not shipped for more than 2 days and payments still pending.
- **No duplicates.** Re-run it with a newer export — new orders are added, changed ones (e.g. now shipped or refunded) are updated.
- **Two modes:**
  - `excel` — works instantly offline, writes `output/shopify-dashboard.xlsx` (great for a demo);
  - `sheets` — writes straight into your Google Sheet.

## Example run

Demo store data in `data/orders_export.csv` — 84 orders, 121 rows, Nov 16 – Dec 5 (includes a Black Friday spike, discount codes and refunds):

```
[INFO] Reading Shopify export: orders_export.csv
[INFO] Found 84 orders (121 line items)
[INFO] Orders: 8 new, 11 updated, 65 unchanged
[INFO] Net sales: $4,675.00 | Avg order: $58.44 | Best day: 2026-11-28 ($510.79)
[INFO] Top product: Stoneware Serving Bowl
[WARNING] #1021 (Tyler Morgan): Not shipped for 13 days
[WARNING] #1080 (Grace Liu): Payment pending
[INFO] Done: 5 tabs updated
```

*(The data is made up for the demo — no real customers.)*

## Quick start (Windows)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
python src/main.py
```

Open `output/shopify-dashboard.xlsx`. To use your own export: `python src/main.py path\to\orders_export.csv`
(with no argument it takes the newest `.csv` in `data/`).

### Get the export from Shopify

Shopify admin → **Orders** → **Export** → choose the date range → **CSV for Excel, Numbers, or other spreadsheet programs**.

### Connect Google Sheets

1. In [Google Cloud Console](https://console.cloud.google.com) create a project, enable **Google Sheets API**,
   create a **Service account** and download its JSON key. Save it in the project folder as `credentials.json`.
2. Create a Google Sheet and **share it** with the service account's e-mail (`...@...iam.gserviceaccount.com`) as *Editor*.
3. In `.env` set `MODE=sheets` and `SHEET_ID` (the long ID from the sheet's URL).
4. Run `python src/main.py`.

`credentials.json` and `.env` hold your keys — both are ignored by git and should never be shared.

## Run it automatically

Use Windows Task Scheduler (or cron) to run `python src/main.py` every morning — drop the fresh export into `data/` and the sheet updates itself.
Can be extended to pull orders straight from the Shopify Admin API, so no manual export is needed at all.

## Project layout

```
shopify-sheets-sync/
├── src/main.py              the tool
├── data/orders_export.csv   demo Shopify export
├── output/                  Excel dashboard + CSV copies of each tab
├── logs/                    run history (one file per day)
├── .env.example             settings template
└── requirements.txt
```

## Need this for your store?

I build custom automations for online stores — Shopify, Etsy, Amazon, spreadsheets, shipping, APIs.
Your columns, your reports, your schedule. Open an issue or message me.
