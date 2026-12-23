"""Shopify -> Google Sheets sync.

Reads a Shopify "Export orders" CSV from data/, turns it into clean tables
(Orders, Line Items, Daily Sales, Top Products, Summary) and writes them to
Google Sheets (MODE=sheets) or to an Excel file (MODE=excel, works offline).

Running it again with a newer export only adds new orders and updates the
ones whose status changed - nothing is duplicated.
"""
from __future__ import annotations

import csv
import logging
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUTPUT_DIR = ROOT / "output"
LOGS_DIR = ROOT / "logs"

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

log = logging.getLogger("sync")

# ---------------------------------------------------------------- tables ---

ORDER_COLS = ["Order", "Date", "Customer", "Email", "City", "State", "Items",
              "Subtotal", "Discount", "Discount Code", "Shipping", "Tax", "Total",
              "Refunded", "Net Sales", "Payment", "Fulfillment", "Alert"]
LINE_COLS = ["Order", "Date", "SKU", "Product", "Qty", "Price", "Line Total"]
DAILY_COLS = ["Date", "Orders", "Units", "Net Sales", "Avg Order"]
TOP_COLS = ["SKU", "Product", "Orders", "Units", "Gross Sales"]
TAB_ORDER = ["Summary", "Orders", "Daily Sales", "Top Products", "Line Items"]
MONEY = {"Subtotal", "Discount", "Shipping", "Tax", "Total", "Refunded", "Net Sales",
         "Price", "Line Total", "Avg Order", "Gross Sales"}


@dataclass
class Order:
    name: str
    created: datetime
    row: dict
    lines: list[dict] = field(default_factory=list)


def money(v) -> float:
    try:
        return round(float(str(v).replace("$", "").replace(",", "") or 0), 2)
    except ValueError:
        return 0.0


def parse_date(s: str) -> datetime:
    s = s.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=None)
        except ValueError:
            continue
    raise ValueError(f"unknown date format: {s!r}")


def read_shopify_export(path: Path) -> dict[str, Order]:
    """Shopify writes one row per line item; order totals are only on the first row."""
    orders: dict[str, Order] = {}
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = {"Name", "Created at", "Lineitem name", "Lineitem quantity"} - set(reader.fieldnames or [])
        if missing:
            raise SystemExit(f"{path.name} does not look like a Shopify orders export "
                             f"(missing columns: {', '.join(sorted(missing))})")
        for r in reader:
            name = r["Name"].strip()
            if not name:
                continue
            if name not in orders:
                orders[name] = Order(name, parse_date(r["Created at"]), r)
            orders[name].lines.append(r)
    return orders


def order_row(o: Order, now: datetime) -> list:
    r = o.row
    total, refunded = money(r.get("Total")), money(r.get("Refunded Amount"))
    pay = (r.get("Financial Status") or "").strip() or "unknown"
    ful = (r.get("Fulfillment Status") or "").strip() or "unfulfilled"
    alert = ""
    waiting = now - o.created
    if pay == "pending":
        alert = "Payment pending"
    elif ful != "fulfilled" and pay not in ("refunded", "voided") and waiting > timedelta(days=2):
        alert = f"Not shipped for {waiting.days} days"
    return [
        o.name, o.created.strftime("%Y-%m-%d %H:%M"), r.get("Shipping Name") or r.get("Billing Name", ""),
        r.get("Email", ""), r.get("Shipping City", ""), r.get("Shipping Province", ""),
        sum(int(money(l.get("Lineitem quantity"))) for l in o.lines),
        money(r.get("Subtotal")), money(r.get("Discount Amount")), r.get("Discount Code", ""),
        money(r.get("Shipping")), money(r.get("Taxes")), total, refunded,
        round(total - refunded, 2), pay, ful, alert,
    ]


def line_rows(o: Order) -> list[list]:
    out = []
    for l in o.lines:
        qty, price = int(money(l.get("Lineitem quantity"))), money(l.get("Lineitem price"))
        out.append([o.name, o.created.strftime("%Y-%m-%d %H:%M"), l.get("Lineitem sku", ""),
                    l.get("Lineitem name", ""), qty, price, round(qty * price, 2)])
    return out


def merge(existing: list[list], incoming: list[list], key_idx: int = 0):
    """Upsert rows by order number. Returns (rows, new, updated, unchanged)."""
    def norm(row):
        out = []
        for v in row:
            if v is None or v == "":
                out.append("")
                continue
            try:
                out.append(round(float(v), 2))
            except (TypeError, ValueError):
                out.append(str(v))
        return out
    old = {str(r[key_idx]): r for r in existing}
    new = updated = same = 0
    for r in incoming:
        k = str(r[key_idx])
        if k not in old:
            new += 1
        elif norm(old[k]) != norm(r):
            updated += 1
        else:
            same += 1
        old[k] = r
    rows = sorted(old.values(), key=lambda r: (str(r[1]), str(r[0])))
    return rows, new, updated, same


def build_reports(orders: list[list], lines: list[list]):
    idx = {c: i for i, c in enumerate(ORDER_COLS)}
    counted = [o for o in orders if o[idx["Payment"]] != "refunded"]

    daily = defaultdict(lambda: [0, 0, 0.0])
    units_by_order = defaultdict(int)
    for l in lines:
        units_by_order[l[0]] += int(l[4])
    for o in counted:
        d = daily[str(o[idx["Date"]])[:10]]
        d[0] += 1
        d[1] += units_by_order[o[0]]
        d[2] += float(o[idx["Net Sales"]])
    daily_rows = [[d, n, u, round(s, 2), round(s / n, 2) if n else 0]
                  for d, (n, u, s) in sorted(daily.items())]

    refunded = {o[0] for o in orders if o[idx["Payment"]] == "refunded"}
    top = defaultdict(lambda: ["", set(), 0, 0.0])
    for l in lines:
        if l[0] in refunded:
            continue
        t = top[l[2]]
        t[0] = l[3]
        t[1].add(l[0])
        t[2] += int(l[4])
        t[3] += float(l[6])
    top_rows = sorted(([sku, n, len(o), u, round(rev, 2)] for sku, (n, o, u, rev) in top.items()),
                      key=lambda r: -r[4])

    net = sum(float(o[idx["Net Sales"]]) for o in orders)
    alerts = [o for o in orders if o[idx["Alert"]]]
    best_day = max(daily_rows, key=lambda r: r[3]) if daily_rows else ["-", 0, 0, 0, 0]
    summary = [
        ["Metric", "Value"],
        ["Last sync", datetime.now().strftime("%Y-%m-%d %H:%M")],
        ["Orders", len(orders)],
        ["Net sales", round(net, 2)],
        ["Average order", round(net / len(counted), 2) if counted else 0],
        ["Refunded orders", len(refunded)],
        ["Discount codes used", sum(1 for o in orders if o[idx["Discount Code"]])],
        ["Best day", f"{best_day[0]} (${best_day[3]:,.2f})"],
        ["Top product", top_rows[0][1] if top_rows else "-"],
        ["Orders needing attention", len(alerts)],
    ]
    for o in alerts:
        summary.append([f"  {o[0]} - {o[idx['Customer']]}", o[idx["Alert"]]])
    return daily_rows, top_rows, summary, alerts


# --------------------------------------------------------------- storage ---

class ExcelStore:
    def __init__(self, path: Path):
        import openpyxl
        self.path = path
        self.wb = openpyxl.load_workbook(path) if path.exists() else openpyxl.Workbook()
        if "Sheet" in self.wb.sheetnames and len(self.wb.sheetnames) == 1 and not path.exists():
            self.wb.remove(self.wb["Sheet"])

    def read(self, tab: str) -> list[list]:
        if tab not in self.wb.sheetnames:
            return []
        rows = list(self.wb[tab].iter_rows(values_only=True))
        return [list(r) for r in rows[1:] if r and r[0] is not None]

    def write(self, tab: str, header: list, rows: list[list]):
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
        if tab in self.wb.sheetnames:
            del self.wb[tab]
        ws = self.wb.create_sheet(tab)
        ws.append(header)
        for r in rows:
            ws.append(r)
        fill = PatternFill("solid", fgColor="1F3A5F")
        for c in ws[1]:
            c.font, c.fill = Font(bold=True, color="FFFFFF"), fill
            c.alignment = Alignment(horizontal="center")
        ws.freeze_panes = "A2"
        warn = PatternFill("solid", fgColor="FDE2E1")
        alert_col = header.index("Alert") if "Alert" in header else None
        for i, col in enumerate(header, start=1):
            letter = get_column_letter(i)
            width = max([len(str(col))] + [len(str(r[i - 1])) for r in rows[:500]]) + 2
            ws.column_dimensions[letter].width = min(width, 45)
            if col in MONEY:
                for cell in ws[letter][1:]:
                    cell.number_format = '"$"#,##0.00'
        if alert_col is not None:
            for row in ws.iter_rows(min_row=2):
                if row[alert_col].value:
                    for cell in row:
                        cell.fill = warn
        if tab == "Summary":
            for row in ws.iter_rows(min_row=2):
                if row[0].value in ("Net sales", "Average order"):
                    row[1].number_format = '"$"#,##0.00'
        else:
            ws.auto_filter.ref = ws.dimensions

    def save(self):
        self.wb._sheets.sort(key=lambda s: TAB_ORDER.index(s.title) if s.title in TAB_ORDER else 99)
        self.wb.active = 0
        self.wb.save(self.path)
        return str(self.path.relative_to(ROOT))


class SheetsStore:
    def __init__(self, creds_file: str, sheet_id: str):
        import gspread
        creds = Path(creds_file)
        if not creds.is_absolute():
            creds = ROOT / creds
        if not creds.exists():
            raise SystemExit(f"Google credentials file not found: {creds} (see README, step 'Google Sheets')")
        self.gc = gspread.service_account(filename=str(creds))
        self.sh = self.gc.open_by_key(sheet_id)
        # a brand-new spreadsheet has one empty default tab, named differently in every language
        tabs = self.sh.worksheets()
        self.default_tab = tabs[0] if len(tabs) == 1 and tabs[0].title not in TAB_ORDER else None

    def _ws(self, tab: str, create: bool):
        import gspread
        try:
            return self.sh.worksheet(tab)
        except gspread.WorksheetNotFound:
            return self.sh.add_worksheet(tab, rows=100, cols=26) if create else None

    def read(self, tab: str) -> list[list]:
        ws = self._ws(tab, create=False)
        if ws is None:
            return []
        values = ws.get_all_values(value_render_option="UNFORMATTED_VALUE")
        return [r for r in values[1:] if r and r[0] != ""]

    def write(self, tab: str, header: list, rows: list[list]):
        ws = self._ws(tab, create=True)
        ws.clear()
        ws.resize(rows=max(len(rows) + 1, 2), cols=len(header))
        # RAW keeps dates as text, so they read back unchanged on the next sync
        ws.update([header] + rows, "A1", value_input_option="RAW")
        last = chr(ord("A") + len(header) - 1)
        formats = [
            {"range": "1:1", "format": {
                "textFormat": {"bold": True, "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
                "backgroundColor": {"red": 0.12, "green": 0.23, "blue": 0.37}}},
            # remove highlights left from the previous sync
            {"range": f"A2:{last}{max(len(rows) + 1, 2)}",
             "format": {"backgroundColor": {"red": 1, "green": 1, "blue": 1}}},
        ]
        for i, col in enumerate(header):
            if col in MONEY:
                letter = chr(ord("A") + i)
                formats.append({"range": f"{letter}2:{letter}",
                                "format": {"numberFormat": {"type": "CURRENCY", "pattern": "$#,##0.00"}}})
        if "Alert" in header:
            alert_col = header.index("Alert")
            for n, row in enumerate(rows, start=2):
                if row[alert_col]:
                    formats.append({"range": f"A{n}:{last}{n}",
                                    "format": {"backgroundColor": {"red": 0.99, "green": 0.89, "blue": 0.88}}})
        ws.batch_format(formats)
        ws.freeze(rows=1)

    def save(self):
        self.sh.reorder_worksheets([self.sh.worksheet(t) for t in TAB_ORDER])  # Summary first
        if self.default_tab and not any(any(r) for r in self.default_tab.get_all_values()):
            self.sh.del_worksheet(self.default_tab)
        return self.sh.url


# ------------------------------------------------------------------ main ---

def setup_logging():
    LOGS_DIR.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S",
        handlers=[logging.FileHandler(LOGS_DIR / f"{datetime.now():%Y-%m-%d}.log", encoding="utf-8"),
                  logging.StreamHandler(sys.stdout)],
    )


def find_export(arg: str | None) -> Path:
    if arg:
        p = Path(arg)
        return p if p.is_absolute() else ROOT / p
    files = sorted(DATA_DIR.glob("*.csv"), key=lambda p: p.stat().st_mtime)
    if not files:
        raise SystemExit("No CSV in data/. Export orders from Shopify (Orders > Export) and put the file there.")
    return files[-1]


def main():
    setup_logging()
    OUTPUT_DIR.mkdir(exist_ok=True)
    mode = os.getenv("MODE", "excel").lower()
    src = find_export(sys.argv[1] if len(sys.argv) > 1 else None)
    now = datetime.now()

    log.info("Reading Shopify export: %s", src.name)
    orders = read_shopify_export(src)
    n_lines = sum(len(o.lines) for o in orders.values())
    log.info("Found %d orders (%d line items)", len(orders), n_lines)

    if mode == "sheets":
        store = SheetsStore(os.getenv("GOOGLE_CREDENTIALS", "credentials.json"), os.environ["SHEET_ID"])
        log.info("Connected to Google Sheet: %s", store.sh.title)
    else:
        store = ExcelStore(OUTPUT_DIR / os.getenv("EXCEL_FILE", "shopify-dashboard.xlsx"))
        log.info("Mode: excel (offline) -> output/%s", store.path.name)

    incoming_orders = [order_row(o, now) for o in orders.values()]
    order_rows, new, upd, same = merge(store.read("Orders"), incoming_orders)
    log.info("Orders: %d new, %d updated, %d unchanged", new, upd, same)

    # line items: replace all lines of every order that is in this export
    in_export = set(orders)
    lines = [l for l in store.read("Line Items") if str(l[0]) not in in_export]
    for o in orders.values():
        lines.extend(line_rows(o))
    lines.sort(key=lambda r: (str(r[1]), str(r[0])))

    daily, top, summary, alerts = build_reports(order_rows, lines)
    store.write("Orders", ORDER_COLS, order_rows)
    store.write("Line Items", LINE_COLS, lines)
    store.write("Daily Sales", DAILY_COLS, daily)
    store.write("Top Products", TOP_COLS, top)
    store.write("Summary", summary[0], summary[1:])
    where = store.save()

    # plain CSV copies of each tab (handy for other tools)
    csv_dir = OUTPUT_DIR / "csv"
    csv_dir.mkdir(exist_ok=True)
    def fmt(header, rows):
        money_idx = [i for i, c in enumerate(header) if c in MONEY]
        out = []
        for r in rows:
            r = list(r)
            for i in money_idx:
                r[i] = f"{float(r[i] or 0):.2f}"
            if header == summary[0] and r[0] in ("Net sales", "Average order"):
                r[1] = f"${r[1]:,.2f}"
            out.append(r)
        return out

    for name, header, rows in [("orders", ORDER_COLS, order_rows), ("daily_sales", DAILY_COLS, daily),
                               ("top_products", TOP_COLS, top), ("summary", summary[0], summary[1:])]:
        with (csv_dir / f"{name}.csv").open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([header] + fmt(header, rows))

    s = {r[0]: r[1] for r in summary[1:]}
    log.info("Net sales: $%s | Avg order: $%s | Best day: %s",
             f"{s['Net sales']:,.2f}", f"{s['Average order']:,.2f}", s["Best day"])
    log.info("Top product: %s", s["Top product"])
    for o in alerts:
        log.warning("%s (%s): %s", o[0], o[2], o[-1])
    log.info("Done: 5 tabs updated -> %s", where)


if __name__ == "__main__":
    main()
