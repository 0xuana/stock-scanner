"""Offline result table rendering."""
from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path

import polars as pl

from stock_scanner.refresh_state import SHANGHAI


def export_reports(all_results: pl.DataFrame, matched: pl.DataFrame, failures: pl.DataFrame,
                   directory: Path, description: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    for stem, frame in (("latest", all_results), ("matched", matched), ("calculation_failures", failures)):
        frame.write_csv(directory / f"{stem}.csv")
        frame.write_parquet(directory / f"{stem}.parquet")
    generated = datetime.now(SHANGHAI)
    stem = f"matched_{generated:%Y%m%d-%H%M%S}"
    archive = directory / stem
    sequence = 2
    while archive.with_suffix(".html").exists() or archive.with_suffix(".csv").exists():
        archive = directory / f"{stem}-{sequence:02d}"
        sequence += 1
    matched.write_csv(archive.with_suffix(".csv"))
    labels = {"symbol": "股票代码", "name": "股票名称"}
    for cycle, name in (("daily", "日线"), ("weekly", "周线"), ("monthly", "月线")):
        labels.update({f"{cycle}_golden_cross_date": f"{name}上次金叉时间",
                       f"{cycle}_golden_cross_bars_ago": f"{name}金叉距今柱数",
                       f"{cycle}_status": f"{name}状态"})
    headers = ''.join(f'<th>{html.escape(labels.get(column, column))}</th>' for column in matched.columns)
    rows = []
    for row in matched.to_dicts():
        cells = []
        for column in matched.columns:
            value = '' if row[column] is None else str(row[column])
            content = html.escape(value)
            if column == 'name':
                symbol = str(row['symbol'])
                market = '1' if symbol.startswith('6') else '0'
                url = html.escape(f'https://quote.eastmoney.com/unify/r/{market}.{symbol}#fullScreenChart', quote=True)
                content = f'<a href="{url}" target="_blank" rel="noopener noreferrer">{content}</a>'
            cells.append(f'<td>{content}</td>')
        rows.append('<tr>'+''.join(cells)+'</tr>')
    document = f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>MACD 周期筛选结果</title>
<style>body{{font-family:system-ui;margin:24px}}table{{border-collapse:collapse;white-space:nowrap}}
th,td{{border:1px solid #ccc;padding:8px}}th{{cursor:pointer;background:#eee}}</style>
<h1>MACD 周期筛选结果</h1><p>{generated:%Y-%m-%d %H:%M:%S} · {matched.height} 只股票</p>
<p>{html.escape(description)}</p><p>-1 表示即将金叉；空值表示缓存历史内无金叉。点击列名排序。</p>
<div style="overflow:auto"><table><thead><tr>{headers}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<script>document.querySelectorAll('th').forEach((th,index)=>{{th.onclick=()=>{{
const body=document.querySelector('tbody');const direction=th.dataset.direction==='asc'?-1:1;
th.dataset.direction=direction===1?'asc':'desc';
[...body.rows].sort((a,b)=>{{const x=a.cells[index].textContent,y=b.cells[index].textContent;
if(x===''||y==='')return x===y?0:x===''?1:-1;
return direction*x.localeCompare(y,'zh-CN',{{numeric:true}});}}).forEach(row=>body.appendChild(row));
}};}});</script></html>'''
    archive.with_suffix('.html').write_text(document, encoding='utf-8')
    (directory / 'matched.html').write_text(document, encoding='utf-8')
