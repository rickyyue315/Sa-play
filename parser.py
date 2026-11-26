"""
Parser for the monthly store roster workbook (更表).

One worksheet = one month. A sheet holds up to 17 store blocks arranged in two
vertical bands (left A:G, right I:O). Every block looks like:

    row 0 :  [month label in A]                   [store "02中環" in E, merged E:G]
    row 1 :  Sun  Mon  Tue  Wed  Thu  Fri  Sat
    row 2 :  (blank)(blank) 1    2    3   4    5      <- date row, integers
    row 3+ :  employee names, one per cell             <- 1..3 rows per week
    ...                                              (5 weeks, no blank separator)

A cell value is a single employee first name. There is no shift code, no time,
no OFF marker. Blank means "not scheduled at this store that day".

Output is a mapping {month: month_data}, where every month holds the long-form
records (employee, date, store). All views are derived from that.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

import openpyxl
from openpyxl.utils import get_column_letter

# ---------------------------------------------------------------- constants --

BAND_STARTS = (1, 9)          # column A and column I (1-based)
SPAN = 7                      # Sun..Sat
STORE_HEAD_OFFSET = 4         # E / M
MAX_SCAN_COL = 15             # A..O
MAX_SCAN_ROW = 1200           # guard against XFD-style used ranges

STORE_RE = re.compile(r"^(\d{1,3})\s*[-–—.]?\s*(\S.*)$")
CJK_RE = re.compile(r"[\u3400-\u9fff]")
MONTH_RE = re.compile(r"(\d{1,2})\s*月")
YEAR4_RE = re.compile(r"(20\d{2})")
YEAR2_RE = re.compile(r"[-–—/']\s*(\d{2})\s*$")

ISO_NAME_RE = re.compile(r"(20\d{2})\s*[-_/.]\s*(\d{1,2})")
MONTH_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}
NAMED_NAME_RE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sept|sep|oct|nov|dec)[a-z]*\.?\s*'?(\d{4}|\d{2})\b",
                           re.IGNORECASE)

WEEKDAY_KEYS = {"sun": 6, "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5}

# Some months have a name typed straight into a date cell, e.g. "Lily 17".
DAY_IN_TEXT_RE = re.compile(r"^(.*?[^\d\s])\s*(\d{1,2})\s*$")

# Cells that mean "not a person". Kept short on purpose: names in these
# rosters are English first names, so exact short tokens are safe.
STATUS_WORDS = {
    "off", "rest", "al", "sl", "ml", "bl", "hol", "holiday",
    "leave", "ph", "n/a", "na", "—", "-", "/", "x",
}

# 18 calm pastel chips. (background, ink, ring)
PALETTE = [
    ("#FBE4DD", "#8E3323", "#F0C6BA"),
    ("#E2EEF9", "#1D5480", "#C3DAEE"),
    ("#E3F2E8", "#1C6340", "#C2E2CD"),
    ("#F2E7F6", "#663376", "#DDC9E6"),
    ("#FAF0D6", "#7E5A0E", "#EEDFAF"),
    ("#DFF1F2", "#145F66", "#BEDFE1"),
    ("#FBE7EF", "#8E2B54", "#F0C8D9"),
    ("#E9E9F9", "#37378A", "#CFCFEC"),
    ("#EFEAE1", "#5F5140", "#DED4C3"),
    ("#EAF5DA", "#456318", "#D3E7B8"),
    ("#FCE9DB", "#9A4B1A", "#F2D2B9"),
    ("#DCF0EC", "#1A665C", "#BCE0D8"),
    ("#EDE7FA", "#4C3494", "#D6CBF2"),
    ("#F9EBE5", "#A24427", "#EFCFC3"),
    ("#E2EEF6", "#285B75", "#C2DCEB"),
    ("#F4F1D9", "#635C12", "#E5DFB6"),
    ("#F6E3E3", "#812F2F", "#E9C6C6"),
    ("#E7F0E2", "#3F5C37", "#CFE0C7"),
]


# ------------------------------------------------------------------ helpers --

def clean(value: Any) -> str:
    """Normalise a cell to a trimmed string (empty string when blank)."""
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value)
    text = text.replace("\u00a0", " ").replace("\u3000", " ")
    text = "".join(ch for ch in text if ch not in "\u200b\u200c\u200d\ufeff")
    return text.strip()


def as_day(value: Any) -> int | None:
    """Interpret a cell as a day-of-month integer, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (datetime, date)):
        return value.day
    if isinstance(value, (int, float)):
        if float(value).is_integer() and 1 <= int(value) <= 31:
            return int(value)
        return None
    text = clean(value)
    if text.isdigit():
        num = int(text)
        if 1 <= num <= 31:
            return num
    return None


def parse_day_cell(value: Any) -> tuple[int | None, str]:
    """Read a date cell.

    Returns (day, extra_name). Normally extra_name is empty; when somebody typed
    a name into the date row (e.g. "Lily 17"), the day is recovered and the name
    is handed back so it can still be recorded.
    """
    if value is None or isinstance(value, bool):
        return None, ""
    if isinstance(value, (datetime, date)):
        return value.day, ""
    if isinstance(value, (int, float)):
        if float(value).is_integer() and 1 <= int(value) <= 31:
            return int(value), ""
        return None, ""
    text = clean(value)
    if not text:
        return None, ""
    if text.isdigit():
        num = int(text)
        return (num, "") if 1 <= num <= 31 else (None, "")
    hit = DAY_IN_TEXT_RE.match(text)
    if hit:
        num = int(hit.group(2))
        prefix = hit.group(1).strip()
        if 1 <= num <= 31 and prefix:
            return num, prefix
    return None, ""


def is_person_name(text: str) -> bool:
    """False for weekday labels, month titles, store names, holiday notes."""
    if not text:
        return False
    folded = text.casefold().strip()
    if folded in STATUS_WORDS or folded in WEEKDAY_KEYS:
        return False
    if CJK_RE.search(text):          # every real name in this dataset is latin
        return False
    if MONTH_RE.search(text):
        return False
    return True


def _norm_key(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _adjacent_months(year: int, month: int) -> list[tuple[int, int]]:
    out = []
    for delta in (-1, 1):
        m = month + delta
        y = year
        while m < 1:
            m += 12
            y -= 1
        while m > 12:
            m -= 12
            y += 1
        out.append((y, m))
    return out


def _month_from_name(name: str) -> tuple[int, int] | None:
    """Read a month from a worksheet name: 2026-12 / Mar 2018 / Dec 17 / Nov17."""
    if not name:
        return None
    hit = ISO_NAME_RE.search(name)
    if hit:
        year, month = int(hit.group(1)), int(hit.group(2))
        if 1 <= month <= 12:
            return year, month
    hit = NAMED_NAME_RE.search(name)
    if hit:
        month = MONTH_NAMES.get(hit.group(1).lower())
        raw = hit.group(2)
        year = int(raw) if len(raw) == 4 else 2000 + int(raw)
        if month and 1990 <= year <= 2100:
            return year, month
    return None


def _month_from_title(value: Any) -> tuple[int, int] | None:
    """Read a month from a title cell: '12月 -26' or a real date value."""
    if isinstance(value, (datetime, date)):
        return value.year, value.month
    text = clean(value)
    if not text:
        return None
    found = MONTH_RE.search(text)
    if not found:
        return None
    month = int(found.group(1))
    if not 1 <= month <= 12:
        return None
    year = None
    four = YEAR4_RE.search(text)
    if four:
        year = int(four.group(1))
    else:
        two = YEAR2_RE.search(text)
        if two:
            year = 2000 + int(two.group(1))
    if year is None:
        return None
    return year, month


def _resolve_strict(days: list[tuple[int, int]],
                    weekday_map: dict[int, int],
                    base_year: int, base_month: int) -> dict[int, date] | None:
    """Resolve [(column, day)] into dates anchored on base month.

    Returns None when the result contradicts the Sun..Sat header.
    """
    resolved: dict[int, date] = {}
    cursor_y, cursor_m = base_year, base_month
    previous = None
    for column, day in sorted(days):
        if previous is not None and day <= previous:
            cursor_m += 1
            if cursor_m > 12:
                cursor_m = 1
                cursor_y += 1
        try:
            current = date(cursor_y, cursor_m, day)
        except ValueError:
            return None
        expected = weekday_map.get(column)
        if expected is not None and current.weekday() != expected:
            return None
        resolved[column] = current
        previous = day
    return resolved or None


def _resolve_loose(days: list[tuple[int, int]],
                   base_year: int, base_month: int) -> dict[int, date]:
    """Last-resort resolution: sequential rollover, no weekday validation."""
    resolved = {}
    cursor_y, cursor_m = base_year, base_month
    previous = None
    for column, day in sorted(days):
        if previous is not None and day <= previous:
            cursor_m += 1
            if cursor_m > 12:
                cursor_m = 1
                cursor_y += 1
        try:
            resolved[column] = date(cursor_y, cursor_m, day)
        except ValueError:
            pass
        previous = day
    return resolved


# -------------------------------------------------------------------- grids --

def _grid(worksheet) -> dict[tuple[int, int], Any]:
    cells: dict[tuple[int, int], Any] = {}
    for index, row in enumerate(
        worksheet.iter_rows(min_col=1, max_col=MAX_SCAN_COL, values_only=True), start=1
    ):
        if index > MAX_SCAN_ROW:
            break
        for column, value in enumerate(row, start=1):
            if value is None:
                continue
            if clean(value) == "":
                continue
            cells[(index, column)] = value
    return cells


def _store_header(grid, row: int, band_start: int) -> dict | None:
    raw = clean(grid.get((row, band_start + STORE_HEAD_OFFSET)))
    if not raw:
        return None
    match = STORE_RE.match(raw)
    if not match or not CJK_RE.search(raw):
        return None

    code = match.group(1).zfill(2)
    name = re.sub(r"\s+", "", match.group(2))

    # Confirm it is a block title. Normally the next row reads Sun..Sat, but a
    # few sheets have a damaged weekday row, so accept a month label or a date
    # row underneath as well.
    next_row = " ".join(clean(grid.get((row + 1, band_start + i))) for i in range(SPAN)).lower()
    weekday_hits = sum(1 for key in WEEKDAY_KEYS if key in next_row)
    has_month = bool(_month_from_title(grid.get((row, band_start))))
    below_days = sum(1 for i in range(SPAN)
                     if parse_day_cell(grid.get((row + 1, band_start + i)))[0] is not None)
    if weekday_hits >= 2 or has_month or below_days >= 3:
        return {"code": code, "name": name}
    return None


def _weekday_map(grid, header_row: int, band_start: int) -> dict[int, int]:
    """Column -> weekday index.

    Starts from the positional default (the band is always Sun..Sat) and lets
    explicit labels override it. Sheets with a corrupted weekday row still get
    a complete, correct mapping.
    """
    mapping: dict[int, int] = {
        band_start + offset: (6 if offset == 0 else offset - 1) for offset in range(SPAN)
    }
    for offset in range(SPAN):
        text = clean(grid.get((header_row, band_start + offset))).lower()
        for key, index in WEEKDAY_KEYS.items():
            if text.startswith(key):
                mapping[band_start + offset] = index
                break
    return mapping


# ------------------------------------------------------------------- parser --

def _parse_sheet(worksheet, fallback: tuple[int, int]) -> dict | None:
    grid = _grid(worksheet)
    if not grid:
        return None
    max_row = max(row for row, _ in grid)
    sheet_name = worksheet.title or ""

    blocks = []
    for band_start in BAND_STARTS:
        headers = [(row, _store_header(grid, row, band_start))
                   for row in range(1, max_row + 1)]
        headers = [(row, head) for row, head in headers if head]
        for position, (header_row, head) in enumerate(headers):
            block_end = headers[position + 1][0] - 1 if position + 1 < len(headers) else max_row
            blocks.append({
                "band": band_start,
                "header_row": header_row,
                "end": block_end,
                "code": head["code"],
                "name": head["name"],
                "weekday_map": _weekday_map(grid, header_row + 1, band_start),
                "weeks": [],
            })

    if not blocks:
        return None

    # collect weeks first so the month can be decided before dates are fixed
    for block in blocks:
        current = None
        for row in range(block["header_row"] + 1, block["end"] + 1):
            filled = [(block["band"] + offset, grid.get((row, block["band"] + offset)))
                      for offset in range(SPAN)]
            filled = [(column, value) for column, value in filled if clean(value)]
            if not filled:
                continue
            parsed = [(column, *parse_day_cell(value)) for column, value in filled]
            day_cells = [(column, day, extra) for column, day, extra in parsed if day is not None]
            is_date_row = (
                len(day_cells) == len(filled)
                or (len(day_cells) >= 4 and len(day_cells) >= len(filled) - 1)
            )
            if is_date_row:
                current = {"days": [(column, day) for column, day, _ in day_cells], "cells": []}
                block["weeks"].append(current)
                for column, day, extra in day_cells:
                    if extra:
                        current["cells"].append((column, extra, f"{get_column_letter(column)}{row}"))
            elif current is not None:
                for column, value in filled:
                    current["cells"].append(
                        (column, clean(value), f"{get_column_letter(column)}{row}")
                    )

    # ---- decide which month this sheet represents -------------------------
    candidates: list[tuple[int, int]] = []

    def add(month_pair):
        if not month_pair:
            return
        year, month = month_pair
        if 1990 <= year <= 2100 and 1 <= month <= 12 and (year, month) not in candidates:
            candidates.append((year, month))

    add(_month_from_name(sheet_name))
    for band_start in BAND_STARTS:
        add(_month_from_title(grid.get((1, band_start))))
    if not candidates:
        add(fallback)
    for base in list(candidates):
        for neighbour in _adjacent_months(*base):
            add(neighbour)

    best = candidates[0]
    best_score = -1
    for year, month in candidates:
        score = 0
        for block in blocks:
            for week in block["weeks"]:
                if _resolve_strict(week["days"], block["weekday_map"], year, month):
                    score += 1
        if score > best_score:
            best, best_score = (year, month), score
    base_year, base_month = best

    # ---- build records ----------------------------------------------------
    records: list[dict] = []
    statuses: list[dict] = []
    store_names: dict[str, str] = {}
    store_counts: dict[str, int] = {}
    people_display: dict[str, str] = {}
    people_count: dict[str, int] = {}

    for block in blocks:
        store_code = block["code"]
        store_names.setdefault(store_code, block["name"])
        for week in block["weeks"]:
            resolved = _resolve_strict(week["days"], block["weekday_map"],
                                       base_year, base_month)
            if resolved is None:
                resolved = _resolve_loose(week["days"], base_year, base_month)
            for column, text, cell_ref in week["cells"]:
                target = resolved.get(column)
                if target is None or not text:
                    continue
                if not is_person_name(text):
                    statuses.append({"date": target.isoformat(), "store": store_code,
                                     "status": text})
                    continue
                key = _norm_key(text)
                if key not in people_display:
                    people_display[key] = re.sub(r"\s+", " ", text).strip()
                people_count[key] = people_count.get(key, 0) + 1
                store_counts[store_code] = store_counts.get(store_code, 0) + 1
                records.append({
                    "key": key,
                    "name": people_display[key],
                    "date": target.isoformat(),
                    "store": store_code,
                    "cell": cell_ref,
                    "sheet": sheet_name,
                })

    if not records:
        return None

    # dedupe identical (person, date, store)
    seen = set()
    unique_records = []
    for record in records:
        signature = (record["key"], record["date"], record["store"])
        if signature in seen:
            continue
        seen.add(signature)
        unique_records.append(record)
    duplicates = len(records) - len(unique_records)

    # drop stray dates far outside the month
    anchor = date(base_year, base_month, 15)
    unique_records = [r for r in unique_records
                      if abs((date.fromisoformat(r["date"]) - anchor).days) <= 45]
    unique_records.sort(key=lambda r: (r["date"], r["store"], r["key"]))

    days = sorted({r["date"] for r in unique_records})
    stores = sorted(
        ({"code": code, "name": name, "label": f"{code} {name}",
          "count": store_counts.get(code, 0)} for code, name in store_names.items()),
        key=lambda s: s["code"],
    )
    people = sorted(
        ({"key": key, "name": name, "count": people_count.get(key, 0)}
         for key, name in people_display.items()),
        key=lambda p: p["name"].casefold(),
    )

    bucket: dict[tuple[str, str], set[str]] = {}
    for record in unique_records:
        bucket.setdefault((record["key"], record["date"]), set()).add(record["store"])
    conflicts = [
        {"key": key, "name": people_display.get(key, key), "date": day,
         "stores": sorted(codes)}
        for (key, day), codes in sorted(bucket.items()) if len(codes) > 1
    ]

    warnings = []
    if duplicates:
        warnings.append(f"已自動合併 {duplicates} 個重複排班格")
    if statuses:
        warnings.append(f"偵測到 {len(statuses)} 個非人名標記（OFF／假期／備註），未計入班次")

    month_key = f"{base_year:04d}-{base_month:02d}"
    return {
        "month": month_key,
        "label": f"{base_year} 年 {base_month} 月",
        "year": base_year,
        "month_num": base_month,
        "sheet": sheet_name,
        "source": "月度更表",
        "parsed_at": datetime.now().isoformat(timespec="seconds"),
        "stores": stores,
        "people": people,
        "days": days,
        "records": unique_records,
        "conflicts": conflicts,
        "statuses": statuses,
        "warnings": warnings,
        "stats": {
            "stores": len(stores),
            "people": len(people),
            "shifts": len(unique_records),
            "conflicts": len(conflicts),
        },
    }


def _merge_into(target: dict, extra: dict) -> None:
    """Merge two parses of the same month (two sheets with the same month)."""
    known = {(r["key"], r["date"], r["store"]) for r in target["records"]}
    for record in extra["records"]:
        if (record["key"], record["date"], record["store"]) not in known:
            target["records"].append(record)
            known.add((record["key"], record["date"], record["store"]))

    stores = {s["code"]: s for s in target["stores"]}
    for store in extra["stores"]:
        stores.setdefault(store["code"], store)
    target["stores"] = sorted(stores.values(), key=lambda s: s["code"])

    people = {p["key"]: p for p in target["people"]}
    for person in extra["people"]:
        people.setdefault(person["key"], person)
    target["people"] = sorted(people.values(), key=lambda p: p["name"].casefold())

    target["records"].sort(key=lambda r: (r["date"], r["store"], r["key"]))
    target["days"] = sorted({r["date"] for r in target["records"]})
    target["warnings"] = list(dict.fromkeys(target["warnings"] + extra["warnings"]))

    bucket: dict[tuple[str, str], set[str]] = {}
    for record in target["records"]:
        bucket.setdefault((record["key"], record["date"]), set()).add(record["store"])
    target["conflicts"] = [
        {"key": key, "name": next((p["name"] for p in target["people"] if p["key"] == key), key),
         "date": day, "stores": sorted(codes)}
        for (key, day), codes in sorted(bucket.items()) if len(codes) > 1
    ]
    target["stats"] = {
        "stores": len(target["stores"]),
        "people": len(target["people"]),
        "shifts": len(target["records"]),
        "conflicts": len(target["conflicts"]),
    }


def parse_workbook(path, fallback_month: tuple[int, int] | None = None) -> dict[str, dict]:
    """Parse every sheet of a workbook into {YYYY-MM: month_data}."""
    today = date.today()
    fallback = fallback_month or (today.year, today.month)

    workbook = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        months: dict[str, dict] = {}
        for worksheet in workbook.worksheets:
            try:
                result = _parse_sheet(worksheet, fallback)
            except Exception:  # noqa: BLE001 — one bad sheet must not kill the import
                continue
            if not result:
                continue
            key = result["month"]
            if key in months:
                _merge_into(months[key], result)
            else:
                months[key] = result
    finally:
        workbook.close()

    return dict(sorted(months.items(), reverse=True))


def parse_file(path, fallback_month: tuple[int, int] | None = None) -> dict | None:
    """Convenience wrapper: the newest month inside the workbook."""
    months = parse_workbook(path, fallback_month)
    if not months:
        return None
    return next(iter(months.values()))


def store_colors(stores: list[dict]) -> dict[str, dict]:
    """Stable colour per store code."""
    palette = {}
    for index, store in enumerate(stores):
        background, ink, ring = PALETTE[index % len(PALETTE)]
        palette[store["code"]] = {"bg": background, "ink": ink, "ring": ring}
    return palette


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else "sample/roster_source.xlsx"
    result = parse_workbook(target)
    print(f"{len(result)} months: {min(result)} -> {max(result)}")
    for key in list(result)[:6]:
        data = result[key]
        print(f"  {key}: {data['stats']['stores']} stores, "
              f"{data['stats']['people']} people, {data['stats']['shifts']} shifts, "
              f"{data['stats']['conflicts']} conflicts  (sheet {data['sheet']})")
