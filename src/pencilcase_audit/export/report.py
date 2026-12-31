"""高颜值体检报告与社死分享小票导出引擎（PNG / SVG / 独立离线 HTML）。"""

from __future__ import annotations

import hashlib
import html
import io
import os
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import List, Literal, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont

from pencilcase_audit.config import DEFAULT_CATEGORIES, ROAST_LEVEL_LABELS
from pencilcase_audit.core.billing import ZERO
from pencilcase_audit.core.diagnosis import AuditReport, PrescriptionItem, fmt_cny

ReportVariant = Literal["receipt", "full"]


@dataclass
class ExportOptions:
    variant: ReportVariant = "receipt"
    anonymize: bool = True
    include_tool_names: bool = False
    include_price_details: bool = False


# ---------------------------------------------------------------------------
# 隐私脱敏辅助
# ---------------------------------------------------------------------------
def _safe_alias(report: AuditReport, opts: ExportOptions) -> str:
    if opts.anonymize:
        return "匿名装备爱好者"
    return report.display_alias or "匿名装备爱好者"


def _safe_tool_name(item: PrescriptionItem, index: int, opts: ExportOptions) -> str:
    if opts.include_tool_names:
        return item.name
    cat_label = DEFAULT_CATEGORIES.get(item.category, {}).get("short", "工具")
    return f"某{cat_label}项目 #{index:02d}"


def _safe_money(amount: Optional[Decimal], opts: ExportOptions, allow_aggregate: bool = False) -> str:
    if not opts.include_price_details and not allow_aggregate:
        return "¥***"
    return fmt_cny(amount)


_MONEY_PATTERN = re.compile(r"¥[\d,]+(?:\.\d+)?")


def _sanitize_prescription_text(
    text: str,
    item: PrescriptionItem,
    safe_name: str,
    all_tool_names: Sequence[str],
    opts: ExportOptions,
) -> str:
    result = text or ""
    if not opts.include_tool_names:
        if item.name:
            result = result.replace(item.name, safe_name)
        for other in all_tool_names:
            if other and other != item.name:
                result = result.replace(other, "某同类工具")
    if not opts.include_price_details:
        result = _MONEY_PATTERN.sub("¥***", result)
    return result


def _barcode_pattern(seed: str) -> List[int]:
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    bars: List[int] = []
    for byte in digest[:22]:
        bars.append(1 + (byte & 0x03))
        bars.append(1 + ((byte >> 2) & 0x03))
    return bars


# ---------------------------------------------------------------------------
# 跨平台字体自动发现（确保中文与等宽数字完美渲染，无乱码）
# ---------------------------------------------------------------------------
_CJK_FONT_CANDIDATES = [
    # Windows
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    # macOS
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    # Linux
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
]

_CJK_REGULAR_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\NotoSansSC-VF.ttf",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
]

_MONO_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\consolab.ttf",
    r"C:\Windows\Fonts\consola.ttf",
    r"C:\Windows\Fonts\CascadiaMono.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "/System/Library/Fonts/SFNSMono.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
]


def _find_font_path(candidates: Sequence[str]) -> Optional[str]:
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def _load_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if mono:
        path = _find_font_path(_MONO_FONT_CANDIDATES) or _find_font_path(_CJK_REGULAR_CANDIDATES)
    elif bold:
        path = _find_font_path(_CJK_FONT_CANDIDATES)
    else:
        path = _find_font_path(_CJK_REGULAR_CANDIDATES) or _find_font_path(_CJK_FONT_CANDIDATES)

    if path:
        try:
            return ImageFont.truetype(path, size=size, index=2 if "NotoSansCJK-" in path else 0)
        except Exception:
            pass
    return ImageFont.load_default()


def _is_mono_safe(text: str) -> bool:
    """仅当文本全部为 ASCII 或常见货币/标点符号时才使用纯等宽英文字体，杜绝中文方块乱码。"""
    for ch in text:
        if ord(ch) > 127 and ch not in "¥€£·—–/":
            return False
    return True


def _pick_value_font(
    text: str,
    mono_font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    cjk_font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return mono_font if _is_mono_safe(text) else cjk_font


def _wrap_segments(
    draw: ImageDraw.ImageDraw,
    segments: Sequence[str],
    sep: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> List[str]:
    """按短语单元换行（避免把「179 本技术书籍」拆成两行）。"""
    lines: List[str] = []
    current = ""
    for seg in segments:
        trial = seg if not current else f"{current}{sep}{seg}"
        if draw.textlength(trial, font=font) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = seg
    if current:
        lines.append(current)
    return lines


_TOKEN_RE = re.compile(r"[¥$€£]?[A-Za-z0-9][A-Za-z0-9.,:%/_+-]*|.")
_NO_LINE_START = set("，。！？、；：）》】”’,.!?;:)]}")


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
) -> List[str]:
    """按像素宽度精准折行：保持金额/英文单词完整、禁止中文标点出现在行首。"""
    lines: List[str] = []
    for paragraph in (text or "").splitlines() or [""]:
        if not paragraph:
            lines.append("")
            continue
        tokens = _TOKEN_RE.findall(paragraph)
        current = ""
        for tok in tokens:
            trial = current + tok
            if draw.textlength(trial, font=font) <= max_width or not current:
                current = trial
            elif tok in _NO_LINE_START and draw.textlength(trial, font=font) <= max_width + 20:
                current = trial
            else:
                lines.append(current.rstrip())
                current = tok.lstrip()
        if current:
            lines.append(current.rstrip())
    return lines


def _draw_dashed_line(
    draw: ImageDraw.ImageDraw,
    x1: int,
    y: int,
    x2: int,
    color: Tuple[int, int, int] = (182, 173, 158),
    dash: int = 8,
    gap: int = 6,
    width: int = 2,
) -> None:
    x = x1
    while x < x2:
        draw.line([(x, y), (min(x + dash, x2), y)], fill=color, width=width)
        x += dash + gap


def _draw_serrated_edge(
    draw: ImageDraw.ImageDraw,
    x1: int,
    x2: int,
    y: int,
    tooth_w: int,
    tooth_h: int,
    bg_color: Tuple[int, int, int],
    pointing_down: bool,
) -> None:
    x = x1
    while x < x2:
        nx = min(x + tooth_w, x2)
        mx = (x + nx) // 2
        if pointing_down:
            poly = [(x, y), (nx, y), (mx, y + tooth_h)]
        else:
            poly = [(x, y), (nx, y), (mx, y - tooth_h)]
        draw.polygon(poly, fill=bg_color)
        x = nx


def _paste_stamp(
    canvas: Image.Image,
    text: str,
    center_x: int,
    center_y: int,
    color: Tuple[int, int, int] = (198, 40, 41),
) -> None:
    """绘制倾斜复古红色临床诊断印章（高分辨率超采样抗锯齿）。"""
    w, h = 230, 84
    stamp = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stamp)
    rgba = (*color, 215)
    sd.rounded_rectangle([4, 4, w - 5, h - 5], radius=10, outline=rgba, width=5)
    sd.rounded_rectangle([12, 12, w - 13, h - 13], radius=6, outline=rgba, width=2)
    f_stamp = _load_font(28, bold=True)
    tw = sd.textlength(text, font=f_stamp)
    sd.text(((w - tw) / 2, 24), text, fill=rgba, font=f_stamp)
    rotated = stamp.rotate(12, resample=Image.Resampling.BICUBIC, expand=True)
    canvas.paste(rotated, (center_x - rotated.width // 2, center_y - rotated.height // 2), rotated)


def _draw_barcode(
    draw: ImageDraw.ImageDraw,
    seed: str,
    center_x: int,
    top_y: int,
    height: int = 44,
    color: Tuple[int, int, int] = (32, 34, 38),
) -> None:
    bars = _barcode_pattern(seed)
    total_w = sum(b * 2 for b in bars)
    x = center_x - total_w // 2
    for idx, unit in enumerate(bars):
        bw = unit * 2
        if idx % 2 == 0:
            draw.rectangle([x, top_y, x + bw - 1, top_y + height], fill=color)
        x += bw


# ---------------------------------------------------------------------------
# PNG 渲染器（社死分享小票 & 完整体检报告）
# ---------------------------------------------------------------------------
def render_report_png(report: AuditReport, options: Optional[ExportOptions] = None) -> bytes:
    opts = options or ExportOptions()
    is_full = opts.variant == "full"

    # 色板：复古医学体检档案 × 热敏小票
    bg_outer = (237, 231, 218)
    paper = (253, 251, 247)
    paper_alt = (245, 240, 230)
    ink = (27, 29, 31)
    muted = (98, 102, 108)
    red = (198, 40, 41)
    green = (31, 110, 67)
    amber = (184, 107, 20)
    blue = (29, 86, 138)
    border = (205, 197, 184)

    width = 1040 if is_full else 840
    margin = 42
    card_x1 = margin
    card_x2 = width - margin
    pad_x = 48
    inner_x1 = card_x1 + pad_x
    inner_x2 = card_x2 - pad_x
    inner_w = inner_x2 - inner_x1

    # 字体集
    f_brand = _load_font(36, bold=True)
    f_sub = _load_font(17, mono=True)
    f_h2 = _load_font(24, bold=True)
    f_score = _load_font(86, mono=True)
    f_score_den = _load_font(30, mono=True)
    f_rank = _load_font(32, bold=True)
    f_body = _load_font(22)
    f_body_bold = _load_font(22, bold=True)
    f_small = _load_font(18)
    f_mono = _load_font(21, mono=True)
    f_mono_big = _load_font(46, mono=True)
    f_mono_sm = _load_font(17, mono=True)

    # 先用临时画布精确测算总高度，保证永不截断
    dummy = Image.new("RGB", (width, 100), bg_outer)
    dd = ImageDraw.Draw(dummy)

    headline_lines = _wrap_text(dd, report.headline_diagnosis, f_body, inner_w - 36)
    config_lines = _wrap_text(dd, report.config_diagnosis, f_small, inner_w - 36)
    closing_lines = _wrap_text(dd, report.savings_closing_roast, f_small, inner_w - 24)

    top_prescriptions = [p for p in report.prescriptions if p.action != "keep"][: (8 if is_full else 3)]
    if not top_prescriptions:
        top_prescriptions = report.prescriptions[: (4 if is_full else 2)]

    all_tool_names = [p.name for p in report.prescriptions]
    # 估算动态块高度
    presc_height = 0
    presc_wrapped: List[Tuple[PrescriptionItem, str, List[str]]] = []
    for idx, p in enumerate(top_prescriptions, start=1):
        t_name = _safe_tool_name(p, idx, opts)
        clean_roast = _sanitize_prescription_text(p.roast, p, t_name, all_tool_names, opts)
        r_lines = _wrap_text(dd, clean_roast, f_small, inner_w - 36)
        presc_wrapped.append((p, t_name, r_lines))
        presc_height += 72 + len(r_lines) * 26 + 22

    unlocked_ach = [a for a in report.achievements if a.unlocked]
    dim_height = (len(report.score.dimensions) * 52 + 76) if is_full else 0
    overlap_height = (min(len(report.overlap.clusters), 4) * 68 + 70) if (is_full and report.overlap.clusters) else 0
    ach_height = (len(unlocked_ach[:6]) * 44 + 74) if (is_full and unlocked_ach) else 0

    est_height = (
        margin * 2
        + 170  # Header
        + 118  # Meta info
        + 215  # Giant score + rank + progress bar
        + 260  # Key metrics table
        + 96 + len(headline_lines) * 32  # Headline box
        + (72 + len(config_lines) * 26 if is_full else 0)
        + dim_height
        + overlap_height
        + (74 + presc_height if presc_wrapped else 0)
        + ach_height
        + 255 + len(closing_lines) * 26  # Savings + equivalents
        + 170  # Footer + barcode
    )

    canvas = Image.new("RGB", (width, est_height), bg_outer)
    draw = ImageDraw.Draw(canvas)

    # 纸张卡片背景
    card_top = margin
    card_bottom = est_height - margin
    draw.rectangle([card_x1, card_top, card_x2, card_bottom], fill=paper, outline=border, width=2)
    # 顶部和底部热敏小票锯齿
    _draw_serrated_edge(draw, card_x1, card_x2, card_top, 20, 10, bg_outer, pointing_down=True)
    _draw_serrated_edge(draw, card_x1, card_x2, card_bottom, 20, 10, bg_outer, pointing_down=False)

    y = card_top + 34

    # 顶部红线标识条
    draw.rectangle([inner_x1, y, inner_x2, y + 6], fill=red)
    y += 22

    # 居中标题
    title_text = "差生文具检测中心"
    tw = draw.textlength(title_text, font=f_brand)
    draw.text(((width - tw) / 2, y), title_text, fill=ink, font=f_brand)
    y += 48

    sub_text = "PENCILCASE AUDIT CENTER  ·  " + ("FULL CLINICAL DOSSIER" if is_full else "THERMAL AUDIT RECEIPT")
    sw = draw.textlength(sub_text, font=f_sub)
    draw.text(((width - sw) / 2, y), sub_text, fill=muted, font=f_sub)
    y += 30

    doc_label = "个人生产力装备完整体检报告" if is_full else "个人生产力装备社死小票"
    dlw = draw.textlength(doc_label, font=f_small)
    draw.text(((width - dlw) / 2, y), doc_label, fill=ink, font=f_small)
    y += 36

    draw.line([(inner_x1, y), (inner_x2, y)], fill=ink, width=2)
    y += 18

    # 档案元信息（严格脱敏）
    meta_rows = [
        ("档案编号", report.archive_id),
        ("检测日期", report.generated_at[:10]),
        ("受检对象", _safe_alias(report, opts)),
        ("毒舌档位", ROAST_LEVEL_LABELS.get(report.roast_level, "正常模式")),
    ]
    for k, v in meta_rows:
        draw.text((inner_x1, y), k, fill=muted, font=f_small)
        vf = _pick_value_font(v, f_mono_sm, f_small)
        vw = draw.textlength(v, font=vf)
        draw.text((inner_x2 - vw, y + 1), v, fill=ink, font=vf)
        y += 28
    y += 10
    _draw_dashed_line(draw, inner_x1, y, inner_x2)
    y += 22

    # 核心分数区
    score_val = report.score.index_score
    score_color = red if score_val >= 60 else (amber if score_val >= 40 else green)
    score_str = str(score_val)
    den_str = " / 100"
    sw_main = draw.textlength(score_str, font=f_score)
    sw_den = draw.textlength(den_str, font=f_score_den)
    start_x = (width - (sw_main + sw_den)) / 2
    draw.text((start_x, y), score_str, fill=score_color, font=f_score)
    draw.text((start_x + sw_main, y + 48), den_str, fill=muted, font=f_score_den)

    # 右上角加盖红色临床诊断印章
    stamp_color = red if score_val >= 40 else green
    _paste_stamp(canvas, report.score.rank.stamp_text, inner_x2 - 92, y + 58, color=stamp_color)
    y += 106

    rank_text = f"【{report.score.rank.title}】"
    rw = draw.textlength(rank_text, font=f_rank)
    draw.text(((width - rw) / 2, y), rank_text, fill=ink, font=f_rank)
    y += 48

    # 10 格临床刻度进度条
    seg_count = 10
    seg_gap = 8
    seg_w = (inner_w - seg_gap * (seg_count - 1)) // seg_count
    filled_exact = score_val / 10.0
    for i in range(seg_count):
        sx = inner_x1 + i * (seg_w + seg_gap)
        draw.rectangle([sx, y, sx + seg_w, y + 18], fill=(226, 220, 208))
        if filled_exact >= i + 1:
            draw.rectangle([sx, y, sx + seg_w, y + 18], fill=score_color)
        elif filled_exact > i:
            partial_w = int(seg_w * (filled_exact - i))
            draw.rectangle([sx, y, sx + partial_w, y + 18], fill=score_color)
    y += 38
    _draw_dashed_line(draw, inner_x1, y, inner_x2)
    y += 22

    # 核心指标小票行
    cfg_pct_str = f"{int(round(report.billing.overall_config_ratio * 100))}%" if report.billing.overall_config_ratio is not None else "未记录"
    kpi_rows = [
        ("已登记在册工具", f"{report.billing.active_tool_count} 件"),
        ("持续付费订阅项", f"{report.billing.active_paid_subscription_count} 项"),
        ("闲置吃灰工具", f"{report.billing.idle_tool_count} 件"),
        ("月均持续订阅支出", _safe_money(report.billing.monthly_recurring_cny, opts, allow_aggregate=True)),
        ("年化持续订阅支出", _safe_money(report.billing.annual_recurring_cny, opts, allow_aggregate=True)),
        ("一次性硬件累计支出", _safe_money(report.billing.one_time_sunk_total_cny, opts, allow_aggregate=True)),
        ("折腾配置时间占比", cfg_pct_str),
    ]
    for label, val in kpi_rows:
        draw.text((inner_x1, y), label, fill=ink, font=f_body)
        vf = _pick_value_font(val, f_mono, f_body_bold)
        vw = draw.textlength(val, font=vf)
        # 点状引导线
        lw = draw.textlength(label, font=f_body)
        dot_x1 = int(inner_x1 + lw + 12)
        dot_x2 = int(inner_x2 - vw - 12)
        if dot_x2 > dot_x1 + 10:
            _draw_dashed_line(draw, dot_x1, y + 15, dot_x2, color=(205, 198, 186), dash=3, gap=5, width=1)
        draw.text((inner_x2 - vw, y + 1), val, fill=ink, font=vf)
        y += 33

    y += 12
    _draw_dashed_line(draw, inner_x1, y, inner_x2)
    y += 22

    # 主治医师意见框
    box_h = 46 + len(headline_lines) * 32 + 16
    draw.rectangle([inner_x1, y, inner_x2, y + box_h], fill=paper_alt, outline=border, width=1)
    draw.rectangle([inner_x1, y, inner_x1 + 6, y + box_h], fill=red)
    draw.text((inner_x1 + 20, y + 12), "主治医师临床意见", fill=red, font=f_body_bold)
    ty = y + 46
    for ln in headline_lines:
        draw.text((inner_x1 + 20, ty), ln, fill=ink, font=f_body)
        ty += 32
    y += box_h + 18

    # 完整报告：配置折腾诊断 + 五维拆解 + 重叠摘要
    if is_full:
        cfg_box_h = 42 + len(config_lines) * 26 + 12
        draw.rectangle([inner_x1, y, inner_x2, y + cfg_box_h], fill=paper, outline=border, width=1)
        draw.text((inner_x1 + 16, y + 10), "配置 vs 干活诊断", fill=muted, font=f_small)
        cy = y + 38
        for ln in config_lines:
            draw.text((inner_x1 + 16, cy), ln, fill=ink, font=f_small)
            cy += 26
        y += cfg_box_h + 22

        # 评分维度明细
        draw.text((inner_x1, y), "■ 差生指数五维拆解", fill=ink, font=f_h2)
        y += 38
        for d in report.score.dimensions:
            w_pct = int(round(d.effective_weight * 100))
            label_str = f"{d.label}（权重 {w_pct}%）" if d.evaluated else f"{d.label}（未计入）"
            draw.text((inner_x1, y), label_str, fill=ink if d.evaluated else muted, font=f_small)
            val_str = f"{d.score:.0f} / 100" if d.score is not None else "已降级跳过"
            vf_dim = _pick_value_font(val_str, f_mono_sm, f_small)
            vw = draw.textlength(val_str, font=vf_dim)
            draw.text((inner_x2 - vw, y), val_str, fill=ink if d.evaluated else muted, font=vf_dim)
            y += 26
            bar_y = y
            draw.rectangle([inner_x1, bar_y, inner_x2, bar_y + 10], fill=(230, 224, 212))
            if d.score is not None:
                bar_w = int(inner_w * (d.score / 100.0))
                b_col = red if d.score >= 65 else (amber if d.score >= 40 else green)
                draw.rectangle([inner_x1, bar_y, inner_x1 + bar_w, bar_y + 10], fill=b_col)
            y += 24
        y += 16

        # 功能重叠摘要
        if report.overlap.clusters:
            draw.text((inner_x1, y), "■ 功能重叠警报", fill=ink, font=f_h2)
            y += 36
            for cl in report.overlap.clusters[:4]:
                sev = "高度重叠" if cl.severity == "high" else "部分重叠"
                draw.text((inner_x1, y), f"[{sev}] {cl.title}", fill=red if cl.severity == "high" else amber, font=f_body_bold)
                y += 28
                names_txt = (
                    "、".join(m.name for m in cl.members)
                    if opts.include_tool_names
                    else f"涉及 {len(cl.members)} 项同类工具"
                )
                draw.text((inner_x1 + 14, y), names_txt[:62], fill=muted, font=f_small)
                y += 34
            y += 10

    # 重点劝退处刑榜
    if presc_wrapped:
        _draw_dashed_line(draw, inner_x1, y, inner_x2)
        y += 20
        sec_title = "■ 劝退处刑榜（重点诊断）" if is_full else "■ 重点处方摘录"
        draw.text((inner_x1, y), sec_title, fill=ink, font=f_h2)
        y += 40

        color_map = {"red": red, "amber": amber, "blue": blue, "green": green, "yellow": amber, "slate": muted}
        for idx, (p, t_name, r_lines) in enumerate(presc_wrapped, start=1):
            p_col = color_map.get(p.action_color, muted)
            card_h = 62 + len(r_lines) * 26 + 14
            draw.rectangle([inner_x1, y, inner_x2, y + card_h], fill=paper_alt, outline=border, width=1)
            draw.rectangle([inner_x1, y, inner_x1 + 5, y + card_h], fill=p_col)

            draw.text((inner_x1 + 16, y + 10), f"{idx:02d} / {t_name}", fill=ink, font=f_body_bold)

            # 右上角处方标签
            tag_txt = p.action_label
            tw_tag = draw.textlength(tag_txt, font=f_small)
            tx1 = int(inner_x2 - tw_tag - 28)
            draw.rectangle([tx1, y + 8, inner_x2 - 12, y + 36], fill=p_col)
            draw.text((tx1 + 8, y + 10), tag_txt, fill=(255, 255, 255), font=f_small)

            # 金额与频次一行
            if p.is_hardware and p.billing_cycle == "one_time":
                stat_txt = f"一次性购入 {_safe_money(p.purchase_cost_cny, opts)}  |  每周使用 {p.weekly_uses:g} 次"
            else:
                save_str = (
                    f"  |  预计年省 {_safe_money(p.annual_saveable_cny, opts)}"
                    if p.annual_saveable_cny > ZERO
                    else ""
                )
                stat_txt = f"月均 {_safe_money(p.monthly_cost_cny, opts)}  |  每周使用 {p.weekly_uses:g} 次{save_str}"
            draw.text((inner_x1 + 16, y + 40), stat_txt, fill=muted, font=f_small)

            ry = y + 66
            for ln in r_lines:
                draw.text((inner_x1 + 16, ry), ln, fill=ink, font=f_small)
                ry += 26
            y += card_h + 14

    # 完整报告：隐藏成就
    if is_full and unlocked_ach:
        y += 8
        draw.text((inner_x1, y), "■ 已解锁临床成就", fill=ink, font=f_h2)
        y += 38
        for ach in unlocked_ach[:6]:
            draw.text((inner_x1 + 6, y), f"[{ach.badge}] {ach.title}", fill=red, font=f_body_bold)
            ev = ach.evidence or ach.description
            ev_w = draw.textlength(ev, font=f_small)
            if ev_w < inner_w - 260:
                draw.text((inner_x2 - ev_w, y + 2), ev, fill=muted, font=f_small)
            y += 38

    # 年度预计可节省总栏
    y += 10
    _draw_dashed_line(draw, inner_x1, y, inner_x2)
    y += 22

    save_title = "年度预计可节省（持续订阅）"
    stw = draw.textlength(save_title, font=f_body_bold)
    draw.text(((width - stw) / 2, y), save_title, fill=muted, font=f_body_bold)
    y += 36

    save_amt = _safe_money(report.annual_saveable_cny, opts, allow_aggregate=True)
    saw = draw.textlength(save_amt, font=f_mono_big)
    draw.text(((width - saw) / 2, y), save_amt, fill=green, font=f_mono_big)
    y += 62

    # 趣味等价物（按完整词组换行，不把「179 本技术书籍」劈成两行）
    top_eq = [eq for eq in report.equivalents[:4] if eq.count > 0]
    if top_eq:
        eq_parts = [f"{eq.count} {eq.label}" for eq in top_eq]
        eq_parts[0] = f"相当于：{eq_parts[0]}"
        eq_wrapped = _wrap_segments(draw, eq_parts, "  ·  ", f_body, inner_w)
        for ln in eq_wrapped:
            lw = draw.textlength(ln, font=f_body)
            draw.text(((width - lw) / 2, y), ln, fill=ink, font=f_body)
            y += 30
    else:
        eq_txt = "当前账单已相当精简，暂无明显可退订浪费用项。"
        lw = draw.textlength(eq_txt, font=f_small)
        draw.text(((width - lw) / 2, y), eq_txt, fill=muted, font=f_small)
        y += 28

    y += 6
    for ln in closing_lines:
        lw = draw.textlength(ln, font=f_small)
        draw.text(((width - lw) / 2, y), ln, fill=muted, font=f_small)
        y += 25

    y += 16
    _draw_dashed_line(draw, inner_x1, y, inner_x2)
    y += 22

    # 页脚条形码
    review_txt = "建议三个月后复查  ·  仅供理性消费参考"
    rvw = draw.textlength(review_txt, font=f_small)
    draw.text(((width - rvw) / 2, y), review_txt, fill=muted, font=f_small)
    y += 34

    _draw_barcode(draw, report.archive_id, width // 2, y, height=46)
    y += 56

    foot_slug = f"pencilcase-audit  ·  {report.archive_id}"
    fsw = draw.textlength(foot_slug, font=f_mono_sm)
    draw.text(((width - fsw) / 2, y), foot_slug, fill=muted, font=f_mono_sm)
    y += 40

    # 精准裁剪至真实内容底边，重绘底边锯齿，确保底部留白精致匀称
    final_h = y + margin + 10
    if final_h < est_height:
        cropped = canvas.crop((0, 0, width, final_h))
        cd = ImageDraw.Draw(cropped)
        cd.rectangle([0, final_h - margin, width, final_h], fill=bg_outer)
        cd.line([(card_x1, final_h - margin), (card_x2, final_h - margin)], fill=border, width=2)
        _draw_serrated_edge(cd, card_x1, card_x2, final_h - margin, 20, 10, bg_outer, pointing_down=False)
        canvas = cropped

    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# SVG 矢量报告渲染器
# ---------------------------------------------------------------------------
def _wrap_chars(text: str, max_units: int) -> List[str]:
    """按视觉字符宽度（中文=2, ASCII=1）换行，确保 SVG 文本不溢出。"""
    lines: List[str] = []
    for para in (text or "").splitlines() or [""]:
        cur = ""
        units = 0
        for ch in para:
            w = 2 if ord(ch) > 127 else 1
            if units + w > max_units and cur:
                lines.append(cur)
                cur = ch
                units = w
            else:
                cur += ch
                units += w
        if cur:
            lines.append(cur)
    return lines


def render_report_svg(report: AuditReport, options: Optional[ExportOptions] = None) -> str:
    opts = options or ExportOptions()
    is_full = opts.variant == "full"
    w = 780 if is_full else 620
    pad = 36
    ix1 = pad + 32
    ix2 = w - pad - 32
    iw = ix2 - ix1
    score = report.score.index_score
    score_col = "#C62829" if score >= 60 else ("#B86B14" if score >= 40 else "#1F6E43")
    stamp_col = "#C62829" if score >= 40 else "#1F6E43"

    headline_lines = _wrap_chars(report.headline_diagnosis, 56 if is_full else 42)
    top_presc = [p for p in report.prescriptions if p.action != "keep"][: (6 if is_full else 3)]
    if not top_presc:
        top_presc = report.prescriptions[:2]

    parts: List[str] = []
    y = pad + 42

    # Header
    parts.append(f'<rect x="{ix1}" y="{y}" width="{iw}" height="5" fill="#C62829"/>')
    y += 38
    parts.append(f'<text x="{w/2}" y="{y}" text-anchor="middle" font-size="28" font-weight="700" fill="#1B1D1F">差生文具检测中心</text>')
    y += 24
    parts.append(f'<text x="{w/2}" y="{y}" text-anchor="middle" font-size="12" font-family="Consolas, monospace" letter-spacing="2" fill="#62666C">PENCILCASE AUDIT CENTER</text>')
    y += 24
    sub_cn = "个人生产力装备完整体检报告" if is_full else "个人生产力装备社死小票"
    parts.append(f'<text x="{w/2}" y="{y}" text-anchor="middle" font-size="14" fill="#1B1D1F">{html.escape(sub_cn)}</text>')
    y += 16
    parts.append(f'<line x1="{ix1}" y1="{y}" x2="{ix2}" y2="{y}" stroke="#1B1D1F" stroke-width="1.5"/>')
    y += 24

    meta = [
        ("档案编号", report.archive_id),
        ("检测日期", report.generated_at[:10]),
        ("受检对象", _safe_alias(report, opts)),
        ("毒舌档位", ROAST_LEVEL_LABELS.get(report.roast_level, "正常模式")),
    ]
    for k, v in meta:
        parts.append(f'<text x="{ix1}" y="{y}" font-size="13" fill="#62666C">{html.escape(k)}</text>')
        parts.append(f'<text x="{ix2}" y="{y}" text-anchor="end" font-size="13" font-family="Consolas, monospace" fill="#1B1D1F">{html.escape(v)}</text>')
        y += 22

    y += 6
    parts.append(f'<line x1="{ix1}" y1="{y}" x2="{ix2}" y2="{y}" stroke="#B6AD9E" stroke-dasharray="6,4"/>')
    y += 68

    # Giant Score + Stamp
    parts.append(
        f'<text x="{w/2}" y="{y}" text-anchor="middle" font-family="Consolas, monospace" font-size="64" font-weight="700" fill="{score_col}">{score}'
        f'<tspan font-size="22" fill="#62666C"> / 100</tspan></text>'
    )
    parts.append(
        f'<g transform="translate({ix2 - 74}, {y - 34}) rotate(-12)">'
        f'<rect x="-66" y="-22" width="132" height="44" rx="6" fill="none" stroke="{stamp_col}" stroke-width="3" opacity="0.85"/>'
        f'<rect x="-60" y="-16" width="120" height="32" rx="4" fill="none" stroke="{stamp_col}" stroke-width="1" opacity="0.85"/>'
        f'<text x="0" y="7" text-anchor="middle" font-size="18" font-weight="700" fill="{stamp_col}" opacity="0.9">{html.escape(report.score.rank.stamp_text)}</text>'
        f'</g>'
    )
    y += 38
    parts.append(f'<text x="{w/2}" y="{y}" text-anchor="middle" font-size="22" font-weight="700" fill="#1B1D1F">【{html.escape(report.score.rank.title)}】</text>')
    y += 24

    # 10-segment bar
    seg_gap = 6
    seg_w = (iw - seg_gap * 9) / 10
    for i in range(10):
        sx = ix1 + i * (seg_w + seg_gap)
        fill = score_col if score >= (i + 1) * 10 else "#E2DCD0"
        parts.append(f'<rect x="{sx:.1f}" y="{y}" width="{seg_w:.1f}" height="12" rx="2" fill="{fill}"/>')
    y += 28
    parts.append(f'<line x1="{ix1}" y1="{y}" x2="{ix2}" y2="{y}" stroke="#B6AD9E" stroke-dasharray="6,4"/>')
    y += 26

    cfg_pct_str = f"{int(round(report.billing.overall_config_ratio * 100))}%" if report.billing.overall_config_ratio is not None else "未记录"
    kpis = [
        ("已登记在册工具", f"{report.billing.active_tool_count} 件"),
        ("持续付费订阅", f"{report.billing.active_paid_subscription_count} 项"),
        ("闲置吃灰工具", f"{report.billing.idle_tool_count} 件"),
        ("月均持续订阅支出", _safe_money(report.billing.monthly_recurring_cny, opts, allow_aggregate=True)),
        ("年化持续订阅支出", _safe_money(report.billing.annual_recurring_cny, opts, allow_aggregate=True)),
        ("折腾配置时间占比", cfg_pct_str),
    ]
    for k, v in kpis:
        parts.append(f'<text x="{ix1}" y="{y}" font-size="14" fill="#1B1D1F">{html.escape(k)}</text>')
        parts.append(f'<text x="{ix2}" y="{y}" text-anchor="end" font-size="15" font-family="Consolas, monospace" font-weight="700" fill="#1B1D1F">{html.escape(v)}</text>')
        y += 26

    y += 8
    box_h = 38 + len(headline_lines) * 22 + 12
    parts.append(f'<rect x="{ix1}" y="{y}" width="{iw}" height="{box_h}" fill="#F5F0E6" stroke="#CDC5B8"/>')
    parts.append(f'<rect x="{ix1}" y="{y}" width="5" height="{box_h}" fill="#C62829"/>')
    parts.append(f'<text x="{ix1 + 16}" y="{y + 24}" font-size="14" font-weight="700" fill="#C62829">主治医师临床意见</text>')
    ty = y + 48
    for ln in headline_lines:
        parts.append(f'<text x="{ix1 + 16}" y="{ty}" font-size="14" fill="#1B1D1F">{html.escape(ln)}</text>')
        ty += 22
    y += box_h + 22

    if top_presc:
        all_tool_names = [p.name for p in report.prescriptions]
        parts.append(f'<text x="{ix1}" y="{y}" font-size="16" font-weight="700" fill="#1B1D1F">■ 重点劝退处方</text>')
        y += 16
        for idx, p in enumerate(top_presc, start=1):
            t_name = _safe_tool_name(p, idx, opts)
            clean_roast = _sanitize_prescription_text(p.roast, p, t_name, all_tool_names, opts)
            r_lines = _wrap_chars(clean_roast, 56 if is_full else 42)
            ch = 48 + len(r_lines) * 20 + 10
            parts.append(f'<rect x="{ix1}" y="{y}" width="{iw}" height="{ch}" fill="#F5F0E6" stroke="#CDC5B8"/>')
            parts.append(f'<text x="{ix1 + 12}" y="{y + 22}" font-size="14" font-weight="700" fill="#1B1D1F">{idx:02d} / {html.escape(t_name)}</text>')
            parts.append(f'<text x="{ix2 - 12}" y="{y + 22}" text-anchor="end" font-size="13" font-weight="700" fill="#C62829">[{html.escape(p.action_label)}]</text>')
            stat = (
                f"一次性 {_safe_money(p.purchase_cost_cny, opts)} · 每周 {p.weekly_uses:g} 次"
                if p.is_hardware and p.billing_cycle == "one_time"
                else f"月均 {_safe_money(p.monthly_cost_cny, opts)} · 每周 {p.weekly_uses:g} 次"
            )
            parts.append(f'<text x="{ix1 + 12}" y="{y + 40}" font-size="12" font-family="Consolas, monospace" fill="#62666C">{html.escape(stat)}</text>')
            ry = y + 58
            for ln in r_lines:
                parts.append(f'<text x="{ix1 + 12}" y="{ry}" font-size="13" fill="#1B1D1F">{html.escape(ln)}</text>')
                ry += 20
            y += ch + 10

    y += 10
    parts.append(f'<line x1="{ix1}" y1="{y}" x2="{ix2}" y2="{y}" stroke="#B6AD9E" stroke-dasharray="6,4"/>')
    y += 28
    parts.append(f'<text x="{w/2}" y="{y}" text-anchor="middle" font-size="14" fill="#62666C">年度预计可节省（持续订阅）</text>')
    y += 42
    save_amt = _safe_money(report.annual_saveable_cny, opts, allow_aggregate=True)
    parts.append(f'<text x="{w/2}" y="{y}" text-anchor="middle" font-family="Consolas, monospace" font-size="36" font-weight="700" fill="#1F6E43">{html.escape(save_amt)}</text>')
    y += 26
    top_eq = [eq for eq in report.equivalents[:3] if eq.count > 0]
    if top_eq:
        eq_txt = "相当于：" + " · ".join(f"{eq.count} {eq.label}" for eq in top_eq)
        parts.append(f'<text x="{w/2}" y="{y}" text-anchor="middle" font-size="14" fill="#1B1D1F">{html.escape(eq_txt)}</text>')
        y += 24

    y += 12
    parts.append(f'<line x1="{ix1}" y1="{y}" x2="{ix2}" y2="{y}" stroke="#B6AD9E" stroke-dasharray="6,4"/>')
    y += 26
    parts.append(f'<text x="{w/2}" y="{y}" text-anchor="middle" font-size="13" fill="#62666C">建议三个月后复查</text>')
    y += 14

    # SVG Barcode
    bars = _barcode_pattern(report.archive_id)
    total_bw = sum(b * 2 for b in bars)
    bx = (w - total_bw) / 2
    for idx, unit in enumerate(bars):
        bw = unit * 2
        if idx % 2 == 0:
            parts.append(f'<rect x="{bx:.1f}" y="{y}" width="{bw:.1f}" height="34" fill="#202226"/>')
        bx += bw
    y += 50
    parts.append(f'<text x="{w/2}" y="{y}" text-anchor="middle" font-size="12" font-family="Consolas, monospace" fill="#62666C">pencilcase-audit · {html.escape(report.archive_id)}</text>')
    y += 38

    total_h = int(y + pad)
    body_svg = "\n  ".join(parts)
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{total_h}" viewBox="0 0 {w} {total_h}">\n'
        f'  <style>text {{ font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans SC", sans-serif; }}</style>\n'
        f'  <rect width="100%" height="100%" fill="#EDE7DA"/>\n'
        f'  <rect x="{pad}" y="{pad}" width="{w - pad * 2}" height="{total_h - pad * 2}" fill="#FDFBF7" stroke="#CDC5B8" stroke-width="1.5"/>\n'
        f'  {body_svg}\n'
        f'</svg>\n'
    )


# ---------------------------------------------------------------------------
# 独立离线 HTML 报告渲染器（零外链，支持直接打印为 PDF）
# ---------------------------------------------------------------------------
def render_report_html(report: AuditReport, options: Optional[ExportOptions] = None) -> str:
    opts = options or ExportOptions()
    is_full = opts.variant == "full"
    score = report.score.index_score
    score_col = "#C62829" if score >= 60 else ("#B86B14" if score >= 40 else "#1F6E43")
    cfg_pct = f"{int(round(report.billing.overall_config_ratio * 100))}%" if report.billing.overall_config_ratio is not None else "未记录"

    # 处方列表 HTML
    all_tool_names = [p.name for p in report.prescriptions]
    presc_rows: List[str] = []
    shown = report.prescriptions if is_full else [p for p in report.prescriptions if p.action != "keep"][:4]
    for idx, p in enumerate(shown, start=1):
        safe_name = _safe_tool_name(p, idx, opts)
        t_name = html.escape(safe_name)
        clean_roast = _sanitize_prescription_text(p.roast, p, safe_name, all_tool_names, opts)
        clean_reason = _sanitize_prescription_text(p.reason, p, safe_name, all_tool_names, opts)
        cost_line = (
            f"一次性购入 {_safe_money(p.purchase_cost_cny, opts)} · 每周使用 {p.weekly_uses:g} 次"
            if p.is_hardware and p.billing_cycle == "one_time"
            else f"月均 {_safe_money(p.monthly_cost_cny, opts)} · 每周使用 {p.weekly_uses:g} 次"
            + (f" · 年省 {_safe_money(p.annual_saveable_cny, opts)}" if p.annual_saveable_cny > ZERO else "")
        )
        presc_rows.append(
            f"""
            <div class="rx-card rx-{html.escape(p.action_color)}">
              <div class="rx-head">
                <strong>{idx:02d} / {t_name}</strong>
                <span class="rx-badge badge-{html.escape(p.action_color)}">{html.escape(p.action_badge)}</span>
              </div>
              <div class="rx-meta mono">{html.escape(cost_line)}</div>
              <p class="rx-roast">{html.escape(clean_roast)}</p>
              <div class="rx-reason">诊断依据：{html.escape(clean_reason)}</div>
            </div>
            """
        )

    dim_rows = ""
    if is_full:
        items_html = []
        for d in report.score.dimensions:
            pct = int(round(d.score)) if d.score is not None else 0
            w_pct = int(round(d.effective_weight * 100))
            val = f"{d.score:.0f} / 100" if d.score is not None else "已降级跳过"
            items_html.append(
                f"""
                <div class="dim-item">
                  <div class="dim-row"><span>{html.escape(d.label)}（有效权重 {w_pct}%）</span><span class="mono">{html.escape(val)}</span></div>
                  <div class="dim-track"><div class="dim-fill" style="width:{pct}%"></div></div>
                  <div class="dim-detail">{html.escape(d.detail)}</div>
                </div>
                """
            )
        dim_rows = f'<section class="sec"><h3>五维评分透明拆解</h3>{"".join(items_html)}</section>'

    eq_html = "".join(
        f'<span class="eq-pill">{html.escape(eq.emoji)} <strong>{eq.count}</strong> {html.escape(eq.label)}</span>'
        for eq in report.equivalents
        if eq.count > 0
    ) or '<span class="muted">当前账单已相当精简</span>'

    ach_html = ""
    unlocked = [a for a in report.achievements if a.unlocked]
    if is_full and unlocked:
        pills = "".join(
            f'<div class="ach-item"><strong>{html.escape(a.icon)} {html.escape(a.title)}</strong><span>{html.escape(a.evidence)}</span></div>'
            for a in unlocked
        )
        ach_html = f'<section class="sec"><h3>已解锁临床成就</h3><div class="ach-grid">{pills}</div></section>'

    max_w = "820px" if is_full else "500px"
    title_doc = f"差生文具检测仪体检报告 - {report.archive_id}"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{html.escape(title_doc)}</title>
  <style>
    :root {{ --bg:#EDE7DA; --paper:#FDFBF7; --alt:#F5F0E6; --ink:#1B1D1F; --muted:#5D6168; --red:#C62829; --green:#1F6E43; --amber:#B86B14; --blue:#1D568A; --line:#CFC7B8; }}
    * {{ box-sizing: border-box; }}
    body {{ margin:0; padding:32px 16px; background:var(--bg); color:var(--ink); font-family:"Noto Sans SC","Microsoft YaHei","PingFang SC",sans-serif; line-height:1.6; }}
    .mono {{ font-family:"Cascadia Mono","Consolas","SFMono-Regular",monospace; font-variant-numeric:tabular-nums; }}
    .sheet {{ overflow-wrap:anywhere; max-width:{max_w}; margin:0 auto; background:var(--paper); border:1px solid var(--line); padding:36px 34px; box-shadow:0 12px 32px rgba(27,29,31,.08); position:relative; }}
    .topbar {{ height:6px; background:var(--red); margin-bottom:20px; }}
    header {{ text-align:center; border-bottom:2px solid var(--ink); padding-bottom:16px; }}
    header h1 {{ margin:0; font-size:28px; letter-spacing:3px; font-family:"Noto Serif SC","Songti SC","SimSun",serif; }}
    header .en {{ font-size:12px; letter-spacing:2px; color:var(--muted); margin-top:4px; }}
    .meta {{ margin:14px 0; border-bottom:1px dashed var(--line); padding-bottom:12px; font-size:13px; }}
    .meta-row {{ display:flex; justify-content:space-between; padding:3px 0; }}
    .score-hero {{ text-align:center; padding:18px 0; border-bottom:1px dashed var(--line); position:relative; }}
    .score-num {{ font-size:66px; font-weight:700; color:{score_col}; line-height:1.05; }}
    .score-num span {{ font-size:22px; color:var(--muted); }}
    .rank {{ font-size:22px; font-weight:700; margin-top:6px; }}
    .stamp {{ position:absolute; right:8px; top:16px; border:3px solid {score_col}; color:{score_col}; padding:6px 12px; font-weight:700; font-size:15px; transform:rotate(-11deg); opacity:.86; letter-spacing:2px; }}
    .kpis {{ margin:16px 0; border-bottom:1px dashed var(--line); padding-bottom:12px; }}
    .kpi {{ display:flex; justify-content:space-between; padding:5px 0; border-bottom:1px dotted #E2DCD0; font-size:14px; }}
    .quote {{ background:var(--alt); border-left:5px solid var(--red); padding:14px 16px; margin:18px 0; }}
    .quote h4 {{ margin:0 0 6px; color:var(--red); font-size:14px; }}
    .sec {{ margin-top:24px; }}
    .sec h3 {{ font-size:16px; border-bottom:1px solid var(--ink); padding-bottom:6px; margin-bottom:12px; }}
    .rx-card {{ background:var(--alt); border:1px solid var(--line); border-left:4px solid var(--muted); padding:12px 14px; margin-bottom:10px; }}
    .rx-red {{ border-left-color:var(--red); }} .rx-amber, .rx-yellow {{ border-left-color:var(--amber); }} .rx-blue {{ border-left-color:var(--blue); }} .rx-green {{ border-left-color:var(--green); }}
    .rx-head {{ display:flex; justify-content:space-between; align-items:center; gap:8px; }}
    .rx-badge {{ font-size:12px; font-weight:700; padding:2px 8px; border-radius:2px; color:#fff; background:var(--muted); }}
    .badge-red {{ background:var(--red); }} .badge-amber, .badge-yellow {{ background:var(--amber); }} .badge-blue {{ background:var(--blue); }} .badge-green {{ background:var(--green); }}
    .rx-meta {{ font-size:12px; color:var(--muted); margin:4px 0 6px; }}
    .rx-roast {{ margin:4px 0; font-size:14px; }}
    .rx-reason {{ font-size:12px; color:var(--muted); }}
    .dim-item {{ margin-bottom:12px; }}
    .dim-row {{ display:flex; justify-content:space-between; font-size:13px; }}
    .dim-track {{ height:8px; background:#E2DCD0; margin:4px 0; }}
    .dim-fill {{ height:100%; background:var(--red); }}
    .dim-detail {{ font-size:12px; color:var(--muted); }}
    .savings-box {{ text-align:center; border-top:1px dashed var(--line); border-bottom:1px dashed var(--line); padding:20px 0; margin-top:20px; }}
    .savings-amt {{ font-size:40px; font-weight:700; color:var(--green); margin:6px 0; }}
    .eq-wrap {{ display:flex; flex-wrap:wrap; justify-content:center; gap:8px; margin-top:10px; }}
    .eq-pill {{ background:var(--alt); border:1px solid var(--line); padding:4px 10px; font-size:13px; }}
    .ach-grid {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(220px, 1fr)); gap:8px; }}
    .ach-item {{ background:var(--alt); border:1px solid var(--line); padding:8px 10px; font-size:13px; display:flex; flex-direction:column; }}
    .ach-item span {{ font-size:12px; color:var(--muted); }}
    footer {{ text-align:center; margin-top:22px; font-size:12px; color:var(--muted); }}
    .print-btn {{ display:block; margin:16px auto 0; padding:8px 18px; background:var(--ink); color:#fff; border:none; cursor:pointer; font-size:13px; }}
    @media print {{ body {{ background:#fff; padding:0; }} .sheet {{ box-shadow:none; border:none; }} .print-btn {{ display:none; }} }}
  </style>
</head>
<body>
  <article class="sheet">
    <div class="topbar"></div>
    <header>
      <h1>差生文具检测中心</h1>
      <div class="en mono">PENCILCASE AUDIT CENTER</div>
    </header>
    <div class="meta">
      <div class="meta-row"><span>档案编号</span><span class="mono">{html.escape(report.archive_id)}</span></div>
      <div class="meta-row"><span>检测日期</span><span class="mono">{html.escape(report.generated_at[:10])}</span></div>
      <div class="meta-row"><span>受检对象</span><span>{html.escape(_safe_alias(report, opts))}</span></div>
      <div class="meta-row"><span>毒舌档位</span><span>{html.escape(ROAST_LEVEL_LABELS.get(report.roast_level, '正常模式'))}</span></div>
    </div>
    <div class="score-hero">
      <div class="stamp">{html.escape(report.score.rank.stamp_text)}</div>
      <div class="score-num mono">{score}<span> / 100</span></div>
      <div class="rank">【{html.escape(report.score.rank.title)}】</div>
      <div style="font-size:12px;color:var(--muted);margin-top:6px;">可信度：{html.escape(report.score.credibility_level)} · {html.escape(report.score.credibility_note)}</div>
    </div>
    <div class="kpis">
      <div class="kpi"><span>已登记在册工具</span><strong class="mono">{report.billing.active_tool_count} 件</strong></div>
      <div class="kpi"><span>持续付费订阅</span><strong class="mono">{report.billing.active_paid_subscription_count} 项</strong></div>
      <div class="kpi"><span>闲置吃灰工具</span><strong class="mono">{report.billing.idle_tool_count} 件</strong></div>
      <div class="kpi"><span>月均持续订阅支出</span><strong class="mono">{html.escape(_safe_money(report.billing.monthly_recurring_cny, opts, allow_aggregate=True))}</strong></div>
      <div class="kpi"><span>年化持续订阅支出</span><strong class="mono">{html.escape(_safe_money(report.billing.annual_recurring_cny, opts, allow_aggregate=True))}</strong></div>
      <div class="kpi"><span>一次性硬件累计沉没</span><strong class="mono">{html.escape(_safe_money(report.billing.one_time_sunk_total_cny, opts, allow_aggregate=True))}</strong></div>
      <div class="kpi"><span>折腾配置时间占比</span><strong class="mono">{cfg_pct}</strong></div>
    </div>
    <div class="quote">
      <h4>主治医师临床意见</h4>
      <div>{html.escape(report.headline_diagnosis)}</div>
    </div>
    {dim_rows}
    <section class="sec">
      <h3>劝退处刑榜</h3>
      {"".join(presc_rows) or '<p style="color:var(--muted)">暂无需要处刑的工具。</p>'}
    </section>
    {ach_html}
    <div class="savings-box">
      <div style="font-size:13px;color:var(--muted);">年度预计可节省（仅统计持续订阅）</div>
      <div class="savings-amt mono">{html.escape(_safe_money(report.annual_saveable_cny, opts, allow_aggregate=True))}</div>
      <div class="eq-wrap">{eq_html}</div>
      <p style="font-size:12px;color:var(--muted);margin-top:12px;">{html.escape(report.savings_closing_roast)}</p>
    </div>
    <footer>
      <div>建议三个月后复查 · 网页版生成 · 私人备注不随报告导出</div>
      <div class="mono" style="margin-top:6px;">pencilcase-audit · {html.escape(report.archive_id)}</div>
      <button class="print-btn" onclick="window.print()">打印 / 另存为 PDF</button>
    </footer>
  </article>
</body>
</html>
"""
