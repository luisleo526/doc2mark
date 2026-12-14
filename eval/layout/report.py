"""Make a portable offline results report for the fixed synthetic corpus."""

import json
from html import escape
from pathlib import Path

ROOT = Path(__file__).parent
LABELS = {
    "fixed_4096_512": "固定 4096，重疊 512",
    "fixed_4096_512_ids": "固定 4096 ＋ 編號",
    "fixed_512_64": "固定 512，重疊 64",
    "fixed_128_16": "固定 128，重疊 16",
    "layout_single_512": "版面 512，逐列",
    "layout_512": "版面 512",
    "layout_128": "版面 128",
    "layout_256": "版面 256",
    "layout_256_ids": "版面 256 ＋ 編號",
    "layout_256_ids_context": "版面 256 ＋ 編號 ＋ 相鄰內容",
}


def render():
    html = """<!doctype html><html lang="zh-Hant"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>North Pier • 文件檢索實驗</title>
<style>
body{margin:0;background:#f6f6f1;color:#14344a;font:16px/1.65 system-ui,sans-serif}
main,header div{max-width:1080px;margin:auto;padding:26px 5vw}header{background:#123448;color:white}
header small{color:#91ddcb;letter-spacing:.18em}h1{font-size:clamp(28px,5vw,48px);margin:.25em 0}
h2{margin:1.5em 0 .5em}p{max-width:78ch}a{color:#006658;margin-right:1em}
table{width:100%;font-size:14px;border-collapse:collapse;background:white;font-variant-numeric:tabular-nums}
th,td{padding:10px;border-bottom:1px solid #d9e1df;text-align:right;white-space:nowrap}
th{background:#e3ebe9}td:first-child,th:first-child{text-align:left}
.scroll{overflow:auto}tr:last-child{background:#dcf3e9}summary{cursor:pointer;padding:13px 0;font-weight:600}
details{border-bottom:1px solid #c6d5ce}em{color:#9b3a1b;font-style:normal}strong{color:#006658}
ol{padding-left:24px}li{margin:.7em 0}
</style><header><div><small>NORTH PIER　 /　 DOC2MARK　 •　 2026 Q2</small>
<h1>文件檢索實驗</h1>4 份合成文件　 ·　 45 題　 ·　 10 組切塊與檢索設定</div></header><main>
<p>先看第一筆有沒有正確答案，再看它是否混入其他據點的相似數字。結果以同一個 BM25 檢索器測量，沒有使用生成模型。可展開每種設定，查看落空的問題。</p>
<nav>"""
    for p in sorted((ROOT / "files").iterdir()):
        if p.suffix in {".xlsx", ".docx", ".pdf", ".pptx"}:
            html += f'<a href="files/{p.name}">{p.name}</a>'
    html += "</nav>"
    for title, result, questions in [
        ("跨檔搜尋", "cross_results", "cross_file"),
        ("指定文件", "results", "questions"),
    ]:
        data = json.loads((ROOT / f"{result}.json").read_text())
        q = json.loads((ROOT / f"{questions}.json").read_text())
        html += f'<h2>{title}　{len(q)} 題</h2><div class="scroll"><table><tr>'
        html += (
            "".join(
                f"<th>{x}</th>"
                for x in [
                    "設定",
                    "片段數",
                    "索引 tokens",
                    "首筆命中",
                    "前三筆命中",
                    "首筆無干擾命中",
                    "首筆平均 tokens",
                ]
            )
            + "</tr>"
        )
        extra = ""
        for key, label in LABELS.items():
            d = data["methods"][key]
            html += (
                "<tr>"
                + "".join(
                    f"<td>{v}</td>"
                    for v in [
                        label,
                        d["chunks"],
                        d["indexed_tokens"],
                        d["hit1"],
                        d["hit3"],
                        d["unambiguous1"],
                        d["mean_top_tokens"],
                    ]
                )
                + "</tr>"
            )
            extra += f"<details><summary>{label}　{d['hit1']}/{len(q)}</summary><ol>"
            for (_, query, answer, _), r in zip(q, d["results"]):
                status = "<strong>命中</strong>" if r["hit"] else "<em>未命中</em>"
                conflicts = "　其他候選值 " + escape("、".join(r["conflicts"])) if r["conflicts"] else ""
                extra += f"<li>{status}　{escape(query)}<br>正解 {escape(answer)}　來源 {r['file']}　首筆 {r['top_file'] or '無'}{conflicts}</li>"
            extra += "</ol></details>"
        html += "</table></div>" + extra
    return (
        html
        + """<h2>怎麼讀這些數字</h2><p>命中表示找對檔案，片段也包含標註的答案文字。「無干擾」另外要求沒有標註的混淆值。大段落常有多個合理數值，出現混淆值不代表模型答錯。沒有結果時，長度計為零。</p>
<p>編號搜尋優先保留確實出現指定單號的片段。相鄰內容限同一區域、能補足查詢詞的鄰近片段，合計上限 512 tokens。中文地名對應英文文件仍需要跨語言檢索。</p>
<p>這是開發用合成資料。未測試正式站向量庫、重排、OCR 準確度或最終回答。</p></main></html>"""
    )


if __name__ == "__main__":
    (ROOT / "report.html").write_text(render(), encoding="utf-8")
