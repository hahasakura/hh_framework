#!/usr/bin/env python3
"""U03 候选弹层截图生成器：用合成样本绘制三视口应用九宫格弹层（非正式视觉基准）。"""
from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parent
ITEMS = [
    ("IAM 身份管理", "iam", True),
    ("基础配置", "basic", False),
    ("公共能力", "common", False),
    ("流程中心", "workflow", False),
    ("开放平台", "open", False),
    ("运维治理", "ops", False),
    ("发布治理", "release", False),
    ("个人安全", "account", False),
]
VIEWPORTS = [
    (1440, 900, "wide"),
    (1280, 720, "medium"),
    (390, 844, "narrow"),
]


def render(width: int, height: int, kind: str) -> str:
    narrow = kind == "narrow"
    header = 50
    sider = 0 if narrow else 218
    panel_w = width - 24 if narrow else 360
    panel_x = 12 if narrow else width - panel_w - 24
    panel_y = 56 if narrow else header + 8
    pad = 16
    gap = 12
    cell_w = (panel_w - pad * 2 - gap * 2) / 3
    cell_h = 72
    header_inner = panel_w - pad * 2
    rows = (len(ITEMS) + 2) // 3
    panel_h = pad + 28 + 12 + rows * cell_h + (rows - 1) * gap + pad

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        f'<rect width="{width}" height="{height}" fill="#F5F7FB"/>',
        f'<rect x="0" y="0" width="{width}" height="{header}" fill="#FFFFFF" stroke="#E9EBF0"/>',
        '<rect x="16" y="11" width="28" height="28" rx="8" fill="#245BE7"/>',
        '<text x="30" y="30" text-anchor="middle" font-size="11" font-weight="700" fill="#FFFFFF" font-family="Microsoft YaHei, sans-serif">HH</text>',
        f'<text x="54" y="30" font-size="14" font-weight="600" fill="#141C30" font-family="Microsoft YaHei, sans-serif">HH Framework</text>',
    ]
    if not narrow:
        parts += [
            f'<rect x="0" y="{header}" width="{sider}" height="{height - header}" fill="#FFFFFF" stroke="#E9EBF0"/>',
            '<text x="16" y="82" font-size="12" fill="#596277" font-family="Microsoft YaHei, sans-serif">应用</text>',
            '<rect x="12" y="92" width="194" height="40" rx="8" fill="#EAF0FF"/>',
            '<text x="24" y="117" font-size="13" font-weight="600" fill="#245BE7" font-family="Microsoft YaHei, sans-serif">应用</text>',
            '<text x="24" y="157" font-size="13" fill="#475168" font-family="Microsoft YaHei, sans-serif">身份</text>',
            '<text x="24" y="197" font-size="13" fill="#475168" font-family="Microsoft YaHei, sans-serif">组织授权</text>',
        ]
    # 头部右侧：当前入口标识、应用九宫格触发按钮、账号区域
    badge_x = width - 470 if not narrow else width - 150
    parts += [
        f'<rect x="{badge_x}" y="11" width="138" height="28" rx="14" fill="#EAF0FF"/>',
        f'<text x="{badge_x + 69}" y="29" text-anchor="middle" font-size="11" font-weight="600" fill="#245BE7" font-family="Microsoft YaHei, sans-serif">当前入口：IAM 身份管理</text>',
        f'<rect x="{width - 128}" y="9" width="70" height="32" rx="8" fill="#FFFFFF" stroke="#E9EBF0"/>',
        f'<text x="{width - 93}" y="29" text-anchor="middle" font-size="12" fill="#141C30" font-family="Microsoft YaHei, sans-serif">应用</text>',
        f'<text x="{width - 24}" y="29" text-anchor="end" font-size="12" fill="#475168" font-family="Microsoft YaHei, sans-serif">管理员</text>',
        f'<rect x="{panel_x}" y="{panel_y}" width="{panel_w}" height="{panel_h:.1f}" rx="12" fill="#FFFFFF" stroke="#E9EBF0"/>',
        f'<text x="{panel_x + pad}" y="{panel_y + pad + 14}" font-size="14" font-weight="600" fill="#141C30" font-family="Microsoft YaHei, sans-serif">切换应用</text>',
        f'<text x="{panel_x + panel_w - pad}" y="{panel_y + pad + 14}" text-anchor="end" font-size="12" fill="#475168" font-family="Microsoft YaHei, sans-serif">关闭</text>',
    ]
    grid_y = panel_y + pad + 28 + 12
    for index, (title, meta, active) in enumerate(ITEMS):
        row, col = divmod(index, 3)
        x = panel_x + pad + col * (cell_w + gap)
        y = grid_y + row * (cell_h + gap)
        fill = "#EAF0FF" if active else "#FFFFFF"
        stroke = "#245BE7" if active else "#E9EBF0"
        parts += [
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell_w:.1f}" height="{cell_h}" rx="8" fill="{fill}" stroke="{stroke}"/>',
            f'<text x="{x + 10:.1f}" y="{y + 30:.1f}" font-size="13" font-weight="600" fill="#141C30" font-family="Microsoft YaHei, sans-serif">{escape(title)}</text>',
            f'<text x="{x + 10:.1f}" y="{y + 50:.1f}" font-size="11" fill="#596277" font-family="Microsoft YaHei, sans-serif">{escape("当前入口" if active else meta.upper())}</text>',
        ]
    # 主内容占位与底部候选标注
    content_x = sider + 24
    content_w = width - sider - 48
    parts += [
        f'<rect x="{content_x}" y="{header + 24}" width="{max(content_w, 40)}" height="260" rx="12" fill="#FFFFFF" stroke="#E9EBF0"/>',
        f'<text x="{content_x + 20}" y="{header + 58}" font-size="16" font-weight="600" fill="#141C30" font-family="Microsoft YaHei, sans-serif">身份管理 · 应用</text>',
        f'<rect x="{content_x + 20}" y="{header + 80}" width="{max(content_w - 40, 20):.1f}" height="36" rx="8" fill="#F7F9FD"/>',
        f'<rect x="16" y="{height - 34}" width="{width - 32}" height="24" rx="6" fill="#FFF7E6"/>',
        f'<text x="24" y="{height - 18}" font-size="11" fill="#B45309" font-family="Microsoft YaHei, sans-serif">候选弹层截图（合成样本，非视觉基准，待独立评审） · {width}×{height}</text>',
        '</svg>',
    ]
    return "\n".join(parts)


def main() -> int:
    for width, height, kind in VIEWPORTS:
        path = OUT / f"launcher-{width}x{height}.svg"
        path.write_text(render(width, height, kind), encoding="utf-8")
        print(path.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
