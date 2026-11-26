"""Server-side SVG posters: a month's roster, or one person's calendar.

Pure <rect>/<text>/<path> — no foreignObject, no external CSS — so the browser
can safely rasterise it to JPEG on a canvas without tainting.
"""

from __future__ import annotations

from datetime import date, datetime

from parser import store_colors

FONT = ("-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang HK', "
        "'Noto Sans CJK TC', 'Microsoft JhengHei', 'Helvetica Neue', Arial, sans-serif")

PAPER = "#F6F3EE"
INK = "#17150F"
INK_2 = "#4B463D"
MUTED = "#8B8376"
FAINT = "#B3AB9E"
LINE = "#E6DFD3"
LINE_SOFT = "#F0EBE2"
WEEKEND = "#FBF8F2"
CONFLICT_BG = "#FCEBE7"
CONFLICT_INK = "#A32B1C"
CONFLICT_RING = "#EFBFB4"
ACCENT = "#A8462A"

PAD = 56
NAME_W = 204
CELL_W = 44
ROW_H = 36
HEADER_H = 46
WEEKDAY = "日一二三四五六"

PERSON_CELL_W = 128
PERSON_CELL_GAP = 8
PERSON_CELL_MIN_H = 92
PERSON_CHIP_H = 22
PERSON_CHIP_STEP = 26


def _esc(text: str) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def _em(text: str) -> float:
    """Approximate width in font-sizes: CJK counts 1, Latin 0.6."""
    return sum(1.0 if ord(char) >= 0x2E80 else 0.6 for char in text)


def _clip(text: str, em: float) -> str:
    if _em(text) <= em:
        return text
    while text and _em(text + "…") > em:
        text = text[:-1]
    return text + "…"


def build_svg(data: dict) -> str:
    stores = data["stores"]
    colors = store_colors(stores)
    days = data["days"]
    people = data["people"]

    day_meta = []
    for iso in days:
        current = date.fromisoformat(iso)
        day_meta.append({
            "iso": iso,
            "day": current.day,
            "weekday": WEEKDAY[current.weekday()],
            "weekend": current.weekday() >= 5,
        })

    by_person_day: dict[tuple[str, str], list[str]] = {}
    for record in data["records"]:
        by_person_day.setdefault((record["key"], record["date"]), []).append(record["store"])
    conflicts = {(c["key"], c["date"]) for c in data["conflicts"]}
    worked_days = {
        p["key"]: sum(1 for iso in days if (p["key"], iso) in by_person_day) for p in people
    }

    table_w = NAME_W + len(days) * CELL_W
    width = table_w + PAD * 2
    table_top = 178
    table_h = HEADER_H + len(people) * ROW_H
    legend_rows = -(-len(stores) // 6)
    legend_top = table_top + table_h + 34
    height = legend_top + 30 + legend_rows * 26 + 46

    out: list[str] = []
    add = out.append

    add(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{_esc(data["label"])} 生活更表">')
    add(f'<title>{_esc(data["label"])} · 生活更表</title>')
    add(f'<desc>{len(stores)} 間店舖，{len(people)} 位同事，{data["stats"]["shifts"]} 個班次</desc>')
    add(f'<rect width="{width}" height="{height}" fill="{PAPER}"/>')

    # ---------------------------------------------------------------- header
    add(f'<text x="{PAD}" y="66" font-family="{FONT}" font-size="38" font-weight="700" '
        f'fill="{INK}" letter-spacing="-1.2">{_esc(data["label"])}</text>')
    add(f'<text x="{PAD}" y="96" font-family="{FONT}" font-size="13" fill="{MUTED}" '
        f'letter-spacing="2.4">生活更表 · 研究用途</text>')

    stat_text = (f'{len(stores)} 間店舖　·　{len(people)} 位同事　·　'
                 f'{data["stats"]["shifts"]} 個班次')
    add(f'<text x="{width - PAD}" y="70" text-anchor="end" font-family="{FONT}" '
        f'font-size="14" fill="{INK_2}">{_esc(stat_text)}</text>')
    if data["stats"]["conflicts"]:
        add(f'<text x="{width - PAD}" y="94" text-anchor="end" font-family="{FONT}" '
            f'font-size="11.5" fill="{CONFLICT_INK}">'
            f'{data["stats"]["conflicts"]} 個同日跨店，需覆核</text>')

    # ------------------------------------------------------------------ table
    add(f'<rect x="{PAD}" y="{table_top}" width="{table_w}" height="{table_h}" '
        f'fill="#FFFFFF" stroke="{LINE}"/>')

    # weekend column bands
    for index, meta in enumerate(day_meta):
        if not meta["weekend"]:
            continue
        x = PAD + NAME_W + index * CELL_W
        add(f'<rect x="{x}" y="{table_top}" width="{CELL_W}" height="{table_h}" fill="{WEEKEND}"/>')

    # day header
    add(f'<rect x="{PAD}" y="{table_top}" width="{table_w}" height="{HEADER_H}" '
        f'fill="#FFFFFF" fill-opacity="0.86"/>')
    add(f'<text x="{PAD + 14}" y="{table_top + 29}" font-family="{FONT}" font-size="11" '
        f'font-weight="700" fill="{MUTED}" letter-spacing="2">同事</text>')
    add(f'<text x="{PAD + NAME_W - 12}" y="{table_top + 29}" text-anchor="end" '
        f'font-family="{FONT}" font-size="10.5" fill="{FAINT}">上班日數</text>')

    for index, meta in enumerate(day_meta):
        cx = PAD + NAME_W + index * CELL_W + CELL_W / 2
        add(f'<text x="{cx:.1f}" y="{table_top + 22}" text-anchor="middle" '
            f'font-family="{FONT}" font-size="12.5" font-weight="700" '
            f'fill="{INK}">{meta["day"]}</text>')
        add(f'<text x="{cx:.1f}" y="{table_top + 37}" text-anchor="middle" '
            f'font-family="{FONT}" font-size="9" fill="{FAINT}">{meta["weekday"]}</text>')

    for index, meta in enumerate(day_meta):
        if index == 0 or meta["weekday"] != "日":
            continue
        x = PAD + NAME_W + index * CELL_W
        add(f'<line x1="{x}" y1="{table_top}" x2="{x}" y2="{table_top + table_h}" '
            f'stroke="{LINE}" stroke-opacity="0.75"/>')

    add(f'<line x1="{PAD}" y1="{table_top + HEADER_H}" x2="{PAD + table_w}" '
        f'y2="{table_top + HEADER_H}" stroke="{LINE}"/>')
    add(f'<line x1="{PAD + NAME_W}" y1="{table_top}" x2="{PAD + NAME_W}" '
        f'y2="{table_top + table_h}" stroke="{LINE_SOFT}"/>')

    # rows
    for row_index, person in enumerate(people):
        y = table_top + HEADER_H + row_index * ROW_H
        baseline = y + ROW_H / 2 + 4.5

        if row_index:
            add(f'<line x1="{PAD}" y1="{y}" x2="{PAD + table_w}" y2="{y}" '
                f'stroke="{LINE_SOFT}"/>')

        add(f'<text x="{PAD + 14}" y="{baseline:.1f}" font-family="{FONT}" font-size="12.5" '
            f'font-weight="600" fill="{INK}">{_esc(person["name"])}</text>')
        add(f'<text x="{PAD + NAME_W - 12}" y="{baseline:.1f}" text-anchor="end" '
            f'font-family="{FONT}" font-size="10" fill="{MUTED}">{worked_days[person["key"]]}</text>')

        for index, meta in enumerate(day_meta):
            codes = by_person_day.get((person["key"], meta["iso"]), [])
            if not codes:
                cx = PAD + NAME_W + index * CELL_W + CELL_W / 2
                add(f'<circle cx="{cx:.1f}" cy="{y + ROW_H / 2:.1f}" r="1.8" fill="#E8E1D4"/>')
                continue

            is_conflict = (person["key"], meta["iso"]) in conflicts
            if is_conflict:
                bg, ink, ring = CONFLICT_BG, CONFLICT_INK, CONFLICT_RING
                label = "/".join(codes)
                chip_w = 42
            else:
                palette = colors[codes[0]]
                bg, ink, ring = palette["bg"], palette["ink"], palette["ring"]
                label = codes[0]
                chip_w = 30

            cx = PAD + NAME_W + index * CELL_W + CELL_W / 2
            add(f'<rect x="{cx - chip_w / 2:.1f}" y="{y + (ROW_H - 22) / 2:.1f}" '
                f'width="{chip_w}" height="22" rx="6" fill="{bg}" stroke="{ring}"/>')
            add(f'<text x="{cx:.1f}" y="{y + ROW_H / 2 + 3.9:.1f}" text-anchor="middle" '
                f'font-family="{FONT}" font-size="10.5" font-weight="700" '
                f'fill="{ink}">{_esc(label)}</text>')

    # ----------------------------------------------------------------- legend
    add(f'<line x1="{PAD}" y1="{legend_top - 12}" x2="{PAD + table_w}" '
        f'y2="{legend_top - 12}" stroke="{LINE}"/>')
    add(f'<text x="{PAD}" y="{legend_top + 12}" font-family="{FONT}" font-size="10" '
        f'font-weight="700" fill="{MUTED}" letter-spacing="2.2">店舖</text>')
    add(f'<text x="{PAD + 46}" y="{legend_top + 12}" font-family="{FONT}" font-size="10" '
        f'fill="{FAINT}">格內數字為店號，空白代表當日沒有排班</text>')

    col_w = (table_w - 60) / 6
    for index, store in enumerate(stores):
        row = index // 6
        column = index % 6
        x = PAD + column * col_w
        y = legend_top + 28 + row * 26
        palette = colors[store["code"]]
        add(f'<rect x="{x:.1f}" y="{y:.1f}" width="28" height="18" rx="5" '
            f'fill="{palette["bg"]}" stroke="{palette["ring"]}"/>')
        add(f'<text x="{x + 14:.1f}" y="{y + 12.6:.1f}" text-anchor="middle" '
            f'font-family="{FONT}" font-size="9.5" font-weight="700" '
            f'fill="{palette["ink"]}">{_esc(store["code"])}</text>')
        add(f'<text x="{x + 35:.1f}" y="{y + 13:.1f}" font-family="{FONT}" font-size="11" '
            f'fill="{INK_2}">{_esc(store["name"])}</text>')

    # ----------------------------------------------------------------- footer
    footer_y = height - 18
    add(f'<text x="{PAD}" y="{footer_y}" font-family="{FONT}" font-size="9.5" '
        f'fill="{FAINT}">生活更表 · 資料僅供分析</text>')
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    add(f'<text x="{width - PAD}" y="{footer_y}" text-anchor="end" font-family="{FONT}" '
        f'font-size="9.5" fill="{FAINT}">生成於 {stamp}</text>')

    add("</svg>")
    return "".join(out)


def build_person_svg(data: dict, person: dict, stats: dict, weeks: list[list[dict]]) -> str:
    """One person's month as a calendar poster. `stats` and `weeks` are the same
    helpers the web page uses, so the image and the page always agree."""
    stores = data["stores"]
    colors = store_colors(stores)
    name_of = {s["code"]: s["name"] for s in stores}
    conflict_dates = {c["date"] for c in data["conflicts"] if c["key"] == person["key"]}

    grid_w = 7 * PERSON_CELL_W + 6 * PERSON_CELL_GAP
    width = grid_w + PAD * 2
    busiest = max((len(cell["records"]) for week in weeks for cell in week), default=0)
    cell_h = max(PERSON_CELL_MIN_H, 30 + busiest * PERSON_CHIP_STEP + 4)
    grid_top = 180
    grid_h = len(weeks) * cell_h + (len(weeks) - 1) * PERSON_CELL_GAP
    dist_top = grid_top + grid_h + 44
    dist_rows = max(1, -(-len(stats["distribution"]) // 4))
    height = dist_top + 24 + dist_rows * 28 + 40

    out: list[str] = []
    add = out.append
    name = person["name"]

    add(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="{_esc(name)} {_esc(data["label"])} 班表">')
    add(f'<title>{_esc(name)} · {_esc(data["label"])} 班表</title>')
    add(f'<desc>{stats["days"]} 個上班日，放假 {stats["off"]} 天，去過 {stats["stores"]} 間店舖，'
        f'{len(conflict_dates)} 次同日跨店</desc>')
    add(f'<rect width="{width}" height="{height}" fill="{PAPER}"/>')

    # ---------------------------------------------------------------- header
    add(f'<text x="{PAD}" y="66" font-family="{FONT}" font-size="38" font-weight="700" '
        f'fill="{INK}" letter-spacing="-1.2">{_esc(name)}</text>')
    add(f'<text x="{PAD}" y="96" font-family="{FONT}" font-size="13" fill="{MUTED}" '
        f'letter-spacing="2.4">{_esc(data["label"])} · 生活更表 · 研究用途</text>')

    stat_text = (f'{stats["days"]} 個上班日　·　去過 {stats["stores"]} 間店舖　·　'
                 f'放假 {stats["off"]} 天')
    add(f'<text x="{width - PAD}" y="70" text-anchor="end" font-family="{FONT}" '
        f'font-size="14" fill="{INK_2}">{_esc(stat_text)}</text>')
    if conflict_dates:
        add(f'<text x="{width - PAD}" y="94" text-anchor="end" font-family="{FONT}" '
            f'font-size="11.5" fill="{CONFLICT_INK}">'
            f'{len(conflict_dates)} 次同日跨店，需覆核</text>')

    # ------------------------------------------------------------- calendar
    for index, label in enumerate(WEEKDAY):
        cx = PAD + index * (PERSON_CELL_W + PERSON_CELL_GAP) + PERSON_CELL_W / 2
        ink = ACCENT if index in (0, 6) else MUTED
        add(f'<text x="{cx:.1f}" y="166" text-anchor="middle" font-family="{FONT}" '
            f'font-size="10.5" font-weight="700" letter-spacing="2" fill="{ink}">{label}</text>')

    for row, week in enumerate(weeks):
        y = grid_top + row * (cell_h + PERSON_CELL_GAP)
        for column, cell in enumerate(week):
            x = PAD + column * (PERSON_CELL_W + PERSON_CELL_GAP)
            conflict = cell["iso"] in conflict_dates
            if conflict:
                fill, ring = CONFLICT_BG, CONFLICT_RING
            elif cell["weekend"]:
                fill, ring = WEEKEND, LINE_SOFT
            else:
                fill, ring = "#FFFFFF", LINE_SOFT
            add(f'<rect x="{x}" y="{y}" width="{PERSON_CELL_W}" height="{cell_h}" rx="11" '
                f'fill="{fill}" stroke="{ring}"/>')

            day_ink = CONFLICT_INK if conflict else (FAINT if cell["out"] else INK_2)
            add(f'<text x="{x + 11}" y="{y + 20}" font-family="{FONT}" font-size="11" '
                f'font-weight="700" fill="{day_ink}">{cell["day"]}</text>')
            if conflict:
                add(f'<text x="{x + PERSON_CELL_W - 10}" y="{y + 20}" text-anchor="end" '
                    f'font-family="{FONT}" font-size="9.5" font-weight="700" '
                    f'fill="{CONFLICT_INK}">跨店</text>')

            for index, record in enumerate(cell["records"]):
                palette = colors[record["store"]]
                chip_x = x + 8
                chip_y = y + 30 + index * PERSON_CHIP_STEP
                add(f'<rect x="{chip_x}" y="{chip_y}" width="{PERSON_CELL_W - 16}" '
                    f'height="{PERSON_CHIP_H}" rx="6" fill="{palette["bg"]}" '
                    f'stroke="{palette["ring"]}"/>')
                add(f'<text x="{chip_x + 7}" y="{chip_y + 15}" font-family="{FONT}" '
                    f'font-size="10" font-weight="700" fill="{palette["ink"]}">'
                    f'{_esc(record["store"])}</text>')
                add(f'<text x="{chip_x + 26}" y="{chip_y + 15}" font-family="{FONT}" '
                    f'font-size="10.5" fill="{palette["ink"]}">'
                    f'{_esc(_clip(name_of.get(record["store"], ""), 7.2))}</text>')

    # ---------------------------------------------------------- distribution
    add(f'<line x1="{PAD}" y1="{dist_top - 14}" x2="{PAD + grid_w}" y2="{dist_top - 14}" '
        f'stroke="{LINE}"/>')
    add(f'<text x="{PAD}" y="{dist_top + 6}" font-family="{FONT}" font-size="10" '
        f'font-weight="700" fill="{MUTED}" letter-spacing="2.2">店舖分佈</text>')
    add(f'<text x="{PAD + 92}" y="{dist_top + 6}" font-family="{FONT}" font-size="10" '
        f'fill="{FAINT}">格內色塊為當日所在店舖，空白代表沒有排班</text>')
    if not stats["distribution"]:
        add(f'<text x="{PAD}" y="{dist_top + 40}" font-family="{FONT}" font-size="12" '
            f'fill="{MUTED}">本月沒有班次</text>')

    col_w = grid_w / 4
    for index, item in enumerate(stats["distribution"]):
        store = item["store"]
        palette = colors[store["code"]]
        x = PAD + (index % 4) * col_w
        y = dist_top + 24 + (index // 4) * 28
        add(f'<rect x="{x:.1f}" y="{y:.1f}" width="30" height="18" rx="5" '
            f'fill="{palette["bg"]}" stroke="{palette["ring"]}"/>')
        add(f'<text x="{x + 15:.1f}" y="{y + 12.6:.1f}" text-anchor="middle" '
            f'font-family="{FONT}" font-size="9.5" font-weight="700" '
            f'fill="{palette["ink"]}">{_esc(store["code"])}</text>')
        store_name = _clip(store["name"], 8)
        add(f'<text x="{x + 38:.1f}" y="{y + 13:.1f}" font-family="{FONT}" font-size="11" '
            f'fill="{INK_2}">{_esc(store_name)}</text>')
        add(f'<text x="{x + 38 + _em(store_name) * 11 + 10:.1f}" y="{y + 13:.1f}" '
            f'font-family="{FONT}" font-size="11" font-weight="700" fill="{INK}">'
            f'{item["count"]}</text>')

    # ----------------------------------------------------------------- footer
    footer_y = height - 18
    add(f'<text x="{PAD}" y="{footer_y}" font-family="{FONT}" font-size="9.5" '
        f'fill="{FAINT}">生活更表 · 資料僅供分析</text>')
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    add(f'<text x="{width - PAD}" y="{footer_y}" text-anchor="end" font-family="{FONT}" '
        f'font-size="9.5" fill="{FAINT}">生成於 {stamp}</text>')

    add("</svg>")
    return "".join(out)
