#!/usr/bin/env python3
"""U05 候选页面状态截图生成器：用合成样本绘制三视口列表与详情状态（非正式视觉基准）。"""
from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parent
VIEWPORTS = [
    (1440, 900, "wide"),
    (1280, 720, "medium"),
    (390, 844, "narrow"),
]


def render(width: int, height: int, kind: str) -> str:
    narrow = kind == "narrow"
    header = 50
    sider = 0 if narrow else 218
    content_x = sider + 16
    content_w = width - sider - 32
    toolbar_y = header + 16
    card_y = toolbar_y + 64
    card_h = max(220, height - card_y - 64)
    list_w = content_w if narrow else int(content_w * 0.56)
    detail_w = 0 if narrow else content_w - list_w - 16
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        f'<rect width="{width}" height="{height}" fill="#F5F7FB"/>',
        f'<rect x="0" y="0" width="{width}" height="{header}" fill="#FFFFFF" stroke="#E9EBF0"/>',
        '<rect x="16" y="11" width="28" height="28" rx="8" fill="#245BE7"/>',
        '<text x="30" y="30" text-anchor="middle" font-size="11" font-weight="700" fill="#FFFFFF" font-family="Microsoft YaHei, sans-serif">HH</text>',
        f'<text x="54" y="30" font-size="14" font-weight="600" fill="#141C30" font-family="Microsoft YaHei, sans-serif">HH Framework · 组织与成员</text>',
    ]
    if not narrow:
        parts += [
            f'<rect x="0" y="{header}" width="{sider}" height="{height - header}" fill="#FFFFFF" stroke="#E9EBF0"/>',
            '<text x="16" y="82" font-size="12" fill="#596277" font-family="Microsoft YaHei, sans-serif">应用</text>',
            '<rect x="12" y="92" width="194" height="40" rx="8" fill="#EAF0FF"/>',
            '<text x="24" y="117" font-size="13" font-weight="600" fill="#245BE7" font-family="Microsoft YaHei, sans-serif">身份管理</text>',
            '<text x="24" y="157" font-size="13" fill="#475168" font-family="Microsoft YaHei, sans-serif">组织与成员</text>',
        ]
    # 查询工具栏（高 48）与列表卡片
    parts += [
        f'<rect x="{content_x}" y="{toolbar_y}" width="{list_w}" height="48" rx="8" fill="#FFFFFF" stroke="#E9EBF0"/>',
        f'<text x="{content_x + 12}" y="{toolbar_y + 29}" font-size="12" fill="#596277" font-family="Microsoft YaHei, sans-serif">查询工具栏 48 · 长部门名筛选</text>',
        f'<rect x="{content_x}" y="{card_y}" width="{list_w}" height="{card_h}" rx="12" fill="#FFFFFF" stroke="#E9EBF0"/>',
        f'<text x="{content_x + 16}" y="{card_y + 28}" font-size="14" font-weight="600" fill="#141C30" font-family="Microsoft YaHei, sans-serif">列表 · 表行 45</text>',
    ]
    row_y = card_y + 46
    for index in range(4):
        y = row_y + index * 45
        if y + 45 > card_y + card_h:
            break
        parts += [
            f'<line x1="{content_x + 12}" y1="{y}" x2="{content_x + list_w - 12}" y2="{y}" stroke="#E9EBF0"/>',
            f'<text x="{content_x + 16}" y="{y + 28}" font-size="12" fill="#141C30" font-family="Microsoft YaHei, sans-serif">{escape("成员 " + str(index + 1) + " · 平台研发中心超长部门名称示例")}</text>',
            f'<text x="{content_x + list_w - 16}" y="{y + 28}" text-anchor="end" font-size="11" fill="#245BE7" font-family="Microsoft YaHei, sans-serif">查看 / 编辑</text>',
        ]
    if not narrow and detail_w > 0:
        drawer_x = content_x + list_w + 16
        parts += [
            f'<rect x="{drawer_x}" y="{toolbar_y}" width="{min(detail_w, 360)}" height="{height - toolbar_y - 56}" rx="12" fill="#FFFFFF" stroke="#E9EBF0"/>',
            f'<text x="{drawer_x + 20}" y="{toolbar_y + 32}" font-size="14" font-weight="600" fill="#141C30" font-family="Microsoft YaHei, sans-serif">详情抽屉 · 宽 560 / 内边距 20</text>',
            f'<text x="{drawer_x + 20}" y="{toolbar_y + 64}" font-size="12" fill="#596277" font-family="Microsoft YaHei, sans-serif">状态：空态 / 无权 / 失败分开</text>',
            f'<text x="{drawer_x + 20}" y="{toolbar_y + 94}" font-size="12" fill="#596277" font-family="Microsoft YaHei, sans-serif">未授权字段不进入 DOM</text>',
        ]
    else:
        # 窄屏：下方展示三类状态提示
        y = card_y + card_h - 96
        parts += [
            f'<rect x="{content_x}" y="{y}" width="{content_w}" height="84" rx="8" fill="#FFF7E6"/>',
            f'<text x="{content_x + 10}" y="{y + 24}" font-size="11" fill="#B45309" font-family="Microsoft YaHei, sans-serif">空集合：暂无数据</text>',
            f'<text x="{content_x + 10}" y="{y + 48}" font-size="11" fill="#B45309" font-family="Microsoft YaHei, sans-serif">无权：已隐藏正文内容</text>',
            f'<text x="{content_x + 10}" y="{y + 72}" font-size="11" fill="#B45309" font-family="Microsoft YaHei, sans-serif">失败：请求编号 + 重试</text>',
        ]
    parts += [
        f'<rect x="16" y="{height - 34}" width="{width - 32}" height="24" rx="6" fill="#FFF7E6"/>',
        f'<text x="24" y="{height - 18}" font-size="11" fill="#B45309" font-family="Microsoft YaHei, sans-serif">候选页面状态截图（合成样本，非视觉基准，待独立评审） · {width}×{height} · 空集合/无权/失败</text>',
        '</svg>',
    ]
    return "\n".join(parts)


def main() -> int:
    for width, height, kind in VIEWPORTS:
        path = OUT / f"templates-{width}x{height}.svg"
        path.write_text(render(width, height, kind), encoding="utf-8")
        print(path.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
