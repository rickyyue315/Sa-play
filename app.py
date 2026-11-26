"""生活更表 — turn the monthly store roster into a per-person schedule.

Run locally:      python app.py
Production:       gunicorn app:app --bind 0.0.0.0:$PORT
"""

from __future__ import annotations

import csv
import io
import json
import os
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from zipfile import BadZipFile

from flask import (Flask, Response, abort, flash, jsonify, redirect,
                   render_template, request, url_for)

from parser import parse_workbook, store_colors
from svg_export import build_person_svg, build_svg

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data"))
ROSTER_DIR = DATA_DIR / "rosters"
UPLOAD_DIR = DATA_DIR / "uploads"
SEED_DIR = BASE_DIR / "seed" / "rosters"
SAMPLE_FILE = BASE_DIR / "sample" / "roster_source.xlsx"

for folder in (ROSTER_DIR, UPLOAD_DIR):
    folder.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 48 * 1024 * 1024
app.secret_key = os.environ.get("SECRET_KEY", "roster-viewer-local-key")

# Optional HTTP Basic auth — set both to protect a public deployment.
APP_USER = os.environ.get("APP_USER", "").strip()
APP_PASS = os.environ.get("APP_PASS", "").strip()

HKT = timezone(timedelta(hours=8))
# indexed by date.weekday(): Monday = 0 ... Sunday = 6
WEEKDAY_LABEL = "一二三四五六日"
# The newest roster month plus the two before it; older months are deleted.
KEEP_MONTHS = 3

# Cache is keyed on a signature of the roster directory, not just filled once:
# gunicorn runs two workers, so an in-process "already computed" flag would go
# stale in whichever worker did not handle the upload.
_CACHE: dict[str, object] = {"sig": None, "months": None, "index": None}


@app.before_request
def _guard():
    if not (APP_USER and APP_PASS):
        return None
    if request.path in {"/health", "/favicon.ico"}:
        return None
    auth = request.authorization
    if auth and auth.username == APP_USER and auth.password == APP_PASS:
        return None
    return Response("需要登入", 401,
                    {"WWW-Authenticate": 'Basic realm="Roster", charset="UTF-8"'})


# ------------------------------------------------------------------ storage --

def roster_path(month: str) -> Path:
    return ROSTER_DIR / f"{month}.json"


def _roster_signature() -> tuple:
    """(name, mtime, size) of every roster file — cheap, and consistent
    across workers because it comes from the filesystem, not process state."""
    entries = []
    for path in ROSTER_DIR.glob("*.json"):
        if path.name.startswith(("_", ".")):
            continue
        try:
            info = path.stat()
        except OSError:
            continue
        entries.append((path.name, info.st_mtime_ns, info.st_size))
    return tuple(sorted(entries))


def available_months() -> list[str]:
    """Every loaded month, newest first."""
    signature = _roster_signature()
    if _CACHE["sig"] != signature:
        _CACHE["sig"] = signature
        _CACHE["months"] = sorted((name[:-5] for name, _mtime, _size in signature),
                                  reverse=True)
        _CACHE["index"] = None
    return _CACHE["months"]  # type: ignore[return-value]


def invalidate() -> None:
    _CACHE["sig"] = None
    _CACHE["months"] = None
    _CACHE["index"] = None


def prune_months() -> list[str]:
    """Delete roster files outside the newest KEEP_MONTHS; return the removed months."""
    removed = available_months()[KEEP_MONTHS:]
    for month in removed:
        roster_path(month).unlink(missing_ok=True)
    invalidate()
    return removed


def dataset_index() -> dict:
    """Summary of the whole dataset, computed once per process."""
    if _CACHE["index"] is None:
        months = available_months()
        shifts = 0
        people: set[str] = set()
        for month in months:
            try:
                payload = json.loads(roster_path(month).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            shifts += payload.get("stats", {}).get("shifts", 0)
            people.update(p["key"] for p in payload.get("people", []))
        _CACHE["index"] = {
            "months": len(months),
            "shifts": shifts,
            "people": len(people),
            "first": months[-1] if months else None,
            "last": months[0] if months else None,
        }
    return _CACHE["index"]  # type: ignore[return-value]


def roster_neighbours(month: str) -> tuple[str | None, str | None]:
    """(older, newer) month around the given one, following the loaded list."""
    months = available_months()
    if month not in months:
        return None, None
    index = months.index(month)
    newer = months[index - 1] if index > 0 else None
    older = months[index + 1] if index + 1 < len(months) else None
    return older, newer


def load_roster(month: str | None = None) -> dict | None:
    months = available_months()
    if not months:
        return None
    if month not in months:
        month = months[0]
    target = roster_path(month)
    if not target.exists():
        return None
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def save_roster(data: dict) -> Path:
    target = roster_path(data["month"])
    # Write then rename: another worker can be mid-read, and a half-written
    # JSON would surface as an empty month.
    staging = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    staging.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                       encoding="utf-8")
    os.replace(staging, target)
    return target


def bootstrap() -> None:
    """First boot: seed from prebuilt data, else parse the bundled workbook."""
    if available_months():
        return
    if SEED_DIR.exists() and any(SEED_DIR.glob("*.json")):
        for source in SEED_DIR.glob("*.json"):
            shutil.copy2(source, ROSTER_DIR / source.name)
        prune_months()
        return
    if not SAMPLE_FILE.exists():
        return
    try:
        months = parse_workbook(SAMPLE_FILE)
        for month in sorted(months)[-KEEP_MONTHS:]:
            save_roster(months[month])
        invalidate()
    except Exception as exc:  # noqa: BLE001 — never block startup
        app.logger.warning("sample bootstrap failed: %s", exc)


bootstrap()


# ------------------------------------------------------------- view helpers --

def day_meta(days: list[str]) -> list[dict]:
    out = []
    previous_month = None
    current_day = datetime.now(HKT).date().isoformat()
    for iso in days:
        current = date.fromisoformat(iso)
        out.append({
            "iso": iso,
            "day": current.day,
            "weekday": WEEKDAY_LABEL[current.weekday()],
            "weekend": current.weekday() >= 5,
            "month": current.month,
            "month_start": previous_month is not None and current.month != previous_month,
            "is_today": iso == current_day,
        })
        previous_month = current.month
    return out


def decorate(data: dict) -> dict:
    colors = store_colors(data["stores"])
    stores = [{**store, "color": colors[store["code"]]} for store in data["stores"]]
    return {**data, "stores": stores, "color_of": colors,
            "store_map": {s["code"]: s["label"] for s in stores},
            "store_name_map": {s["code"]: s["name"] for s in stores}}


def build_matrix(data: dict) -> list[dict]:
    by_person_day: dict[tuple[str, str], list[str]] = {}
    for record in data["records"]:
        by_person_day.setdefault((record["key"], record["date"]), []).append(record["store"])

    conflict_keys = {(item["key"], item["date"]) for item in data["conflicts"]}
    rows = []
    for person in data["people"]:
        cells = []
        for iso in data["days"]:
            codes = by_person_day.get((person["key"], iso), [])
            cells.append({
                "codes": codes,
                "conflict": (person["key"], iso) in conflict_keys,
                "empty": not codes,
            })
        rows.append({**person, "cells": cells, "days": sum(1 for cell in cells if not cell["empty"])})
    return rows


def person_stats(data: dict, key: str) -> dict:
    """Working days (two stores on one day count once), days off, and working days per store."""
    records = [r for r in data["records"] if r["key"] == key]
    worked = sorted({r["date"] for r in records})
    days_at: dict[str, set[str]] = {}
    for record in records:
        days_at.setdefault(record["store"], set()).add(record["date"])
    name_of = {s["code"]: s for s in data["stores"]}
    distribution = sorted(
        ({"store": name_of[c], "count": len(d)} for c, d in days_at.items() if c in name_of),
        key=lambda item: (-item["count"], item["store"]["code"]),
    )
    return {
        "days": len(worked),
        "off": len(data["days"]) - len(worked),
        "stores": len(days_at),
        "distribution": distribution,
        "first": worked[0] if worked else None,
        "last": worked[-1] if worked else None,
    }


def calendar_grid(data: dict, key: str | None = None) -> list[list[dict]]:
    """Sunday-first grid for the roster month, trimmed to the weeks it needs."""
    import calendar as _calendar

    first = date(data["year"], data["month_num"], 1)
    offset = (first.weekday() + 1) % 7          # days from Sunday to the 1st
    start = first - timedelta(days=offset)
    month_days = _calendar.monthrange(data["year"], data["month_num"])[1]
    week_count = -(-(offset + month_days) // 7)  # ceil division

    mapping: dict[str, list[dict]] = {}
    for record in data["records"]:
        if key is None or record["key"] == key:
            mapping.setdefault(record["date"], []).append(record)

    weeks = []
    for week in range(week_count):
        cells = []
        for offset_day in range(7):
            current = start + timedelta(days=week * 7 + offset_day)
            iso = current.isoformat()
            cells.append({
                "iso": iso,
                "day": current.day,
                "weekday": WEEKDAY_LABEL[current.weekday()],
                "out": current.month != data["month_num"] or current.year != data["year"],
                "weekend": current.weekday() >= 5,
                "records": mapping.get(iso, []),
            })
        weeks.append(cells)
    return weeks


def today_iso() -> str:
    return datetime.now(HKT).date().isoformat()


def month_label(month: str) -> str:
    return f"{month[:4]} 年 {int(month[5:7])} 月"


# ------------------------------------------------------------------- routes --

@app.context_processor
def inject_globals():
    months = available_months()
    grouped: dict[str, list[str]] = {}
    for month in months:
        grouped.setdefault(month[:4], []).append(month)
    return {
        "all_months": months,
        "months_by_year": sorted(grouped.items(), reverse=True),
        "dataset": dataset_index(),
        "today": today_iso(),
        "month_label": month_label,
    }


@app.get("/")
def index():
    data = load_roster(request.args.get("m"))
    if not data:
        return render_template("empty.html"), 200

    data = decorate(data)
    view = request.args.get("view", "people")
    if view not in {"people", "stores", "today"}:
        view = "people"

    days = day_meta(data["days"])
    query = request.args.get("q", "").strip()
    matrix = build_matrix(data) if view == "people" else []
    if query:
        needle = query.casefold()
        matrix = [row for row in matrix if needle in row["name"].casefold()]

    older, newer = roster_neighbours(data["month"])
    context = {
        "data": data,
        "view": view,
        "days": days,
        "matrix": matrix,
        "query": query,
        "older_month": older,
        "newer_month": newer,
    }

    if view == "stores":
        per_store: dict[str, dict[str, list[str]]] = {}
        for record in data["records"]:
            per_store.setdefault(record["store"], {}).setdefault(record["date"], []).append(record["name"])
        context["store_rows"] = [
            {**store,
             "days": {iso: sorted(per_store.get(store["code"], {}).get(iso, []), key=str.casefold)
                      for iso in data["days"]}}
            for store in data["stores"]
        ]

    if view == "today":
        target = request.args.get("d") or today_iso()
        if target not in data["days"]:
            target = data["days"][0]
        grouped: dict[str, list[dict]] = {}
        for record in data["records"]:
            if record["date"] == target:
                grouped.setdefault(record["store"], []).append(record)
        context["selected_day"] = target
        context["day_groups"] = [
            {**store, "people": sorted(grouped.get(store["code"], []), key=lambda r: r["name"].casefold())}
            for store in data["stores"]
        ]
        context["day_index"] = data["days"].index(target)
        context["day_total"] = sum(len(v) for v in grouped.values())

    return render_template("index.html", **context)


@app.get("/person/<key>")
def person(key: str):
    data = load_roster(request.args.get("m"))
    if not data:
        return redirect(url_for("index"))
    data = decorate(data)
    match = next((p for p in data["people"] if p["key"] == key.casefold()), None)
    if not match:
        abort(404)
    older, newer = roster_neighbours(data["month"])
    return render_template(
        "person.html",
        data=data,
        person=match,
        stats=person_stats(data, match["key"]),
        weeks=calendar_grid(data, match["key"]),
        older_month=older,
        newer_month=newer,
    )


@app.get("/store/<code>")
def store(code: str):
    data = load_roster(request.args.get("m"))
    if not data:
        return redirect(url_for("index"))
    data = decorate(data)
    match = next((s for s in data["stores"] if s["code"] == code.zfill(2)), None)
    if not match:
        abort(404)

    grouped: dict[str, list[dict]] = {}
    for record in data["records"]:
        if record["store"] == match["code"]:
            grouped.setdefault(record["date"], []).append(record)
    entries = [
        {"iso": iso, "weekday": WEEKDAY_LABEL[date.fromisoformat(iso).weekday()],
         "day": date.fromisoformat(iso).day,
         "people": sorted(rows, key=lambda r: r["name"].casefold())}
        for iso, rows in sorted(grouped.items())
    ]
    older, newer = roster_neighbours(data["month"])
    return render_template(
        "store.html",
        data=data,
        store=match,
        entries=entries,
        weeks=calendar_grid(data),
        total=sum(len(e["people"]) for e in entries),
        older_month=older,
        newer_month=newer,
    )


@app.post("/upload")
def upload():
    file = request.files.get("file")
    if not file or not file.filename:
        flash("請先選擇一個 .xlsx 檔案", "error")
        return redirect(url_for("index"))

    suffix = Path(file.filename).suffix.lower()
    if suffix not in {".xlsx", ".xlsm"}:
        flash("只支援 .xlsx / .xlsm 格式", "error")
        return redirect(url_for("index"))

    stamp = datetime.now(HKT).strftime("%Y%m%d-%H%M%S")
    saved = UPLOAD_DIR / f"{stamp}.xlsx"
    file.save(saved)

    try:
        months = parse_workbook(saved)
    except BadZipFile:
        flash("這個檔案不是有效的 .xlsx（可能是舊版 .xls 或檔案已損壞），"
              "請用 Excel 另存為 .xlsx 後再試。", "error")
        return redirect(url_for("index"))
    except Exception:  # noqa: BLE001
        app.logger.exception("parse failed")
        flash("解析失敗：檔案格式與預期的月度更表不同。", "error")
        return redirect(url_for("index"))

    if not months:
        flash("檔案讀到了，但找不到任何排班資料。請確認格式是否為月度更表。", "error")
        return redirect(url_for("index"))

    # Only the newest month in the workbook. Saving first (overwriting any stored
    # copy of that month) and pruning afterwards keeps the store from going empty.
    target = max(months)
    payload = months[target]
    current = available_months()
    retained = sorted({*current, target}, reverse=True)[:KEEP_MONTHS]
    if target not in retained:
        flash(f"這個檔案最新只到 {payload['label']}，比目前保留的月份更早，因此沒有保存。", "error")
        return redirect(url_for("index"))

    replaced = target in current
    save_roster(payload)
    removed = prune_months()

    stats = payload["stats"]
    kept = "、".join(month_label(m) for m in sorted(available_months()))
    text = (f"已{'覆蓋' if replaced else '載入'} {payload['label']}：{stats['shifts']} 個班次、"
            f"{stats['people']} 位同事、{stats['stores']} 間店舖。目前保留：{kept}。")
    if removed:
        text += f" 已刪除：{'、'.join(month_label(m) for m in sorted(removed))}。"
    flash(text, "ok")
    return redirect(url_for("index", m=target))


@app.get("/export.svg")
def export_svg():
    data = load_roster(request.args.get("m"))
    if not data:
        abort(404)
    key = request.args.get("person", "").strip().casefold()
    if key:
        match = next((p for p in data["people"] if p["key"] == key), None)
        if not match:
            abort(404)
        svg = build_person_svg(data, match, person_stats(data, key), calendar_grid(data, key))
        stem = f"roster-{data['month']}-{key}"
    else:
        svg = build_svg(data)
        stem = f"roster-{data['month']}"
    headers = {}
    if request.args.get("download"):
        headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(stem + '.svg', safe='')}"
    return Response(svg, mimetype="image/svg+xml; charset=utf-8", headers=headers)


@app.get("/export.csv")
def export_csv():
    data = load_roster(request.args.get("m"))
    if not data:
        abort(404)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["日期", "星期", "店號", "店舖", "同事", "來源格"])
    name_of = {s["code"]: s["name"] for s in data["stores"]}
    for record in data["records"]:
        current = date.fromisoformat(record["date"])
        writer.writerow([
            record["date"], f"星期{WEEKDAY_LABEL[current.weekday()]}",
            record["store"], name_of.get(record["store"], ""),
            record["name"], record.get("cell", ""),
        ])
    payload = "\ufeff" + buffer.getvalue()
    filename = f"roster-{data['month']}.csv"
    return Response(
        payload,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/roster.json")
def api_roster():
    data = load_roster(request.args.get("m"))
    if not data:
        abort(404)
    return jsonify(data)


@app.get("/api/months.json")
def api_months():
    return jsonify({"months": available_months(), **dataset_index()})


@app.get("/health")
def health():
    return {"ok": True, "months": len(available_months())}


@app.errorhandler(404)
def not_found(_error):
    return render_template("404.html"), 404


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=bool(os.environ.get("DEBUG")))
