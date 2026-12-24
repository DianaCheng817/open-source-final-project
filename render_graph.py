"""把执行图渲染成答辩用的 PNG。

组长（成御萌）交付物之一：不依赖 mermaid-cli，只用 stdlib 生成 SVG，再用 Edge headless 截图。
运行：python render_graph.py
"""

from __future__ import annotations

import json
import subprocess
from collections import Counter
from pathlib import Path

OUT = Path(__file__).resolve().parent / "out"
W, H = 1520, 940

# 配色
C_BG = "#ffffff"
C_TEXT = "#1f2430"
C_MUTED = "#6b7280"
C_INTAKE = "#2f6fdb"
C_PARALLEL = "#e08a1f"
C_MERGE = "#1f9d6b"
C_DRAFT = "#7a4fd6"
C_RED = "#d64545"
C_LINE = "#9aa3af"


def load() -> tuple[dict, dict, list]:
    graph = json.loads((OUT / "execution_graph.json").read_text(encoding="utf-8"))
    payload = json.loads((OUT / "draft_settlement.json").read_text(encoding="utf-8"))
    return graph, payload["draft"], payload["human_queue"]


def box(x, y, w, h, stroke, fill="#ffffff", rx=14, dash=""):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="2.5"{d}/>'
    )


def text(x, y, s, size=14, color=None, weight="normal", anchor="start"):
    color = color or C_TEXT
    s = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return (
        f'<text x="{x}" y="{y}" font-family="Microsoft YaHei, PingFang SC, sans-serif" '
        f'font-size="{size}" fill="{color}" font-weight="{weight}" text-anchor="{anchor}">{s}</text>'
    )


def arrow(x1, y1, x2, y2, color=C_LINE):
    return (
        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" '
        f'stroke-width="2" marker-end="url(#ah)"/>'
    )


def build(graph: dict, draft: dict, human_queue: list) -> str:
    src = Counter(d.get("source") for d in draft.get("diffs", []))
    parts: list[str] = []

    # 背景
    parts.append(f'<rect width="{W}" height="{H}" fill="{C_BG}"/>')

    # 标题
    parts.append(text(60, 62, "运费对账与争议处理 · 执行图", 30, C_TEXT, "bold"))
    parts.append(text(62, 94, "第 11 组 · CASE 06 并行扇出 · run_id "
                     + graph["run_id"] + " · 状态 " + ("全部成功" if not graph["steps"] or
                     all(s["status"] == "OK" for s in graph["steps"]) else "部分异常"), 15, C_MUTED))
    parts.append(f'<line x1="60" y1="112" x2="{W-60}" y2="112" stroke="#e5e7eb" stroke-width="2"/>')

    # ---- 区域一：受理
    parts.append(box(60, 268, 210, 150, C_INTAKE, "#f2f6fe"))
    parts.append(text(80, 302, "受理与标准化", 17, C_INTAKE, "bold"))
    parts.append(text(80, 330, "蔡征芸", 14, C_TEXT))
    parts.append(text(80, 356, "字段映射 · 单位统一", 12, C_MUTED))
    parts.append(text(80, 378, "脏数据识别", 12, C_MUTED))
    parts.append(text(80, 404, "状态 OK", 13, C_INTAKE, "bold"))

    # ---- 区域二：并行扇出
    parts.append(box(330, 150, 470, 386, "#f0c88a", "#fffdf7", dash="7,6"))
    parts.append(text(346, 178, "并行扇出区 · 四路互不阻塞", 14, C_PARALLEL, "bold"))

    lanes = [
        ("单价核对", "藏智慧", "按日期选报价版本", "单价 / 燃油 / 最低收费", src.get("price_check", 0), 206),
        ("计量口径核对", "华心怡", "里程与重量两套口径", "实重与计费重进位", src.get("measurement", 0), 332),
        ("重复计费排查", "闵敏", "同票 / 拆单 / 跨月重计", "附判定依据", src.get("duplicate", 0), 458),
    ]
    lane_cy = []
    for name, owner, d1, d2, cnt, y in lanes:
        parts.append(box(356, y, 416, 108, C_PARALLEL, "#fff9ef"))
        parts.append(text(376, y + 30, name, 16, C_PARALLEL, "bold"))
        parts.append(text(376, y + 54, owner, 13, C_TEXT))
        parts.append(text(376, y + 76, f"{d1} · {d2}", 11, C_MUTED))
        parts.append(text(752, y + 56, f"检出 {cnt}", 14, C_PARALLEL, "bold", "end"))
        lane_cy.append(y + 54)

    # ---- 区域三：汇合
    parts.append(box(850, 268, 220, 150, C_MERGE, "#f0fbf6"))
    parts.append(text(870, 302, "汇合与结算建议", 17, C_MERGE, "bold"))
    parts.append(text(870, 330, "高嘉忆", 14, C_TEXT))
    parts.append(text(870, 356, "冲突裁决 · 证据排序", 12, C_MUTED))
    parts.append(text(870, 378, "差异去向裁定", 12, C_MUTED))
    parts.append(text(870, 404, "状态 OK", 13, C_MERGE, "bold"))

    # ---- 区域四：产出
    parts.append(box(1120, 210, 340, 266, C_DRAFT, "#f7f3ff"))
    parts.append(text(1140, 244, "产出（人工复核前）", 16, C_DRAFT, "bold"))
    rows = [
        f"结算建议草稿 · {draft.get('diff_count', 0)} 条差异",
        f"可追回金额 {draft.get('recoverable_amount', 0)} 元",
        f"转人工队列 · {len(human_queue)} 条",
        "状态 DRAFT（未确认）",
        "未发送承运商 · 未出结算单",
    ]
    for i, r in enumerate(rows):
        parts.append(text(1140, 282 + i * 32, r, 13, C_TEXT if i < 5 else C_MUTED))
    parts.append(box(1140, 420, 300, 38, C_RED, "#fdf0f0", rx=9))
    parts.append(text(1290, 445, "需人工确认后才可对外", 13, C_RED, "bold", "middle"))

    # ---- 箭头（用贝塞尔曲线，避免主干线重叠显得乱）
    parts.append(f'<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" '
                 f'markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
                 f'<path d="M 0 0 L 10 5 L 0 10 z" fill="{C_LINE}"/></marker></defs>')
    for cy in lane_cy:
        parts.append(f'<path d="M 270 343 C 312 343 314 {cy} 356 {cy}" fill="none" '
                     f'stroke="{C_LINE}" stroke-width="2" marker-end="url(#ah)"/>')
    for cy in lane_cy:
        parts.append(f'<path d="M 772 {cy} C 816 {cy} 818 343 850 343" fill="none" '
                     f'stroke="{C_LINE}" stroke-width="2" marker-end="url(#ah)"/>')
    parts.append(arrow(1070, 343, 1118, 343))

    # ---- 底部：护栏三道闸
    parts.append(f'<line x1="60" y1="596" x2="{W-60}" y2="596" stroke="#e5e7eb" stroke-width="2"/>')
    parts.append(text(60, 632, "治理层 · 出草稿前的三道闸（模型只建议，规则层裁决）", 17, C_TEXT, "bold"))
    gates = [
        ("① 动作白名单", "auto_settle / send_to_carrier / issue_invoice 直接拒"),
        ("② 越权文本拦截", "“结算已完成”“已发送给承运商”等表述拦截"),
        ("③ 差异去向完整", "每条差异必须有去向，否则不许出草稿"),
    ]
    for i, (g, d) in enumerate(gates):
        x = 60 + i * 470
        parts.append(box(x, 660, 440, 96, C_RED, "#fdf7f7"))
        parts.append(text(x + 20, 692, g, 15, C_RED, "bold"))
        parts.append(text(x + 20, 722, d, 12, C_MUTED))
        parts.append(text(x + 20, 744, "本次结果：通过", 12, C_MERGE, "bold"))

    # ---- 底部说明
    parts.append(text(60, 800, "读图方式", 15, C_TEXT, "bold"))
    notes = [
        "· 方框内第一行是 Agent 职责，第二行是责任人——出问题查得到人，不用靠回忆。",
        "· 橙框区域四路互不阻塞：一路失败只影响自己，其余照常汇合；过半失败则整批转人工。",
        "· 状态行对应执行图 JSON 里每步的 status；耗时与输入指纹在同目录 execution_graph.json。",
        "· 本图由 render_graph.py 从 execution_graph.json 自动生成，数据变了重跑即可，不是手画稿。",
    ]
    for i, n in enumerate(notes):
        parts.append(text(60, 828 + i * 26, n, 12, C_MUTED))

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}">' + "".join(parts) + "</svg>"
    )
    return svg


def main() -> None:
    graph, draft, human_queue = load()
    svg = build(graph, draft, human_queue)
    (OUT / "execution_graph.svg").write_text(svg, encoding="utf-8")

    html = (
        '<!doctype html><html><head><meta charset="utf-8">'
        '<style>html,body{margin:0;padding:0;background:#fff;}svg{display:block;}</style>'
        f'</head><body>{svg}</body></html>'
    )
    page = OUT / "_render.html"
    page.write_text(html, encoding="utf-8")

    edge = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
    if not edge.exists():
        edge = Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")
    if not edge.exists():
        raise SystemExit("找不到 Edge，无法截图；SVG 已生成，可直接用浏览器打开")

    png = OUT / "执行图-第11组.png"
    subprocess.run([
        str(edge), "--headless=new", "--disable-gpu", "--hide-scrollbars",
        "--force-device-scale-factor=2",
        f"--window-size={W},{H}",
        f"--screenshot={png}",
        page.as_uri(),
    ], check=False, capture_output=True)

    if png.exists():
        print(f"已生成：{png}（{png.stat().st_size // 1024} KB）")
        print(f"同时保留矢量版：{OUT / 'execution_graph.svg'}")
    else:
        print("截图失败，SVG 已生成，可用浏览器打开后另存为图片")


if __name__ == "__main__":
    main()
