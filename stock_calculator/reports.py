"""Offline result table rendering."""
from __future__ import annotations

import html
from datetime import date, datetime
from pathlib import Path

import polars as pl

from stock_scanner.refresh_state import SHANGHAI
from stock_scanner.cross_conditions import CycleCondition


def filter_filename(conditions: tuple[CycleCondition, ...]) -> str:
    """Encode selected cycles, including display-only cycles, in D/W/M order."""
    parts = []
    for condition in sorted(conditions, key=lambda item: ("daily", "weekly", "monthly").index(item.cycle)):
        part = {"daily": "D", "weekly": "W", "monthly": "M"}[condition.cycle]
        if condition.bars is not None:
            part += f"_{condition.bars[0]}_{condition.bars[1]}"
        if condition.dates is not None:
            part += f"_dates_{condition.dates[0]:%Y%m%d}_{condition.dates[1]:%Y%m%d}"
        if condition.upcoming:
            part += "_t"
        if condition.bullish:
            part += "_bull"
        parts.append(part)
    return "-".join(parts)


def describe_conditions(conditions: tuple[CycleCondition, ...], steps: int, horizon: float) -> str:
    names = {"daily": "日线", "weekly": "周线", "monthly": "月线"}
    descriptions = []
    for condition in conditions:
        events = []
        if condition.bars is not None:
            events.append(f"距今 {condition.bars[0]}～{condition.bars[1]} 根柱内金叉")
        if condition.dates is not None:
            events.append(f"{condition.dates[0]} 至 {condition.dates[1]} 内金叉")
        text = "且".join(events)
        if condition.upcoming:
            trend = f"即将金叉（连续收敛 {steps} 次，预计 {horizon:g} 柱内交叉）"
            text = f"（{text}）或{trend}" if text else trend
        if condition.bullish:
            text = f"（{text}），且当前 DIF ≥ DEA" if text else "当前 DIF ≥ DEA"
        descriptions.append(f"{names[condition.cycle]}：{text or '仅展示'}")
    return "；".join(descriptions)


def export_reports(all_results: pl.DataFrame, matched: pl.DataFrame, failures: pl.DataFrame,
                   directory: Path, description: str,
                   conditions: tuple[CycleCondition, ...], *, data_end: date | None = None,
                   adjust: str = "qfq") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    html_directory = directory / "html"
    html_directory.mkdir(parents=True, exist_ok=True)
    generated = datetime.now(SHANGHAI)
    sort_columns = [column for column in ("three_month_low_distance_pct", "weekly_golden_cross_bars_ago", "symbol") if column in matched.columns]
    if sort_columns:
        matched = matched.sort(sort_columns, nulls_last=True)
    stem = f"{generated:%Y%m%d-%H%M%S}_{filter_filename(conditions)}"
    archive = directory / stem
    sequence = 2
    # Only HTML is exported; preserve existing reports with the same timestamp.
    while (html_directory / f"{archive.name}.html").exists():
        archive = directory / f"{stem}-{sequence:02d}"
        sequence += 1
    # 辅助导出默认停用；需要时取消下面三行的注释。
    # for suffix, frame in (("", matched), ("_all", all_results), ("_failures", failures)):
    #     frame.write_csv(directory / f"{archive.name}{suffix}.csv")
    #     frame.write_parquet(directory / f"{archive.name}{suffix}.parquet")
    labels = {
        "symbol": "股票代码", "name": "股票名称",
        "three_month_low_distance_pct": "现价较近三月最低价涨幅（%）",
        "latest_close": "最新收盘价",
        "three_month_low": "近三月最低价",
        "three_month_low_date": "近三月最低价日期",
    }
    for cycle, name in (("daily", "日线"), ("weekly", "周线"), ("monthly", "月线")):
        labels.update({f"{cycle}_golden_cross_date": f"{name}上次金叉时间",
                       f"{cycle}_golden_cross_bars_ago": f"{name}金叉距今柱数",
                       f"{cycle}_status": f"{name}状态"})
    headers = ''.join(
        f'<th scope="col" data-column="{index}"' + (' data-direction="asc"' if sort_columns and column == sort_columns[0] else '') +
        f'>{html.escape(labels.get(column, column))}</th>'
        for index, column in enumerate(matched.columns)
    )
    rows = []
    for row in matched.to_dicts():
        cells = []
        for column in matched.columns:
            value = '' if row[column] is None else str(row[column])
            display = (f"{row[column]:.2f}" if row[column] is not None and column in
                       ("three_month_low_distance_pct", "latest_close", "three_month_low") else value)
            content = html.escape(display)
            if column == 'name':
                symbol = str(row['symbol'])
                market = '1' if symbol.startswith('6') else '0'
                url = html.escape(f'https://quote.eastmoney.com/unify/r/{market}.{symbol}#fullScreenChart', quote=True)
                content = f'<a href="{url}" target="_blank" rel="noopener noreferrer">{content}</a>'
            cells.append(f'<td data-sort-value="{html.escape(value, quote=True)}">{content}</td>')
        rows.append('<tr>'+''.join(cells)+'</tr>')
    basis = "前复权" if adjust == "qfq" else "未复权"
    title = f"MACD 周期筛选结果（{generated:%Y-%m-%d}）"
    cutoff = data_end.isoformat() if data_end is not None else "未指定"
    document = f'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
body{{font-family:system-ui,sans-serif;margin:24px;color:#1f2937}}
h1{{font-size:1.35rem}}
/* Keep the viewport as the sticky scroll container; wide tables scroll with the page. */
.table-wrap{{overflow:visible}}
table{{border-collapse:collapse;width:100%;white-space:nowrap}}
th,td{{border:1px solid #d1d5db;padding:8px 10px;text-align:right}}
th{{background:#f3f4f6;cursor:pointer;user-select:none;position:sticky;top:0;z-index:2;box-shadow:inset 0 -1px 0 #d1d5db}}
th::after{{content:" ↕";color:#9ca3af}}
th[data-direction="asc"]::after{{content:" ↑";color:#111827}}
th[data-direction="desc"]::after{{content:" ↓";color:#111827}}
tr:nth-child(even){{background:#f9fafb}}
a{{color:#0369a1}}
</style>
</head>
<body>
<h1>{title}</h1>
<p>报告生成时间：{generated:%Y-%m-%d %H:%M:%S}；数据截止日期：{cutoff}</p>
<p>计算口径：{basis}；MACD(10,20,8)</p>
<p>共 {matched.height} 只股票；点击任意列名排序。</p>
<p>{html.escape(description)}</p>
<p>-1 表示即将金叉；空值表示缓存历史内无金叉。</p>
<div class="table-wrap"><table id="report"><thead><tr>{headers}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<script>
const table=document.querySelector('#report');
const headers=[...table.querySelectorAll('th')];
headers.forEach((header)=>header.addEventListener('click',()=>{{
const index=Number(header.dataset.column);
const direction=header.dataset.direction==='asc'?'desc':'asc';
headers.forEach(item=>delete item.dataset.direction);
header.dataset.direction=direction;
const rows=[...table.tBodies[0].rows];
rows.sort((left,right)=>{{
const a=left.cells[index].dataset.sortValue,b=right.cells[index].dataset.sortValue;
if(a===''||b==='')return a===b?0:a===''?1:-1;
const aNumber=Number(a),bNumber=Number(b);
const comparison=Number.isNaN(aNumber)||Number.isNaN(bNumber)
?a.localeCompare(b,'zh-CN',{{numeric:true}}):aNumber-bNumber;
return direction==='asc'?comparison:-comparison;
}});
rows.forEach(row=>table.tBodies[0].appendChild(row));
}}));
</script>
</body></html>'''
    html_path = html_directory / f"{archive.name}.html"
    html_path.write_text(document, encoding="utf-8")
    return html_path
