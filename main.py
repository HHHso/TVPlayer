# -*- coding: utf-8 -*-
"""
電視模式萬用影片播放器 (TV Mode Universal Video Player)
=====================================================
支援平台：Bilibili（單一影片、分P、合集、b23.tv 短網址）、YouTube（單一影片、播放清單）
核心技術：
  - GUI：Tkinter / ttk（Windows 原生輕量介面，支援高 DPI 與置頂遙控器模式）
  - 清單解析：yt-dlp（僅讀取集數中繼資料，不下載影片）
  - 網頁播放與播完偵測：Playwright（持久化瀏覽器設定檔以保留登入狀態，優先呼叫 Windows 內建 Edge/Chrome 以完整支援 H.264/AAC 編碼）
  - 紀錄保存：本地 JSON 原子寫入（依 平台:影片ID:分P 記錄，新增網址不影響舊紀錄）
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import queue
import random
import re
import struct
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import uuid
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# 可選載入 Pillow（若環境已安裝且清單包含真實本地封面圖，可進行高品質縮放與模糊處理；未安裝時完全以內建純 Python 渲染）
try:
    from PIL import Image as _PILImage
    from PIL import ImageDraw as _PILImageDraw
    from PIL import ImageFilter as _PILImageFilter
    from PIL import ImageTk as _PILImageTk

    _HAS_PIL = True
except Exception:
    _PILImage = None
    _PILImageDraw = None
    _PILImageFilter = None
    _PILImageTk = None
    _HAS_PIL = False

# 嘗試啟用 Windows 高 DPI 清晰渲染（避免非整數縮放造成文字模糊）
if sys.platform == "win32":
    try:
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes

            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

# 延遲檢查第三方套件，若缺少或打包缺相依時保留詳細錯誤原因
YTDLP_IMPORT_ERROR = ""
PLAYWRIGHT_IMPORT_ERROR = ""

try:
    import yt_dlp
except Exception as _exc:
    yt_dlp = None
    YTDLP_IMPORT_ERROR = f"{_exc.__class__.__name__}: {_exc}"

try:
    from playwright.sync_api import sync_playwright
except Exception as _exc:
    sync_playwright = None
    PLAYWRIGHT_IMPORT_ERROR = f"{_exc.__class__.__name__}: {_exc}"


# =============================================================================
# 1. 路徑與常數設定
# =============================================================================

def get_app_dir() -> Path:
    """
    取得應用程式根目錄。
    使用 PyInstaller 打包成 .exe 後，必須以 sys.executable 所在目錄為準，
    才能確保 JSON 紀錄與瀏覽器登入資料永久保存於 .exe 同資料夾。
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


APP_DIR = get_app_dir()
DATA_FILE = APP_DIR / "tv_player_data.json"
PROFILE_DIR = APP_DIR / "browser_profile"

APP_TITLE = "📺 電視模式萬用影片播放器"
APP_VERSION = "1.0.0"

# 預設清單：烏龍派出所（台配國語版）
DEFAULT_PLAYLIST_ID = "default_kochikame_tw"
DEFAULT_PLAYLIST_NAME = "烏龍派出所（台配國語版）"
DEFAULT_PLAYLIST_URLS = [
    "https://b23.tv/e2ikgMC",  # 1-200 集
    "https://b23.tv/5iixVHM",  # 201-353 集
]

# 三種播放模式定義
MODE_UNIQUE_RANDOM = "unique_random"
MODE_FULL_RANDOM = "full_random"
MODE_SEQUENTIAL = "sequential"

MODE_LABELS = {
    MODE_UNIQUE_RANDOM: "🎲 不重複隨機",
    MODE_FULL_RANDOM: "🔀 完全隨機",
    MODE_SEQUENTIAL: "▶️ 順序播放",
}

MODE_DESCRIPTIONS = {
    MODE_UNIQUE_RANDOM: "看過的不再抽到，全部看完後自動開始新一輪",
    MODE_FULL_RANDOM: "每次從整個清單隨機抽取，允許重複抽到",
    MODE_SEQUENTIAL: "依清單順序播放，下次啟動從上次看到的下一集繼續",
}

# Apple TV (tvOS) 沉浸式電影級介面配色
THEME = {
    "bg": "#06090F",              # 接近純黑的深海藍黑電影底色
    "bg_deep": "#04060A",         # 最深層底條 / 凹槽色
    "surface": "#0E141F",         # 沉靜深藍黑浮層表面
    "surface_alt": "#161F30",     # 次要深色半透明膠囊
    "surface_hover": "#233046",   # 懸浮亮度抬升
    "hero_bg": "#0D1320",         # 遙控器播放資訊卡表面
    "border": "#222E42",          # 極低存在感細邊框
    "glass_highlight": "#4F6486", # 頂部微弱高光邊緣
    "focus_ring": "#F2F5FA",      # 柔和純白焦點外框（清晰不刺眼）
    "focus_glow": "#8BB7F0",      # 柔和藍白玻璃微光焦點
    "text": "#F7F9FC",            # Apple TV 高對比柔和純白主文字
    "text_muted": "#C5CFE0",      # 明亮霧銀次要文字（提升深色背景可讀性）
    "text_subtle": "#AEBACB",     # 清晰灰白輔助文字（集數/來源/更新時間/狀態列）
    "cta_bg": "#F5F7FB",          # Apple TV 主操作白色膠囊
    "cta_hover": "#FFFFFF",       # 主按鈕 Hover 提亮
    "cta_fg": "#090D14",          # 主按鈕深色高對比文字
    "accent": "#B9D3FA",          # 柔和冰藍強調文字
    "accent_hover": "#FFFFFF",
    "accent_solid": "#3B82F6",
    "success": "#7CE3A1",         # 柔和翠綠
    "warning": "#FFD67A",         # 柔和琥珀
    "danger": "#FF8B8B",          # 柔和紅
    "danger_solid": "#E0484D",    # 危險確認紅
    "badge_bg": "#192538",        # 資訊標籤底色
    "chip_bg": "#121A28",         # 次要膠囊底色
    "row_even": "#0B1019",        # 列表偶數列
    "row_odd": "#101724",         # 列表奇數列
}

# 內建極簡電影感環境光預設（維持既有鍵值以完全相容已儲存設定，無虛構海報或雜訊）
WALLPAPER_PRESETS: Dict[str, Dict[str, Any]] = {
    "twilight_fjord": {
        "label": "極光暮海",
        "base_top": "#09101C",
        "base_bottom": "#06090F",
        "ambient": "#223E63",
        "ambient_secondary": "#162A44",
        "stops": [
            (0.00, "#09101C"),
            (0.45, "#0D1727"),
            (0.78, "#080D16"),
            (1.00, "#06090F"),
        ],
        "glow": "#2D4D75",
        "mountains": ["#0D1727", "#090F1A", "#06090F"],
        "horizon_ratio": 0.68,
    },
    "alpine_dusk": {
        "label": "暮色山嵐",
        "base_top": "#120D1A",
        "base_bottom": "#07060C",
        "ambient": "#4B2B3F",
        "ambient_secondary": "#2A1F3E",
        "stops": [
            (0.00, "#120D1A"),
            (0.45, "#1A1324"),
            (0.78, "#0C0A14"),
            (1.00, "#07060C"),
        ],
        "glow": "#643B50",
        "mountains": ["#171222", "#100C18", "#07060C"],
        "horizon_ratio": 0.68,
    },
    "obsidian_mist": {
        "label": "極簡曜石",
        "base_top": "#0B0E15",
        "base_bottom": "#05070B",
        "ambient": "#202A3B",
        "ambient_secondary": "#141B27",
        "stops": [
            (0.00, "#0B0E15"),
            (0.45, "#111622"),
            (0.78, "#080B11"),
            (1.00, "#05070B"),
        ],
        "glow": "#2C394E",
        "mountains": ["#111722", "#0B0F17", "#05070B"],
        "horizon_ratio": 0.68,
    },
}

# 16:9 播放清單海報卡的沉靜電影感漸層色組（無誇張霓虹，依清單穩定對應）
TILE_PALETTES: List[Tuple[str, str, str]] = [
    ("#223757", "#0C1524", "#8CBDF8"),  # 午夜深藍
    ("#173740", "#0A1A20", "#76D2DE"),  # 北歐深青
    ("#332347", "#130D1D", "#C4A3F0"),  # 暮光梅紫
    ("#3A2A1E", "#16100C", "#E8BC80"),  # 暖琥珀影
    ("#18342A", "#0A1813", "#7CD4A8"),  # 深林松綠
    ("#3D1E2C", "#160B11", "#E799B5"),  # 酒紅絲絨
]

DEFAULT_UI_PREFS: Dict[str, Any] = {
    "wallpaper": "twilight_fjord",
    "clock_size": "normal",       # normal / large / hidden
    "clock_pos": "left",          # left / center
    "show_tile_names": True,
    "focus_style": "white_ring",  # white_ring / glass_glow
}

FONT_FAMILY = "Microsoft JhengHei UI" if sys.platform == "win32" else "Sans"
FONT_DISPLAY = FONT_FAMILY
_PNG_ALPHA_SUPPORTED: Optional[bool] = None


def resolve_ui_fonts(root: tk.Misc) -> None:
    """
    套用 Apple TV 等級的中英文混合字體：
    - 英文／數字／時鐘：優先 Inter -> SF Pro Display -> SF Pro Text -> Segoe UI
    - 繁體中文：優先 Noto Sans TC，Windows 備援 Microsoft JhengHei UI（macOS 備援 PingFang TC）
    """
    global FONT_FAMILY, FONT_DISPLAY
    try:
        available = set(tkfont.families(root))
        display_candidates = ("Inter", "Inter Variable", "SF Pro Display", "SF Pro Text", "Segoe UI", "Microsoft JhengHei UI")
        for candidate in display_candidates:
            if candidate in available:
                FONT_DISPLAY = candidate
                break

        if sys.platform == "darwin":
            cjk_candidates = ("Noto Sans TC", "PingFang TC", "Microsoft JhengHei UI", "Heiti TC", "Inter")
        else:
            cjk_candidates = ("Noto Sans TC", "Microsoft JhengHei UI", "PingFang TC", "Inter", "Segoe UI")
        for candidate in cjk_candidates:
            if candidate in available:
                FONT_FAMILY = candidate
                break
    except Exception:
        pass


def _hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _rgb_to_hex(r: float, g: float, b: float) -> str:
    ri = max(0, min(255, int(round(r))))
    gi = max(0, min(255, int(round(g))))
    bi = max(0, min(255, int(round(b))))
    return f"#{ri:02X}{gi:02X}{bi:02X}"


def _lerp_rgb(c1: Tuple[float, float, float], c2: Tuple[float, float, float], t: float) -> Tuple[float, float, float]:
    t = max(0.0, min(1.0, t))
    return (
        c1[0] + (c2[0] - c1[0]) * t,
        c1[1] + (c2[1] - c1[1]) * t,
        c1[2] + (c2[2] - c1[2]) * t,
    )


def _sample_gradient(stops: List[Tuple[float, str]], t: float) -> Tuple[float, float, float]:
    t = max(0.0, min(1.0, t))
    for i in range(len(stops) - 1):
        t0, c0 = stops[i]
        t1, c1 = stops[i + 1]
        if t0 <= t <= t1:
            local_t = (t - t0) / max(1e-6, t1 - t0)
            return _lerp_rgb(_hex_to_rgb(c0), _hex_to_rgb(c1), local_t)
    return _hex_to_rgb(stops[-1][1])


def _sample_blurred_wallpaper_rgb(preset_key: str, y: float, total_h: float) -> Tuple[float, float, float]:
    """模擬預先模糊的桌布背景取樣（平滑平均面板後方區塊色彩，供 Liquid Glass 混色使用）。"""
    preset = WALLPAPER_PRESETS.get(preset_key, WALLPAPER_PRESETS["twilight_fjord"])
    stops = preset["stops"]
    h = max(1.0, float(total_h))
    acc_r = acc_g = acc_b = 0.0
    offsets = (-36.0, -18.0, 0.0, 18.0, 36.0)
    for dy in offsets:
        r, g, b = _sample_gradient(stops, (y + dy) / h)
        acc_r += r
        acc_g += g
        acc_b += b
    n = float(len(offsets))
    return acc_r / n, acc_g / n, acc_b / n


def _rounded_rect_points(x1: float, y1: float, x2: float, y2: float, r: float, steps: int = 8) -> List[float]:
    """產生精確圓角矩形的多邊形頂點座標（確保邊緣銳利無變形）。"""
    r = max(0.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if r <= 0.5:
        return [x1, y1, x2, y1, x2, y2, x1, y2]

    pts: List[float] = []
    corners = [
        (x2 - r, y1 + r, -math.pi / 2.0, 0.0),
        (x2 - r, y2 - r, 0.0, math.pi / 2.0),
        (x1 + r, y2 - r, math.pi / 2.0, math.pi),
        (x1 + r, y1 + r, math.pi, 1.5 * math.pi),
    ]
    for cx, cy, start_a, end_a in corners:
        for i in range(steps + 1):
            a = start_a + (end_a - start_a) * (i / steps)
            pts.append(cx + r * math.cos(a))
            pts.append(cy + r * math.sin(a))
    return pts


def draw_rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    r: float,
    fill: str = "",
    outline: str = "",
    width: float = 1.0,
    tags: Tuple[str, ...] = (),
) -> int:
    """在 Canvas 上繪製標準圓角矩形。"""
    pts = _rounded_rect_points(x1, y1, x2, y2, r, steps=12)
    return canvas.create_polygon(pts, fill=fill, outline=outline, width=width, smooth=False, tags=tags)


def _encode_rgba_png(width: int, height: int, rgba_buf: bytearray) -> bytes:
    """將 width×height 的 RGBA bytearray 編碼為標準 PNG bytes（100% 純標準函式庫，無須額外套件）。"""
    stride = width * 4
    raw = bytearray((stride + 1) * height)
    dst = 0
    for y in range(height):
        raw[dst] = 0
        dst += 1
        src = y * stride
        raw[dst:dst + stride] = rgba_buf[src:src + stride]
        dst += stride

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag)
        crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
        return struct.pack("!I", len(payload)) + tag + payload + struct.pack("!I", crc)

    ihdr = struct.pack("!IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=1)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _encode_rgb_png(width: int, height: int, rgb_buf: bytearray) -> bytes:
    """將 width×height 的 RGB bytearray 編碼為標準 PNG bytes。"""
    stride = width * 3
    raw = bytearray((stride + 1) * height)
    dst = 0
    for y in range(height):
        raw[dst] = 0
        dst += 1
        src = y * stride
        raw[dst:dst + stride] = rgb_buf[src:src + stride]
        dst += stride

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag)
        crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
        return struct.pack("!I", len(payload)) + tag + payload + struct.pack("!I", crc)

    ihdr = struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=1)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _png_bytes_to_photo(png_bytes: bytes) -> Optional[tk.PhotoImage]:
    """安全建立支援 Alpha 通道的 tk.PhotoImage（自動偵測 Tk 8.6+ 支援能力）。"""
    global _PNG_ALPHA_SUPPORTED
    if _PNG_ALPHA_SUPPORTED is False:
        return None
    try:
        photo = tk.PhotoImage(data=png_bytes, format="png")
        _PNG_ALPHA_SUPPORTED = True
        return photo
    except Exception:
        _PNG_ALPHA_SUPPORTED = False
        return None


def _get_playlist_cover_path(pl: Optional[Dict[str, Any]]) -> Optional[Path]:
    """若既有清單資料本身帶有真實本地封面路徑，則回傳檔案 Path；否則回傳 None（不使用虛構封面）。"""
    if not pl:
        return None
    for key in ("cover_path", "poster_path", "thumbnail_path", "thumbnail"):
        val = pl.get(key)
        if isinstance(val, str) and val.strip() and not val.lower().startswith(("http://", "https://")):
            p = Path(val.strip())
            if p.is_file():
                return p
    return None


def _build_rounded_glass_png(
    width: int,
    height: int,
    radius: float,
    fill_top: Tuple[int, int, int, int],
    fill_bottom: Tuple[int, int, int, int],
    border_color: Tuple[int, int, int, int] = (255, 255, 255, 36),
    border_width: float = 1.0,
    top_highlight: Tuple[int, int, int, int] = (255, 255, 255, 52),
) -> bytes:
    """使用 SDF 次像素反鋸齒繪製圓角半透明磨砂膠囊／面板 RGBA PNG。"""
    w = max(4, int(round(width)))
    h = max(4, int(round(height)))
    r = max(0.0, min(float(radius), w * 0.5, h * 0.5))
    bw = max(0.0, float(border_width))
    hx = w * 0.5
    hy = h * 0.5

    ft_r, ft_g, ft_b, ft_a = fill_top
    fb_r, fb_g, fb_b, fb_a = fill_bottom
    br_r, br_g, br_b, br_a = border_color
    hl_r, hl_g, hl_b, hl_a = top_highlight
    ba_norm = br_a / 255.0
    ha_norm = hl_a / 255.0

    buf = bytearray(w * h * 4)
    hm1 = max(1.0, float(h - 1))

    # 預先計算每一列線性漸層顏色
    for y in range(h):
        t = y / hm1
        fr = ft_r + (fb_r - ft_r) * t
        fg = ft_g + (fb_g - ft_g) * t
        fb = ft_b + (fb_b - ft_b) * t
        fa = ft_a + (fb_a - ft_a) * t

        # 頂部細緻液態反光帶（僅最上方 2px）
        is_top_line = (y == 0 or y == 1)
        row_off = y * w * 4
        ay = abs((y + 0.5) - hy) - (hy - r)

        # 快速路徑：中間非圓角列（僅左右邊緣需計算邊框）
        if ay <= 0.0:
            fill_a_i = max(0, min(255, int(round(fa))))
            fr_i = max(0, min(255, int(round(fr))))
            fg_i = max(0, min(255, int(round(fg))))
            fb_i = max(0, min(255, int(round(fb))))

            # 先快速填滿整列內部
            bw_int = max(0, int(math.ceil(bw)))
            inner_l = min(w, bw_int)
            inner_r = max(inner_l, w - bw_int)
            if inner_r > inner_l:
                px_bytes = bytes((fr_i, fg_i, fb_i, fill_a_i))
                buf[row_off + inner_l * 4:row_off + inner_r * 4] = px_bytes * (inner_r - inner_l)

            # 左右邊緣反鋸齒邊框
            for x in list(range(0, inner_l)) + list(range(inner_r, w)):
                ax = abs((x + 0.5) - hx) - (hx - r)
                d = max(ax, ay) - r
                cov = max(0.0, min(1.0, 0.5 - d))
                fill_cov = max(0.0, min(1.0, 0.5 - (d + bw)))
                b_edge = max(0.0, cov - fill_cov)
                # 混合 fill 與 border
                fa_eff = (fa / 255.0) * fill_cov
                ba_eff = ba_norm * b_edge
                out_a = fa_eff + ba_eff * (1.0 - fa_eff)
                if out_a <= 1e-4:
                    continue
                or_ = (fr * fa_eff + br_r * ba_eff * (1.0 - fa_eff)) / out_a
                og_ = (fg * fa_eff + br_g * ba_eff * (1.0 - fa_eff)) / out_a
                ob_ = (fb * fa_eff + br_b * ba_eff * (1.0 - fa_eff)) / out_a
                p = row_off + x * 4
                buf[p] = max(0, min(255, int(round(or_))))
                buf[p + 1] = max(0, min(255, int(round(og_))))
                buf[p + 2] = max(0, min(255, int(round(ob_))))
                buf[p + 3] = max(0, min(255, int(round(out_a * 255.0))))
            continue

        # 圓角列：完整 SDF 反鋸齒 + 頂部柔光
        for x in range(w):
            ax = abs((x + 0.5) - hx) - (hx - r)
            if ax > 0.0 and ay > 0.0:
                d = math.hypot(ax, ay) - r
            else:
                d = max(ax, ay) - r
            if d > 1.0:
                continue

            cov = max(0.0, min(1.0, 0.5 - d))
            fill_cov = max(0.0, min(1.0, 0.5 - (d + bw)))
            b_edge = max(0.0, cov - fill_cov)

            # 頂部中間水平線條額外疊加柔和反光
            hl_eff = 0.0
            if is_top_line and ha_norm > 0.0 and y == 0 and ax <= 0.0:
                hl_eff = ha_norm * 0.55 * cov
            elif y == 1 and ha_norm > 0.0 and ax <= 0.0 and fill_cov > 0.2:
                hl_eff = ha_norm * 0.28 * fill_cov

            fa_eff = (fa / 255.0) * fill_cov
            ba_eff = ba_norm * b_edge
            out_a = fa_eff + ba_eff * (1.0 - fa_eff)
            if out_a <= 1e-4 and hl_eff <= 1e-4:
                continue
            base_r = (fr * fa_eff + br_r * ba_eff * (1.0 - fa_eff)) / max(1e-4, out_a)
            base_g = (fg * fa_eff + br_g * ba_eff * (1.0 - fa_eff)) / max(1e-4, out_a)
            base_b = (fb * fa_eff + br_b * ba_eff * (1.0 - fa_eff)) / max(1e-4, out_a)

            if hl_eff > 0.0:
                final_a = out_a + hl_eff * (1.0 - out_a)
                base_r = base_r * (1.0 - hl_eff) + hl_r * hl_eff
                base_g = base_g * (1.0 - hl_eff) + hl_g * hl_eff
                base_b = base_b * (1.0 - hl_eff) + hl_b * hl_eff
                out_a = final_a

            p = row_off + x * 4
            buf[p] = max(0, min(255, int(round(base_r))))
            buf[p + 1] = max(0, min(255, int(round(base_g))))
            buf[p + 2] = max(0, min(255, int(round(base_b))))
            buf[p + 3] = max(0, min(255, int(round(out_a * 255.0))))

    return _encode_rgba_png(w, h, buf)


def _build_soft_shadow_png(
    card_w: int,
    card_h: int,
    radius: float,
    spread: int = 18,
    max_alpha: int = 140,
    y_offset: int = 6,
) -> bytes:
    """產生柔滑羽化擴散陰影 PNG，讓海報卡片與主按鈕具備真實 Apple TV 空間景深。"""
    cw = max(8, int(round(card_w)))
    ch = max(8, int(round(card_h)))
    pad = max(6, int(spread))
    w = cw + pad * 2
    h = ch + pad * 2
    r = max(0.0, min(float(radius), cw * 0.5, ch * 0.5))
    hx = cw * 0.5
    hy = ch * 0.5
    cx0 = w * 0.5
    cy0 = h * 0.5 + y_offset * 0.25
    sigma = max(3.5, pad * 0.52)
    inv_2s2 = 1.0 / (2.0 * sigma * sigma)
    buf = bytearray(w * h * 4)

    for y in range(h):
        ay = abs((y + 0.5) - cy0) - (hy - r)
        row_off = y * w * 4
        for x in range(w):
            ax = abs((x + 0.5) - cx0) - (hx - r)
            if ax > 0.0 and ay > 0.0:
                d = math.hypot(ax, ay) - r
            else:
                d = max(ax, ay) - r
            if d > pad:
                continue
            if d <= -1.0:
                a = max_alpha
            else:
                dist = max(0.0, d)
                # 高斯衰減並於外緣平滑收斂至 0，絕不產生方形切邊
                edge_fade = max(0.0, 1.0 - dist / pad)
                a = int(round(max_alpha * math.exp(-(dist * dist) * inv_2s2) * (edge_fade ** 0.7)))
            if a <= 0:
                continue
            p = row_off + x * 4
            buf[p] = 2
            buf[p + 1] = 4
            buf[p + 2] = 9
            buf[p + 3] = min(255, a)

    return _encode_rgba_png(w, h, buf)


def _build_poster_card_png(
    width: int,
    height: int,
    radius: float,
    top_hex: str,
    bot_hex: str,
    accent_hex: str,
    bright_boost: float = 0.0,
    border_hex: str = "#3B4F6C",
    border_alpha: int = 85,
    border_width: float = 1.0,
) -> bytes:
    """
    繪製電影級 16:9 圓角海報卡片 RGBA PNG：
      - 細膩對角漸層底色 + 右上方柔和環境光暈 + 底部微暗景深遮罩
      - 次像素反鋸齒大圓角 + 頂部柔和玻璃高光線
    """
    w = max(16, int(round(width)))
    h = max(12, int(round(height)))
    r = max(0.0, min(float(radius), w * 0.5, h * 0.5))
    hx = w * 0.5
    hy = h * 0.5

    tr, tg, tb = _hex_to_rgb(top_hex)
    br, bg_, bb = _hex_to_rgb(bot_hex)
    ar, ag, ab = _hex_to_rgb(accent_hex)
    er, eg, eb = _hex_to_rgb(border_hex)
    ea_norm = border_alpha / 255.0

    # Hover / Selected 時微幅提亮，避免過度誇張或刺眼
    lift = max(0.0, min(28.0, bright_boost))
    tr = min(255.0, tr + lift)
    tg = min(255.0, tg + lift * 1.02)
    tb = min(255.0, tb + lift * 1.08)
    br = min(255.0, br + lift * 0.55)
    bg_ = min(255.0, bg_ + lift * 0.58)
    bb = min(255.0, bb + lift * 0.65)

    # 預先計算 x 方向的環境光權重
    gx_vals = [0.0] * w
    inv_w = 1.0 / max(1.0, float(w - 1))
    inv_h = 1.0 / max(1.0, float(h - 1))
    for x in range(w):
        dx = (x * inv_w) - 0.78
        gx_vals[x] = dx * dx

    buf = bytearray(w * h * 4)
    bw = max(0.0, float(border_width))

    for y in range(h):
        ny = y * inv_h
        dy_glow = (ny - 0.22) * 1.35
        dy2 = dy_glow * dy_glow
        ay = abs((y + 0.5) - hy) - (hy - r)
        row_off = y * w * 4
        # 底部微弱暗化漸層，強化進度條與徽章對比
        vig = 1.0 - max(0.0, (ny - 0.58) / 0.42) * 0.30
        top_sheen = max(0.0, 1.0 - ny / 0.14) * 16.0

        for x in range(w):
            ax = abs((x + 0.5) - hx) - (hx - r)
            if ax > 0.0 and ay > 0.0:
                d = math.hypot(ax, ay) - r
            else:
                d = max(ax, ay) - r
            if d > 1.0:
                continue

            nx = x * inv_w
            t = max(0.0, min(1.0, ny * 0.78 + (1.0 - nx) * 0.22))
            base_r = tr + (br - tr) * t
            base_g = tg + (bg_ - tg) * t
            base_b = tb + (bb - tb) * t

            # 右上方柔和電影感環境散射光暈
            d2 = gx_vals[x] + dy2
            if d2 < 0.75:
                glow = (1.0 - d2 / 0.75)
                glow = glow * glow * 0.28
                base_r = base_r + (ar - base_r) * glow
                base_g = base_g + (ag - base_g) * glow
                base_b = base_b + (ab - base_b) * glow

            # 右下極柔和對角緞光
            sheen = 0.0
            diag = (nx * 0.65 + ny * 0.55)
            if 0.25 < diag < 0.52:
                s_t = 1.0 - abs(diag - 0.385) / 0.135
                sheen = s_t * s_t * 9.0

            base_r = base_r * vig + top_sheen * 0.35 + sheen
            base_g = base_g * vig + top_sheen * 0.38 + sheen
            base_b = base_b * vig + top_sheen * 0.45 + sheen

            cov = max(0.0, min(1.0, 0.5 - d))
            fill_cov = max(0.0, min(1.0, 0.5 - (d + bw)))
            b_edge = max(0.0, cov - fill_cov)

            # 頂部 1px 細緻高光邊緣
            if y == 0 and ax <= 0.0:
                base_r += 24.0
                base_g += 28.0
                base_b += 36.0

            if b_edge > 0.0 and ea_norm > 0.0:
                mix_a = (b_edge * ea_norm) / max(1e-4, cov)
                base_r = base_r * (1.0 - mix_a) + er * mix_a
                base_g = base_g * (1.0 - mix_a) + eg * mix_a
                base_b = base_b * (1.0 - mix_a) + eb * mix_a

            p = row_off + x * 4
            buf[p] = max(0, min(255, int(round(base_r))))
            buf[p + 1] = max(0, min(255, int(round(base_g))))
            buf[p + 2] = max(0, min(255, int(round(base_b))))
            buf[p + 3] = max(0, min(255, int(round(cov * 255.0))))

    return _encode_rgba_png(w, h, buf)


def _build_cinematic_backdrop_png(
    target_w: int,
    target_h: int,
    preset_key: str,
    ambient_rgb: Tuple[float, float, float],
) -> Tuple[bytes, int]:
    """
    產生全螢幕 Apple TV 電影級深藍黑環境漸層底圖（無虛構圖片、無卡通山巒切邊）。
    以適中解析度產生並配合整數 zoom 鋪滿全螢幕，兼具超平滑無色帶與瞬時回應速度。
    """
    preset = WALLPAPER_PRESETS.get(preset_key, WALLPAPER_PRESETS["twilight_fjord"])
    top_rgb = _hex_to_rgb(preset.get("base_top", "#09101C"))
    bot_rgb = _hex_to_rgb(preset.get("base_bottom", "#06090F"))
    sec_rgb = _hex_to_rgb(preset.get("ambient_secondary", "#162A44"))

    zoom = max(1, int(math.ceil(max(target_w / 320.0, target_h / 180.0))))
    bw = max(96, int(math.ceil(target_w / float(zoom))))
    bh = max(54, int(math.ceil(target_h / float(zoom))))

    buf = bytearray(bw * bh * 3)
    inv_w = 1.0 / max(1.0, float(bw - 1))
    inv_h = 1.0 / max(1.0, float(bh - 1))

    # 預先計算 x 方向的兩組環境聚光距離平方（主光偏右上，副光偏中下微暈）
    gx1 = [((x * inv_w - 0.76) * 1.15) ** 2 for x in range(bw)]
    gx2 = [((x * inv_w - 0.50) * 1.05) ** 2 for x in range(bw)]
    scrim_x = [max(0.0, min(1.0, 1.0 - (x * inv_w) / 0.58)) for x in range(bw)]

    ar, ag, ab = ambient_rgb
    sr, sg, sb = sec_rgb
    tr, tg, tb = top_rgb
    br, bg_, bb = bot_rgb

    for y in range(bh):
        ny = y * inv_h
        # 基礎縱向電影暗藍漸層
        bt = min(1.0, ny ** 0.92)
        base_r = tr + (br - tr) * bt
        base_g = tg + (bg_ - tg) * bt
        base_b = tb + (bb - tb) * bt

        # 底部與頂部極輕微遮罩（保證導覽列與播放清單文字絕對清晰）
        top_dark = 1.0 - max(0.0, 1.0 - ny / 0.16) * 0.28
        bot_scrim = max(0.0, (ny - 0.52) / 0.48)
        bot_dark = 1.0 - (bot_scrim ** 1.35) * 0.58

        dy1 = ((ny - 0.28) * 1.35) ** 2
        dy2 = ((ny - 0.50) * 1.45) ** 2
        row_off = y * bw * 3

        for x in range(bw):
            r = base_r
            g = base_g
            b = base_b

            # 主環境光暈（右上電影聚光，低調且富景深）
            d1 = gx1[x] + dy1
            if d1 < 0.85:
                w1 = (1.0 - d1 / 0.85)
                w1 = w1 * w1 * 0.72
                r = r + (ar - r) * w1
                g = g + (ag - g) * w1
                b = b + (ab - b) * w1

            # 副柔和層次暈光
            d2 = gx2[x] + dy2
            if d2 < 0.95:
                w2 = (1.0 - d2 / 0.95)
                w2 = w2 * w2 * 0.28
                r = r + (sr - r) * w2
                g = g + (sg - g) * w2
                b = b + (sb - b) * w2

            # 左側 Hero 文字區電影漸層壓暗遮罩
            left_darken = 1.0 - (scrim_x[x] ** 1.55) * 0.46
            mul = top_dark * bot_dark * left_darken
            r = r * mul
            g = g * mul
            b = b * mul

            # 避免暗處死黑塊，保留細膩深海藍黑微底
            p = row_off + x * 3
            buf[p] = max(4, min(255, int(round(r))))
            buf[p + 1] = max(6, min(255, int(round(g))))
            buf[p + 2] = max(11, min(255, int(round(b))))

    return _encode_rgb_png(bw, bh, buf), zoom


def _build_cover_backdrop_photo(cover_path: Path, target_w: int, target_h: int, preset_key: str) -> Optional[tk.PhotoImage]:
    """若清單具有真實本地封面圖片且環境支援 Pillow，將其適度放大模糊、壓暗並疊加電影漸層遮罩。"""
    if not _HAS_PIL or _PILImage is None:
        return None
    try:
        img = _PILImage.open(cover_path).convert("RGB")
        iw, ih = img.size
        scale = max(target_w / max(1.0, iw), target_h / max(1.0, ih)) * 1.08
        nw, nh = max(target_w, int(round(iw * scale))), max(target_h, int(round(ih * scale)))
        img = img.resize((nw, nh), _PILImage.Resampling.LANCZOS)
        left = max(0, (nw - target_w) // 2)
        top = max(0, (nh - target_h) // 2)
        img = img.crop((left, top, left + target_w, top + target_h))
        img = img.filter(_PILImageFilter.GaussianBlur(radius=20))

        # 疊加方向性深藍黑電影漸層遮罩（左側與底部深暗、右上微透）
        preset = WALLPAPER_PRESETS.get(preset_key, WALLPAPER_PRESETS["twilight_fjord"])
        br, bg_, bb = _hex_to_rgb(preset.get("base_bottom", "#06090F"))
        overlay = _PILImage.new("RGBA", (target_w, target_h), (br, bg_, bb, 0))
        draw = _PILImageDraw.Draw(overlay)
        for y in range(target_h):
            ny = y / max(1.0, target_h - 1)
            bot_a = max(0.0, (ny - 0.35) / 0.65) ** 1.2 * 225.0
            top_a = max(0.0, 1.0 - ny / 0.18) * 145.0
            alpha = int(min(248.0, max(115.0, max(bot_a, top_a))))
            draw.line([(0, y), (target_w, y)], fill=(br, bg_, bb, alpha))
        left_w = int(target_w * 0.62)
        for x in range(left_w):
            nx = x / max(1.0, left_w)
            la = int((1.0 - nx) ** 1.4 * 175.0)
            draw.line([(x, 0), (x, target_h)], fill=(br, bg_, bb, la))

        composed = _PILImage.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        return _PILImageTk.PhotoImage(composed)
    except Exception:
        return None


def _build_cover_card_photo(
    cover_path: Path,
    card_w: int,
    card_h: int,
    radius: float,
    bright_boost: float = 0.0,
    border_hex: str = "#F2F5FA",
    border_alpha: int = 0,
    border_width: float = 1.6,
) -> Optional[tk.PhotoImage]:
    """若清單具有真實本地封面圖片且支援 Pillow，產生滿版填滿並具備抗鋸齒大圓角的卡片封面。"""
    if not _HAS_PIL or _PILImage is None:
        return None
    try:
        img = _PILImage.open(cover_path).convert("RGBA")
        iw, ih = img.size
        scale = max(card_w / max(1.0, iw), card_h / max(1.0, ih))
        nw, nh = max(card_w, int(round(iw * scale))), max(card_h, int(round(ih * scale)))
        img = img.resize((nw, nh), _PILImage.Resampling.LANCZOS)
        left = max(0, (nw - card_w) // 2)
        top = max(0, (nh - card_h) // 2)
        img = img.crop((left, top, left + card_w, top + card_h))

        # 底部微暗確保徽章與進度條清楚
        scrim = _PILImage.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
        sd = _PILImageDraw.Draw(scrim)
        for y in range(int(card_h * 0.55), card_h):
            t = (y - card_h * 0.55) / max(1.0, card_h * 0.45)
            sd.line([(0, y), (card_w, y)], fill=(6, 9, 15, int(t * 115)))
        img = _PILImage.alpha_composite(img, scrim)

        if bright_boost > 0.5:
            white_tint = _PILImage.new("RGBA", (card_w, card_h), (255, 255, 255, int(min(30, bright_boost))))
            img = _PILImage.alpha_composite(img, white_tint)

        # 2× 超採樣圓角遮罩，確保邊緣極度銳利滑順
        ss = 2
        mask = _PILImage.new("L", (card_w * ss, card_h * ss), 0)
        md = _PILImageDraw.Draw(mask)
        md.rounded_rectangle([0, 0, card_w * ss - 1, card_h * ss - 1], radius=radius * ss, fill=255)
        mask = mask.resize((card_w, card_h), _PILImage.Resampling.LANCZOS)
        img.putalpha(mask)

        if border_alpha > 0 and border_width > 0:
            br, bg_, bb = _hex_to_rgb(border_hex)
            b_layer = _PILImage.new("RGBA", (card_w * ss, card_h * ss), (0, 0, 0, 0))
            bd = _PILImageDraw.Draw(b_layer)
            bd.rounded_rectangle(
                [ss, ss, card_w * ss - ss - 1, card_h * ss - ss - 1],
                radius=radius * ss,
                outline=(br, bg_, bb, border_alpha),
                width=max(1, int(round(border_width * ss))),
            )
            b_layer = b_layer.resize((card_w, card_h), _PILImage.Resampling.LANCZOS)
            img = _PILImage.alpha_composite(img, b_layer)

        return _PILImageTk.PhotoImage(img)
    except Exception:
        return None


def draw_vector_icon(
    canvas: tk.Canvas,
    name: str,
    cx: float,
    cy: float,
    size: float,
    color: str,
    tags: Tuple[str, ...] = (),
) -> None:
    """繪製簡潔俐落的 Apple SF Symbols 風格向量圖示，取代容易跑位破圖的系統 Emoji。"""
    s = size * 0.5
    lw = max(1.3, size * 0.115)

    if name == "play":
        # 視覺置中的實心圓潤播放三角形
        pts = [cx - s * 0.62, cy - s * 0.80, cx - s * 0.62, cy + s * 0.80, cx + s * 0.86, cy]
        canvas.create_polygon(pts, fill=color, outline=color, width=1.0, joinstyle="round", tags=tags)
    elif name == "loading":
        canvas.create_oval(cx - s * 0.72, cy - s * 0.72, cx + s * 0.72, cy + s * 0.72, outline=color, width=lw, tags=tags)
        canvas.create_arc(
            cx - s * 0.72, cy - s * 0.72, cx + s * 0.72, cy + s * 0.72,
            start=40, extent=90, style="arc", outline="#090D14", width=lw + 0.6, tags=tags,
        )
    elif name == "folder":
        pts = [
            cx - s * 0.90, cy - s * 0.52,
            cx - s * 0.25, cy - s * 0.52,
            cx - s * 0.05, cy - s * 0.26,
            cx + s * 0.90, cy - s * 0.26,
            cx + s * 0.90, cy + s * 0.64,
            cx - s * 0.90, cy + s * 0.64,
        ]
        canvas.create_polygon(pts, fill="", outline=color, width=lw, joinstyle="round", tags=tags)
    elif name == "refresh":
        canvas.create_arc(
            cx - s * 0.75, cy - s * 0.75, cx + s * 0.75, cy + s * 0.75,
            start=48, extent=275, style="arc", outline=color, width=lw, tags=tags,
        )
        canvas.create_line(cx + s * 0.40, cy - s * 0.92, cx + s * 0.56, cy - s * 0.50, fill=color, width=lw, capstyle="round", tags=tags)
        canvas.create_line(cx + s * 0.88, cy - s * 0.54, cx + s * 0.56, cy - s * 0.50, fill=color, width=lw, capstyle="round", tags=tags)
    elif name == "search":
        r = s * 0.56
        ox, oy = cx - s * 0.14, cy - s * 0.14
        canvas.create_oval(ox - r, oy - r, ox + r, oy + r, outline=color, width=lw, tags=tags)
        canvas.create_line(ox + r * 0.72, oy + r * 0.72, cx + s * 0.78, cy + s * 0.78, fill=color, width=lw * 1.1, capstyle="round", tags=tags)
    elif name == "edit":
        canvas.create_line(cx - s * 0.62, cy + s * 0.62, cx + s * 0.54, cy - s * 0.54, fill=color, width=lw * 1.15, capstyle="round", tags=tags)
        canvas.create_line(cx - s * 0.72, cy + s * 0.72, cx - s * 0.42, cy + s * 0.66, fill=color, width=lw, capstyle="round", tags=tags)
        canvas.create_line(cx + s * 0.44, cy - s * 0.64, cx + s * 0.68, cy - s * 0.40, fill=color, width=lw, capstyle="round", tags=tags)
    elif name == "reset":
        canvas.create_arc(
            cx - s * 0.72, cy - s * 0.72, cx + s * 0.72, cy + s * 0.72,
            start=130, extent=-270, style="arc", outline=color, width=lw, tags=tags,
        )
        canvas.create_line(cx - s * 0.68, cy - s * 0.80, cx - s * 0.62, cy - s * 0.36, fill=color, width=lw, capstyle="round", tags=tags)
        canvas.create_line(cx - s * 0.22, cy - s * 0.52, cx - s * 0.62, cy - s * 0.36, fill=color, width=lw, capstyle="round", tags=tags)
    elif name == "sliders":
        for dy, knob_x in ((-0.50, -0.25), (0.0, 0.30), (0.50, -0.05)):
            yy = cy + s * dy
            canvas.create_line(cx - s * 0.85, yy, cx + s * 0.85, yy, fill=color, width=lw, capstyle="round", tags=tags)
            kx = cx + s * knob_x
            kr = max(2.2, s * 0.24)
            canvas.create_oval(kx - kr, yy - kr, kx + kr, yy + kr, fill=color, outline=color, width=0.5, tags=tags)
    elif name == "key":
        kr = s * 0.40
        kx = cx - s * 0.42
        canvas.create_oval(kx - kr, cy - kr, kx + kr, cy + kr, outline=color, width=lw, tags=tags)
        canvas.create_line(kx + kr, cy, cx + s * 0.84, cy, fill=color, width=lw, capstyle="round", tags=tags)
        canvas.create_line(cx + s * 0.46, cy, cx + s * 0.46, cy + s * 0.36, fill=color, width=lw, capstyle="round", tags=tags)
        canvas.create_line(cx + s * 0.78, cy, cx + s * 0.78, cy + s * 0.28, fill=color, width=lw, capstyle="round", tags=tags)
    elif name == "tv":
        draw_rounded_rect(canvas, cx - s * 0.88, cy - s * 0.60, cx + s * 0.88, cy + s * 0.42, 2.5, fill="", outline=color, width=lw, tags=tags)
        canvas.create_line(cx - s * 0.38, cy + s * 0.72, cx + s * 0.38, cy + s * 0.72, fill=color, width=lw, capstyle="round", tags=tags)
    elif name == "unique_random":
        draw_rounded_rect(canvas, cx - s * 0.76, cy - s * 0.76, cx + s * 0.76, cy + s * 0.76, 3.0, fill="", outline=color, width=lw, tags=tags)
        dr = max(1.1, s * 0.14)
        for dx, dy in ((-0.34, -0.34), (0.34, -0.34), (0.0, 0.0), (-0.34, 0.34), (0.34, 0.34)):
            canvas.create_oval(cx + s * dx - dr, cy + s * dy - dr, cx + s * dx + dr, cy + s * dy + dr, fill=color, outline="", tags=tags)
    elif name == "full_random":
        canvas.create_line(cx - s * 0.80, cy - s * 0.44, cx - s * 0.16, cy - s * 0.44, cx + s * 0.24, cy + s * 0.44, cx + s * 0.80, cy + s * 0.44, fill=color, width=lw, capstyle="round", joinstyle="round", tags=tags)
        canvas.create_line(cx - s * 0.80, cy + s * 0.44, cx - s * 0.16, cy + s * 0.44, cx + s * 0.24, cy - s * 0.44, cx + s * 0.80, cy - s * 0.44, fill=color, width=lw, capstyle="round", joinstyle="round", tags=tags)
        canvas.create_line(cx + s * 0.56, cy - s * 0.68, cx + s * 0.84, cy - s * 0.44, cx + s * 0.56, cy - s * 0.20, fill=color, width=lw, capstyle="round", joinstyle="round", tags=tags)
        canvas.create_line(cx + s * 0.56, cy + s * 0.20, cx + s * 0.84, cy + s * 0.44, cx + s * 0.56, cy + s * 0.68, fill=color, width=lw, capstyle="round", joinstyle="round", tags=tags)
    elif name == "sequential":
        pts = [cx - s * 0.72, cy - s * 0.56, cx - s * 0.72, cy + s * 0.56, cx - s * 0.04, cy]
        canvas.create_polygon(pts, fill=color, outline=color, width=0.5, joinstyle="round", tags=tags)
        canvas.create_line(cx + s * 0.20, cy - s * 0.42, cx + s * 0.86, cy - s * 0.42, fill=color, width=lw, capstyle="round", tags=tags)
        canvas.create_line(cx + s * 0.20, cy, cx + s * 0.86, cy, fill=color, width=lw, capstyle="round", tags=tags)
        canvas.create_line(cx + s * 0.20, cy + s * 0.42, cx + s * 0.86, cy + s * 0.42, fill=color, width=lw, capstyle="round", tags=tags)
    elif name == "plus":
        canvas.create_line(cx - s * 0.82, cy, cx + s * 0.82, cy, fill=color, width=max(2.0, size * 0.09), capstyle="round", tags=tags)
        canvas.create_line(cx, cy - s * 0.82, cx, cy + s * 0.82, fill=color, width=max(2.0, size * 0.09), capstyle="round", tags=tags)
    elif name == "check":
        canvas.create_line(
            cx - s * 0.70, cy + s * 0.02, cx - s * 0.16, cy + s * 0.56, cx + s * 0.78, cy - s * 0.52,
            fill=color, width=max(1.4, lw * 1.1), capstyle="round", joinstyle="round", tags=tags,
        )
    elif name == "chevron_left":
        canvas.create_line(
            cx + s * 0.28, cy - s * 0.68, cx - s * 0.36, cy, cx + s * 0.28, cy + s * 0.68,
            fill=color, width=max(1.6, lw * 1.1), capstyle="round", joinstyle="round", tags=tags,
        )
    elif name == "chevron_right":
        canvas.create_line(
            cx - s * 0.28, cy - s * 0.68, cx + s * 0.36, cy, cx - s * 0.28, cy + s * 0.68,
            fill=color, width=max(1.6, lw * 1.1), capstyle="round", joinstyle="round", tags=tags,
        )


def draw_liquid_glass_panel(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    r: float,
    preset_key: str,
    canvas_h: float,
    border_color: str = "#556884",
    border_width: float = 1.0,
    top_highlight: str = "#93A9C8",
    smoke_top: float = 0.36,
    smoke_bottom: float = 0.74,
    tint_lift: float = 16.0,
    with_shadow: bool = True,
    tags: Tuple[str, ...] = (),
) -> None:
    """保留相容繪製介面（改為俐落深藍黑半透明電影風格備援繪製）。"""
    r = max(0.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if with_shadow:
        draw_rounded_rect(
            canvas, x1 - 1, y1 + 3, x2 + 1, y2 + 5, r + 1,
            fill="#04060B", outline="", width=0, tags=tags,
        )
    draw_rounded_rect(
        canvas, x1, y1, x2, y2, r,
        fill=THEME["surface_alt"], outline=border_color, width=border_width, tags=tags,
    )
    if top_highlight and (x2 - x1) > (2 * r + 8):
        canvas.create_line(
            x1 + r, y1 + 1, x2 - r, y1 + 1,
            fill=top_highlight, width=1, tags=tags,
        )


def draw_wallpaper_background(canvas: tk.Canvas, w: int, h: int, preset_key: str) -> None:
    """保留相容背景介面（改為極簡深藍黑電影漸層，無多餘山巒剪影與硬切邊）。"""
    preset = WALLPAPER_PRESETS.get(preset_key, WALLPAPER_PRESETS["twilight_fjord"])
    top_rgb = _hex_to_rgb(preset.get("base_top", "#09101C"))
    bot_rgb = _hex_to_rgb(preset.get("base_bottom", "#06090F"))
    step = 4
    for y in range(0, h, step):
        c = _lerp_rgb(top_rgb, bot_rgb, y / max(1.0, float(h)))
        canvas.create_rectangle(0, y, w, min(h, y + step), fill=_rgb_to_hex(*c), outline="", width=0, tags=("bg",))


def apply_dark_titlebar(window: tk.Misc) -> None:
    """在 Windows 10/11 上啟用原生深色標題列，讓視窗外觀與 Apple TV 暗色液態玻璃一體成型。"""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        if not hwnd:
            hwnd = window.winfo_id()
        value = ctypes.c_int(1)
        # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 20H1+ / Win11)，19 為舊版 Win10 備援
        for attr in (20, 19):
            res = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)
            )
            if res == 0:
                break
    except Exception:
        pass


def add_liquid_glass_highlight(parent: tk.Misc) -> tk.Frame:
    """在視窗或玻璃面板頂部加入 1px 細緻液態玻璃微光邊緣（零多餘裝飾）。"""
    bar = tk.Frame(parent, bg=THEME["glass_highlight"], height=1)
    bar.pack(fill="x", side="top")
    return bar


def bind_button_hover(btn: tk.Button, normal_bg: str, hover_bg: str) -> None:
    """為磨砂玻璃按鈕加上順滑的焦點懸浮高亮回饋。"""
    def _on_enter(_event: Any) -> None:
        if str(btn.cget("state")) != "disabled":
            btn.configure(bg=hover_bg)

    def _on_leave(_event: Any) -> None:
        btn.configure(bg=normal_bg)

    btn.bind("<Enter>", _on_enter, add="+")
    btn.bind("<Leave>", _on_leave, add="+")


def create_tv_button(
    parent: tk.Misc,
    text: str,
    command: Callable[[], Any],
    variant: str = "tonal",
    padx: int = 16,
    pady: int = 8,
    font_size: int = 10,
    bold: bool = False,
) -> tk.Button:
    """
    建立統一 Apple TV Liquid Glass 風格的高對比扁平按鈕。
    variant: 'primary'（純白主焦點）、'tonal'（磨砂煙燻玻璃）、'accent'（冰藍）、
             'success'（翠綠）、'warning'（琥珀字深玻璃）、'danger'（紅字深玻璃）、'danger_solid'（實心紅）
    """
    styles = {
        "primary": (THEME["cta_bg"], THEME["cta_fg"], THEME["cta_hover"], THEME["cta_fg"]),
        "tonal": (THEME["surface_alt"], THEME["text"], THEME["surface_hover"], THEME["text"]),
        "accent": ("#2C4B78", "#FFFFFF", "#3B629B", "#FFFFFF"),
        "success": ("#1D5C3B", "#FFFFFF", "#25754B", "#FFFFFF"),
        "warning": (THEME["surface_alt"], THEME["warning"], THEME["surface_hover"], THEME["warning"]),
        "danger": (THEME["surface_alt"], THEME["danger"], "#3E232B", THEME["danger"]),
        "danger_solid": (THEME["danger_solid"], "#FFFFFF", "#F15B60", "#FFFFFF"),
    }
    bg, fg, hover_bg, active_fg = styles.get(variant, styles["tonal"])
    weight = "bold" if (bold or variant in ("primary", "accent", "danger_solid")) else "normal"
    border_col = THEME["focus_ring"] if variant == "primary" else THEME["border"]
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover_bg,
        activeforeground=active_fg,
        disabledforeground=THEME["text_subtle"],
        relief="flat",
        bd=0,
        highlightbackground=border_col,
        highlightthickness=1,
        padx=padx,
        pady=pady,
        font=(FONT_FAMILY, font_size, weight),
        cursor="hand2",
    )
    bind_button_hover(btn, bg, hover_bg)
    return btn


class _CanvasButtonProxy:
    """相容原生按鈕介面的代理物件，讓背景讀取函式無須改動即可同步更新 Canvas 主按鈕狀態。"""

    def __init__(self, on_update: Callable[[], None], text: str = "▶  開始電視模式播放") -> None:
        self._on_update = on_update
        self.state = "normal"
        self.text = text

    def config(self, **kwargs: Any) -> None:
        if "state" in kwargs:
            self.state = str(kwargs["state"])
        if "text" in kwargs:
            self.text = str(kwargs["text"])
        self._on_update()

    configure = config


# =============================================================================
# 2. 集數標題解析與異常檢查模組
# =============================================================================

CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "兩": 2, "两": 2,
    "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
CN_UNITS = {"十": 10, "百": 100, "千": 1000}

# 常見非正片關鍵字（OP/ED、花絮、預告、番外、總集篇等）
NON_MAIN_KEYWORDS = [
    "OP", "ED", "片頭", "片头", "片尾", "預告", "预告", "花絮",
    "番外", "總集篇", "总集篇", "PV", "CM", "彩蛋", "簡介", "简介",
    "說明", "说明", "宣傳", "宣传", "特典", "OVA", "OAD", "劇場版", "剧场版",
]

# 特別篇關鍵字（烏龍派出所常有含集數編號的一小時特別篇，單獨標記提醒）
SPECIAL_KEYWORDS = ["特別篇", "特别篇", "SP", "一小時", "1小時", "一小时", "1小时"]


def chinese_to_int(cn_str: str) -> Optional[int]:
    """將中文數字（如 '一百二十三'、'十五'）轉換為整數。"""
    if not cn_str:
        return None
    total = 0
    current = 0
    for ch in cn_str:
        if ch in CN_DIGITS:
            current = CN_DIGITS[ch]
        elif ch in CN_UNITS:
            unit = CN_UNITS[ch]
            if current == 0 and unit == 10 and total == 0:
                current = 1
            total += current * unit
            current = 0
        else:
            return None
    total += current
    return total if total > 0 else None


def parse_episode_info(title: str) -> Dict[str, Any]:
    """
    從分集標題解析集數、是否兩集合一、是否為非正片項目。
    回傳字典：
      - ep_start: Optional[int]  起始集數
      - ep_end: Optional[int]    結束集數（若為單集則與 ep_start 相同）
      - is_combined: bool        是否為兩集（或多集）合一
      - is_non_main: bool        是否疑似非正片（或無法識別集數）
      - note: str                備註原因
    """
    raw_title = (title or "").strip()
    upper_title = raw_title.upper()

    # 先清理容易干擾集數判讀的雜訊（解析度、幀率、編碼、西元年份日期）
    cleaned = re.sub(r"\b(?:480|720|1080|1440|2160)[pP]\b", " ", raw_title)
    cleaned = re.sub(r"\b(?:4K|8K|60FPS|30FPS|HEVC|H264|H265|AV1|AAC|MP4)\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?:19\d{2}|20\d{2})[-/\.年]\d{1,2}(?:[-/\.月]\d{1,2}日?)?", " ", cleaned)
    cleaned = re.sub(r"(?:19\d{2}|20\d{2})年", " ", cleaned)

    ep_start: Optional[int] = None
    ep_end: Optional[int] = None
    is_combined = False
    notes: List[str] = []

    # 1. 檢查「兩集合一 / 多集合一」模式，如：第12-13集、012~013、第12、13話、EP12+13
    combined_patterns = [
        r"第\s*0*(\d{1,4})\s*[-~～至到、&+]\s*第?\s*0*(\d{1,4})\s*[集話话回期]",
        r"(?:EP|Ep|ep|E)\s*0*(\d{1,4})\s*[-~～至到、&+]\s*(?:EP|Ep|ep|E)?\s*0*(\d{1,4})\b",
        r"^\s*[\[\(【（]?\s*0*(\d{1,4})\s*[-~～、&+]\s*0*(\d{1,4})\s*[\(\[【（\]\)】）\s\._-]",
        r"[\[\(【（]\s*0*(\d{1,4})\s*[-~～、&+]\s*0*(\d{1,4})\s*[\]\)】）]",
        r"\b0*(\d{1,3})\s*[-~～]\s*0*(\d{1,3})\s*[集話话回]",
    ]
    for pat in combined_patterns:
        m = re.search(pat, cleaned)
        if m:
            s_num, e_num = int(m.group(1)), int(m.group(2))
            # 確保結束集數大於起始集數，且跨度合理（避免誤抓年份或亂碼）
            if 0 < s_num < e_num and (e_num - s_num) <= 5:
                ep_start, ep_end = s_num, e_num
                is_combined = True
                notes.append(f"多集合一 ({s_num}-{e_num})")
                break

    # 2. 若非合併集，依優先順序檢查單集編號
    if ep_start is None:
        single_patterns = [
            r"第\s*0*(\d{1,4})\s*[集話话回期]",
            r"(?:EP|Ep|ep)\s*0*(\d{1,4})\b",
            r"\bE0*(\d{1,4})\b",
            r"0*(\d{1,4})\s*[集話话回]",
            r"^\s*[\[\(【（]?\s*0*(\d{1,4})\s*[\(\[【（\]\)】）\.\s、_-]+",
            r"^\s*0*(\d{1,4})\s*$",
            r"[\[\(【（]\s*0*(\d{1,4})\s*[\]\)】）]",
            r"^[Pp]0*(\d{1,4})\b",
        ]
        for pat in single_patterns:
            m = re.search(pat, cleaned)
            if m:
                num = int(m.group(1))
                # 排除明顯是西元年份的數字（如 1996、2004）
                if 1 <= num <= 1500:
                    ep_start = num
                    ep_end = num
                    break

    # 3. 嘗試解析中文數字集數（如「第十二集」）
    if ep_start is None:
        m_cn = re.search(r"第\s*([一二三四五六七八九十百千兩两零〇]+)\s*[集話话回期]", cleaned)
        if m_cn:
            val = chinese_to_int(m_cn.group(1))
            if val is not None and 1 <= val <= 1500:
                ep_start = val
                ep_end = val

    # 3.5 B站 yt-dlp 多P標題可能帶有「主標題 p01 201 (分集名)」，從 pXX 後段重抓真正集數
    if ep_start is None:
        m_part = re.search(r"(?:^|\s)[Pp]0*\d{1,4}\s+(.+)$", cleaned)
        if m_part:
            part_sub = m_part.group(1).strip()
            for pat in combined_patterns:
                m = re.search(pat, part_sub)
                if m:
                    s_num, e_num = int(m.group(1)), int(m.group(2))
                    if 0 < s_num < e_num and (e_num - s_num) <= 5:
                        ep_start, ep_end = s_num, e_num
                        is_combined = True
                        notes.append(f"多集合一 ({s_num}-{e_num})")
                        break
            if ep_start is None:
                for pat in single_patterns:
                    m = re.search(pat, part_sub)
                    if m:
                        num = int(m.group(1))
                        if 1 <= num <= 1500:
                            ep_start = num
                            ep_end = num
                            break

    # 4. 檢查是否命中非正片或特別篇關鍵字
    matched_non_main = []
    for kw in NON_MAIN_KEYWORDS:
        # 英文短詞如 OP / ED / PV / CM / OVA 需要邊界判斷，避免誤傷英文單字
        if kw.isascii():
            if re.search(rf"(?<![A-Z0-9]){re.escape(kw)}(?![A-Z0-9])", upper_title):
                matched_non_main.append(kw)
        else:
            if kw in raw_title:
                matched_non_main.append(kw)

    matched_special = []
    for kw in SPECIAL_KEYWORDS:
        if kw.isascii():
            if re.search(rf"(?<![A-Z0-9]){re.escape(kw)}(?![A-Z0-9])", upper_title):
                matched_special.append(kw)
        else:
            if kw in raw_title:
                matched_special.append(kw)

    is_non_main = False
    if matched_non_main:
        is_non_main = True
        notes.append(f"含非正片關鍵字: {', '.join(matched_non_main)}")
    if ep_start is None:
        is_non_main = True
        notes.append("標題無法識別集數")
    elif matched_special:
        notes.append(f"含特別篇標記: {', '.join(matched_special)}")

    return {
        "ep_start": ep_start,
        "ep_end": ep_end,
        "is_combined": is_combined,
        "is_non_main": is_non_main,
        "note": "；".join(notes),
    }


def format_missing_ranges(missing_nums: List[int]) -> List[str]:
    """將缺集數字清單整理為易讀區間，例如 [5, 6, 7, 12] -> ['5~7', '12']。"""
    if not missing_nums:
        return []
    nums = sorted(set(missing_nums))
    ranges: List[str] = []
    start = prev = nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
        else:
            ranges.append(f"{start}" if start == prev else f"{start}~{prev}")
            start = prev = n
    ranges.append(f"{start}" if start == prev else f"{start}~{prev}")
    return ranges


def analyze_playlist_anomalies(episodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    檢查清單中的缺集、重複、兩集合一、非正片項目。
    """
    covered_counts: Dict[int, List[Dict[str, Any]]] = {}
    combined_items: List[Dict[str, Any]] = []
    non_main_items: List[Dict[str, Any]] = []

    for ep in episodes:
        ep_start = ep.get("ep_start")
        ep_end = ep.get("ep_end")
        is_combined = bool(ep.get("is_combined"))
        is_non_main = bool(ep.get("is_non_main"))

        if is_combined:
            combined_items.append(ep)
        if is_non_main:
            non_main_items.append(ep)

        if isinstance(ep_start, int):
            end_val = ep_end if isinstance(ep_end, int) and ep_end >= ep_start else ep_start
            for num in range(ep_start, end_val + 1):
                covered_counts.setdefault(num, []).append(ep)

    if covered_counts:
        min_ep = min(covered_counts.keys())
        max_ep = max(covered_counts.keys())
        expected_start = 1 if min_ep <= 10 else min_ep
        missing_nums = [n for n in range(expected_start, max_ep + 1) if n not in covered_counts]
    else:
        min_ep, max_ep = 0, 0
        missing_nums = []

    duplicates: Dict[int, List[Dict[str, Any]]] = {
        num: items for num, items in sorted(covered_counts.items()) if len(items) > 1
    }

    has_anomalies = bool(missing_nums or duplicates or combined_items or non_main_items)
    return {
        "min_ep": min_ep,
        "max_ep": max_ep,
        "missing_nums": missing_nums,
        "missing_ranges": format_missing_ranges(missing_nums),
        "duplicates": duplicates,
        "combined_items": combined_items,
        "non_main_items": non_main_items,
        "has_anomalies": has_anomalies,
    }


# =============================================================================
# 3. yt-dlp 清單讀取模組（僅讀取中繼資料，不下載影片）
# =============================================================================

def extract_urls_from_text(text: str) -> List[str]:
    """
    從使用者貼上的文字中提取所有網址（可自動過濾 B站手機分享附帶的中文標題）。
    """
    found = re.findall(r"https?://[^\s<>\"'\]）】]+", text or "")
    cleaned: List[str] = []
    seen = set()
    for u in found:
        # 去除結尾可能黏到的標點符號
        u = u.rstrip(".,;，。；！？!?")
        if u and u not in seen:
            seen.add(u)
            cleaned.append(u)
    return cleaned


def resolve_and_normalize_url(url: str) -> str:
    """
    展開短網址（例如 b23.tv）並將行動版／區域語言版網址標準化為桌面版網址，
    提升 yt-dlp 解析分P與合集的成功率。
    """
    target = url.strip()
    parsed = urllib.parse.urlparse(target)
    host = parsed.netloc.lower()

    # 若為 b23.tv 或 bili2233.cn 短網址，先嘗試跟隨重新導向
    if any(short in host for short in ("b23.tv", "bili2233.cn")):
        try:
            req = urllib.request.Request(
                target,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                final_url = resp.geturl()
                if final_url:
                    target = final_url
        except Exception:
            # 展開失敗時維持原短網址，交由 yt-dlp 自行處理
            pass

    # 將行動版或無 www 的 bilibili.com 統一轉為 www.bilibili.com
    parsed = urllib.parse.urlparse(target)
    host = parsed.netloc.lower()
    if host in ("m.bilibili.com", "bilibili.com"):
        parsed = parsed._replace(netloc="www.bilibili.com")

    if "bilibili.com" in parsed.netloc.lower():
        # 台灣/海外 IP 常被 B站重導向至 /zh-Hant/video/BV... 或 /zh-HK/、/zh-Hans/，
        # yt-dlp 的 Bilibili 解析器不認得語言前綴，會誤退回 generic 只抓到單一集。
        clean_path = re.sub(
            r"^/(?:zh-(?:hant|hans|hk|tw|cn|sg)|en|ja)(?=/)",
            "",
            parsed.path,
            flags=re.IGNORECASE,
        )
        parsed = parsed._replace(path=clean_path or "/")

        qs = urllib.parse.parse_qs(parsed.query)
        # 移除分享追蹤參數；若為 /video/ 影片網址同時移除 p，避免只抓到單一分P
        keep_keys = {"season_id", "sid", "fid", "bvid", "aid"}
        if not clean_path.startswith("/video/"):
            keep_keys.add("p")
        new_qs = {k: v for k, v in qs.items() if k in keep_keys}
        parsed = parsed._replace(query=urllib.parse.urlencode(new_qs, doseq=True))
        target = urllib.parse.urlunparse(parsed)

    return target


def detect_platform_and_ids(
    entry: Dict[str, Any],
    fallback_url: str,
    default_page: int = 1,
) -> Tuple[str, str, int, str]:
    """
    從 yt-dlp entry 解析標準化資訊：
    回傳 (platform, video_id, page_num, canonical_url)
    """
    raw_url = entry.get("webpage_url") or entry.get("url") or fallback_url or ""
    raw_id = str(entry.get("id") or "")
    ie_key = str(entry.get("ie_key") or entry.get("extractor") or "").lower()

    # --- 判斷 Bilibili ---
    is_bili = (
        "bilibili" in ie_key
        or "bilibili.com" in raw_url.lower()
        or "b23.tv" in raw_url.lower()
        or raw_id.startswith(("BV", "av", "ep", "ss"))
    )
    if is_bili:
        # 嘗試找出 BV 號
        bv_match = re.search(r"(BV[0-9A-Za-z]{10})", raw_url) or re.search(r"(BV[0-9A-Za-z]{10})", raw_id)
        if bv_match:
            bvid = bv_match.group(1)
            # 嘗試找分P編號
            page = default_page
            p_url_match = re.search(r"[?&]p=(\d+)", raw_url)
            p_id_match = re.search(r"_p(\d+)$", raw_id)
            if p_url_match:
                page = int(p_url_match.group(1))
            elif p_id_match:
                page = int(p_id_match.group(1))
            elif isinstance(entry.get("playlist_index"), int) and entry.get("playlist_index") > 0:
                # 只有在多P情況（相同 BV 或 ID 帶 _p）才用 playlist_index 當 p
                if bvid in fallback_url or "_p" in raw_id:
                    page = int(entry["playlist_index"])
            canonical = f"https://www.bilibili.com/video/{bvid}?p={page}"
            return "bilibili", bvid, page, canonical

        # 番劇 / 劇集 ep 編號
        ep_match = re.search(r"(ep\d+)", raw_url) or re.search(r"(ep\d+)", raw_id)
        if ep_match:
            epid = ep_match.group(1)
            canonical = raw_url if raw_url.startswith("http") else f"https://www.bilibili.com/bangumi/play/{epid}"
            return "bilibili", epid, 1, canonical

        # 其他 Bilibili 格式
        vid = raw_id or hashlib.md5(raw_url.encode("utf-8")).hexdigest()[:12]
        canonical = raw_url if raw_url.startswith("http") else fallback_url
        return "bilibili", vid, default_page, canonical

    # --- 判斷 YouTube ---
    is_yt = (
        "youtube" in ie_key
        or "youtube.com" in raw_url.lower()
        or "youtu.be" in raw_url.lower()
        or (len(raw_id) == 11 and not raw_url.startswith("http"))
    )
    if is_yt:
        yt_id = ""
        if raw_id and len(raw_id) == 11 and re.match(r"^[0-9A-Za-z_-]{11}$", raw_id):
            yt_id = raw_id
        else:
            m_v = re.search(r"[?&]v=([0-9A-Za-z_-]{11})", raw_url)
            m_short = re.search(r"youtu\.be/([0-9A-Za-z_-]{11})", raw_url)
            m_shorts = re.search(r"/shorts/([0-9A-Za-z_-]{11})", raw_url)
            for m in (m_v, m_short, m_shorts):
                if m:
                    yt_id = m.group(1)
                    break
        if yt_id:
            return "youtube", yt_id, 1, f"https://www.youtube.com/watch?v={yt_id}"

    # --- 其他網址備援 ---
    vid = raw_id or hashlib.md5((raw_url or fallback_url).encode("utf-8")).hexdigest()[:12]
    return "other", vid, default_page, (raw_url if raw_url.startswith("http") else fallback_url)


def build_episode_uid(platform: str, video_id: str, page: int) -> str:
    """
    建立穩定唯一的集數記憶 ID（平台:影片ID:分P編號）。
    確保清單新增網址或重排後，既有的觀看紀錄完全不會錯亂。
    """
    prefix_map = {"bilibili": "bili", "youtube": "yt"}
    prefix = prefix_map.get(platform, "other")
    return f"{prefix}:{video_id}:p{page}"


def _flatten_ytdlp_entries(
    info: Dict[str, Any],
    source_url: str,
    out_list: List[Dict[str, Any]],
    parent_url: str = "",
) -> None:
    """遞迴展開 yt-dlp 回傳的單片、分P、合集或播放清單結構。"""
    if not info:
        return

    current_parent = info.get("webpage_url") or info.get("original_url") or parent_url or source_url
    entries = info.get("entries")

    if entries is not None:
        # entries 可能是 generator，逐一安全展開
        idx = 0
        for item in entries:
            if not item:
                continue
            idx += 1
            if item.get("entries") is not None:
                _flatten_ytdlp_entries(item, source_url, out_list, parent_url=current_parent)
            else:
                # 若為私人或已刪除影片（常見於 YouTube 清單），略過不加入播放清單
                title = str(item.get("title") or "").strip()
                if title in ("[Private video]", "[Deleted video]", "[Unavailable video]"):
                    continue

                item_copy = dict(item)
                if not item_copy.get("playlist_index"):
                    item_copy["playlist_index"] = idx
                out_list.append({
                    "entry": item_copy,
                    "parent_url": current_parent,
                    "source_url": source_url,
                    "seq_idx": idx,
                })
    else:
        out_list.append({
            "entry": info,
            "parent_url": current_parent,
            "source_url": source_url,
            "seq_idx": 1,
        })


def fetch_bilibili_view_entries(
    bvid: str,
    source_url: str,
    parent_url: str,
) -> Tuple[List[Dict[str, Any]], str, str]:
    """
    透過 Bilibili 公開稿件資訊 API 讀取完整分P（pages）或合集（ugc_season）清單。
    僅讀取集數標題與時長中繼資料，不下載任何影片。
    回傳：(wrapped_entries, source_tag, error_reason)
    """
    api_url = f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}"
    header_candidates = [
        {"Referer": "https://www.bilibili.com/", "User-Agent": "tv-player/1.0"},
        {"Referer": "https://www.bilibili.com/", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    ]

    payload: Optional[Dict[str, Any]] = None
    last_err = ""
    for headers in header_candidates:
        try:
            req = urllib.request.Request(api_url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as resp:
                payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            break
        except Exception as exc:
            last_err = str(exc).strip() or exc.__class__.__name__
            continue

    if payload is None:
        return [], "", f"B站清單 API 無法連線：{last_err}"

    if payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
        msg = payload.get("message") or f"錯誤碼 {payload.get('code')}"
        return [], "", f"B站清單 API 回傳異常：{msg}"

    data = payload["data"]
    main_title = str(data.get("title") or bvid).strip()

    def _wrap(ep_bvid: str, p_num: int, title: str, duration: Any, seq_idx: int) -> Dict[str, Any]:
        ep_url = f"https://www.bilibili.com/video/{ep_bvid}?p={p_num}"
        dur_val = int(duration) if isinstance(duration, (int, float)) and duration > 0 else 0
        return {
            "entry": {
                "id": f"{ep_bvid}_p{p_num}",
                "title": title,
                "webpage_url": ep_url,
                "url": ep_url,
                "duration": dur_val,
                "ie_key": "BiliBili",
                "playlist_index": p_num,
            },
            "parent_url": parent_url,
            "source_url": source_url,
            "seq_idx": seq_idx,
        }

    # 1. 讀取該 BV 自身的分P列表（pages）
    page_entries: List[Dict[str, Any]] = []
    pages = data.get("pages") if isinstance(data.get("pages"), list) else []
    for idx, p in enumerate(pages, start=1):
        if not isinstance(p, dict):
            continue
        p_num = int(p.get("page") or idx)
        part_title = str(p.get("part") or "").strip()
        if not part_title:
            part_title = main_title if len(pages) == 1 else f"{main_title} P{p_num}"
        page_entries.append(_wrap(bvid, p_num, part_title, p.get("duration"), idx))

    # 2. 讀取所屬合集列表（ugc_season）
    season_entries: List[Dict[str, Any]] = []
    ugc_season = data.get("ugc_season") if isinstance(data.get("ugc_season"), dict) else None
    if ugc_season:
        sections = ugc_season.get("sections") if isinstance(ugc_season.get("sections"), list) else []
        seq = 0
        for sec in sections:
            if not isinstance(sec, dict):
                continue
            eps = sec.get("episodes") if isinstance(sec.get("episodes"), list) else []
            for ep in eps:
                if not isinstance(ep, dict):
                    continue
                ep_bvid = str(ep.get("bvid") or "").strip()
                if not ep_bvid:
                    continue
                arc = ep.get("arc") if isinstance(ep.get("arc"), dict) else {}
                ep_title = str(ep.get("title") or arc.get("title") or ep_bvid).strip()
                ep_pages = ep.get("pages") if isinstance(ep.get("pages"), list) else []
                if len(ep_pages) > 1:
                    for p_idx, p in enumerate(ep_pages, start=1):
                        if not isinstance(p, dict):
                            continue
                        seq += 1
                        p_num = int(p.get("page") or p_idx)
                        p_title = str(p.get("part") or ep_title).strip()
                        season_entries.append(_wrap(ep_bvid, p_num, p_title, p.get("duration"), seq))
                else:
                    seq += 1
                    p_obj = ep.get("page") if isinstance(ep.get("page"), dict) else {}
                    p_num = int(p_obj.get("page") or 1)
                    dur = arc.get("duration") or p_obj.get("duration") or 0
                    season_entries.append(_wrap(ep_bvid, p_num, ep_title, dur, seq))

    # 依項目數量選擇完整的分P或合集列表（避免合集內的兩P單集蓋過整個合集）
    if len(page_entries) > 1 and len(page_entries) >= len(season_entries):
        return page_entries, "B站API分P", ""
    if len(season_entries) > 1:
        return season_entries, "B站API合集", ""
    if page_entries:
        return page_entries, "B站API單片", ""
    return [], "", "B站清單 API 未找到任何分集項目"


def fetch_episodes_from_urls(
    urls: List[str],
    sort_by_episode: bool = False,
    progress_cb: Optional[Callable[[str], None]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """
    使用 yt-dlp 讀取多個網址並合併為統一清單（不下載任何影片）。
    針對 Bilibili 區域路徑或合集（ugc_season）自動以公開 API 補齊完整分集。
    回傳：
      - episodes: 合併並（可選）依集數排序後的集數列表
      - errors: 讀取失敗的網址與錯誤原因清單（不影響其他成功讀取的網址）
    """
    if yt_dlp is None:
        detail = f"（詳細原因：{YTDLP_IMPORT_ERROR}）" if YTDLP_IMPORT_ERROR else ""
        return [], [{"url": "系統環境", "reason": f"尚未安裝或無法載入 yt-dlp 套件{detail}"}]

    raw_items: List[Dict[str, Any]] = []
    errors: List[Dict[str, str]] = []

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "noplaylist": False,
        "ignoreerrors": True,
        "socket_timeout": 20,
        "retries": 2,
    }

    for i, raw_url in enumerate(urls, start=1):
        url = raw_url.strip()
        if not url:
            continue
        if progress_cb:
            progress_cb(f"正在讀取網址 ({i}/{len(urls)})：{url}")

        normalized_url = resolve_and_normalize_url(url)
        print(f"[TVPlayer] 網址正規化：{url} -> {normalized_url}")

        url_raw_items: List[Dict[str, Any]] = []
        used_generic = False
        ytdlp_error = ""
        source_tag = "yt-dlp"

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(normalized_url, download=False)

            if info:
                ext_key = str(info.get("extractor_key") or info.get("extractor") or "").lower()
                if ext_key == "generic":
                    used_generic = True
                _flatten_ytdlp_entries(info, source_url=url, out_list=url_raw_items)
                if any(str(w["entry"].get("ie_key") or "").lower() == "generic" for w in url_raw_items):
                    used_generic = True
            else:
                ytdlp_error = "無法取得影片或清單資訊（可能網址無效、影片已下架或需要登入權限）"
        except Exception as exc:
            ytdlp_error = str(exc).strip() or exc.__class__.__name__

        has_bili_suffix = any(
            str(w["entry"].get("title") or "").endswith("_哔哩哔哩_bilibili")
            for w in url_raw_items
        )
        # yt-dlp 在 extract_flat 模式下解析 B站多P/合集時，常會只回傳網址但標題為空
        has_missing_titles = any(
            not str(w["entry"].get("title") or "").strip()
            for w in url_raw_items
        )

        # 若為 Bilibili 影片網址，且 yt-dlp 只讀到 <=1 筆、缺標題、退回 generic、標題含網頁後綴或出錯，
        # 則自動使用 B站公開稿件 API 補齊完整分P（pages）或合集（ugc_season）與標題
        api_error = ""
        bv_match = re.search(r"(BV[0-9A-Za-z]{10})", normalized_url) if "bilibili.com" in normalized_url.lower() else None
        if bv_match and (
            len(url_raw_items) <= 1
            or used_generic
            or has_bili_suffix
            or has_missing_titles
            or ytdlp_error
        ):
            bvid = bv_match.group(1)
            api_items, api_tag, api_error = fetch_bilibili_view_entries(
                bvid=bvid,
                source_url=url,
                parent_url=normalized_url,
            )
            if api_items and (
                len(api_items) > len(url_raw_items)
                or used_generic
                or has_bili_suffix
                or has_missing_titles
                or not url_raw_items
            ):
                url_raw_items = api_items
                source_tag = api_tag
                ytdlp_error = ""

        if not url_raw_items:
            reason = ytdlp_error or api_error or "成功連線但清單內沒有可播放的公開項目"
            if ytdlp_error and api_error and api_error not in ytdlp_error:
                reason = f"{ytdlp_error}；{api_error}"
            # 將常見錯誤轉為更易懂的中文說明
            if "412" in reason:
                reason = f"Bilibili 暫時限制存取 (HTTP 412)，請稍後再試或檢查網路環境 ({reason})"
            elif "404" in reason:
                reason = f"找不到該影片或清單 (HTTP 404) ({reason})"
            elif "timed out" in reason.lower() or "timeout" in reason.lower():
                reason = f"連線逾時，請檢查網路連線 ({reason})"
            errors.append({"url": url, "reason": reason})
            print(f"[TVPlayer] 來源 ({i}/{len(urls)}) 讀取失敗：{url} | {reason}")
            continue

        raw_items.extend(url_raw_items)
        print(f"[TVPlayer] 來源 ({i}/{len(urls)}) [{source_tag}] 讀取 {len(url_raw_items)} 筆項目：{normalized_url}")
        if progress_cb:
            progress_cb(f"網址 ({i}/{len(urls)}) 讀取完成（{source_tag}），取得 {len(url_raw_items)} 筆項目")

    # 轉換為標準化集數結構並依 uid 去重
    episodes: List[Dict[str, Any]] = []
    seen_uids = set()

    for order_idx, wrapped in enumerate(raw_items):
        entry = wrapped["entry"]
        parent_url = wrapped["parent_url"]
        seq_idx = wrapped["seq_idx"]

        platform, video_id, page_num, canonical_url = detect_platform_and_ids(
            entry=entry,
            fallback_url=parent_url,
            default_page=seq_idx if "bilibili.com/video/" in parent_url else 1,
        )
        uid = build_episode_uid(platform, video_id, page_num)
        if uid in seen_uids:
            continue
        seen_uids.add(uid)

        title = str(entry.get("title") or f"未命名影片 {order_idx + 1}").strip()
        duration = entry.get("duration")
        parsed = parse_episode_info(title)

        episodes.append({
            "uid": uid,
            "platform": platform,
            "video_id": video_id,
            "page": page_num,
            "url": canonical_url,
            "title": title,
            "duration": int(duration) if isinstance(duration, (int, float)) and duration > 0 else 0,
            "ep_start": parsed["ep_start"],
            "ep_end": parsed["ep_end"],
            "is_combined": parsed["is_combined"],
            "is_non_main": parsed["is_non_main"],
            "note": parsed["note"],
            "original_order": order_idx,
        })

    # 若啟用「依分集標題集數排序」，則將多個來源合併後依集數連續排序（例如第 200 集後接第 201 集）
    if sort_by_episode:
        episodes.sort(
            key=lambda e: (
                0 if isinstance(e.get("ep_start"), int) else 1,
                e.get("ep_start") if isinstance(e.get("ep_start"), int) else 999999,
                e.get("ep_end") if isinstance(e.get("ep_end"), int) else 999999,
                e.get("original_order", 0),
            )
        )

    # 給予統一連續顯示序號（介面上不分來源）
    for display_idx, ep in enumerate(episodes, start=1):
        ep["index"] = display_idx

    return episodes, errors


# =============================================================================
# 4. JSON 資料保存與記憶管理模組
# =============================================================================

class DataManager:
    """
    管理所有清單、每種模式的獨立觀看紀錄、順序播放進度與上次選擇。
    採原子寫入（先寫暫存檔再覆蓋），避免程式異常關閉造成 JSON 損毀。
    """

    def __init__(self, filepath: Path) -> None:
        self.filepath = filepath
        self.lock = threading.RLock()
        self.data: Dict[str, Any] = self._load_or_init()

    def _default_data(self) -> Dict[str, Any]:
        return {
            "version": APP_VERSION,
            "last_selection": {
                "playlist_id": DEFAULT_PLAYLIST_ID,
                "mode": MODE_UNIQUE_RANDOM,
            },
            "settings": {
                "watched_threshold": 0.90,
                "browser_channel": "auto",  # auto -> msedge -> chrome -> chromium
                "always_on_top": True,
            },
            "playlists": {
                DEFAULT_PLAYLIST_ID: {
                    "id": DEFAULT_PLAYLIST_ID,
                    "name": DEFAULT_PLAYLIST_NAME,
                    "urls": list(DEFAULT_PLAYLIST_URLS),
                    "sort_by_episode": True,
                    "episodes": [],
                    "excluded_uids": [],
                    "last_refreshed": None,
                    "anomaly_confirmed": False,
                }
            },
            "records": {},
        }

    def _load_or_init(self) -> Dict[str, Any]:
        if self.filepath.exists():
            try:
                with self.filepath.open("r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict) and "playlists" in loaded:
                    # 確保必要欄位存在（向後相容）
                    defaults = self._default_data()
                    loaded.setdefault("last_selection", defaults["last_selection"])
                    loaded.setdefault("settings", defaults["settings"])
                    loaded.setdefault("records", {})
                    if not loaded["playlists"]:
                        loaded["playlists"] = defaults["playlists"]
                    return loaded
            except Exception:
                # 若 JSON 損毀，備份舊檔並重新初始化
                try:
                    backup = self.filepath.with_suffix(".corrupted.bak")
                    self.filepath.replace(backup)
                except Exception:
                    pass
        data = self._default_data()
        self.data = data
        self.save()
        return data

    def save(self) -> None:
        with self.lock:
            tmp_path = self.filepath.with_suffix(".tmp")
            with tmp_path.open("w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
            tmp_path.replace(self.filepath)

    # --- 清單 CRUD ---

    def get_playlists(self) -> List[Dict[str, Any]]:
        with self.lock:
            return list(self.data["playlists"].values())

    def get_playlist(self, playlist_id: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            return self.data["playlists"].get(playlist_id)

    def create_playlist(self, name: str, urls: List[str], sort_by_episode: bool) -> Dict[str, Any]:
        with self.lock:
            pid = f"pl_{uuid.uuid4().hex[:10]}"
            pl = {
                "id": pid,
                "name": name.strip(),
                "urls": list(urls),
                "sort_by_episode": bool(sort_by_episode),
                "episodes": [],
                "excluded_uids": [],
                "last_refreshed": None,
                "anomaly_confirmed": False,
            }
            self.data["playlists"][pid] = pl
            self.save()
            return pl

    def update_playlist_meta(self, playlist_id: str, name: str, urls: List[str], sort_by_episode: bool) -> None:
        with self.lock:
            pl = self.data["playlists"].get(playlist_id)
            if not pl:
                return
            pl["name"] = name.strip()
            pl["urls"] = list(urls)
            pl["sort_by_episode"] = bool(sort_by_episode)
            self.save()

    def update_playlist_episodes(self, playlist_id: str, episodes: List[Dict[str, Any]], reset_confirm: bool = True) -> None:
        with self.lock:
            pl = self.data["playlists"].get(playlist_id)
            if not pl:
                return
            pl["episodes"] = episodes
            pl["last_refreshed"] = datetime.now().isoformat(timespec="seconds")
            if reset_confirm:
                pl["anomaly_confirmed"] = False
            self.save()

    def set_excluded_uids(self, playlist_id: str, excluded_uids: List[str], confirmed: bool = True) -> None:
        with self.lock:
            pl = self.data["playlists"].get(playlist_id)
            if not pl:
                return
            pl["excluded_uids"] = list(set(excluded_uids))
            pl["anomaly_confirmed"] = confirmed
            self.save()

    def delete_playlist(self, playlist_id: str) -> None:
        with self.lock:
            self.data["playlists"].pop(playlist_id, None)
            self.data["records"].pop(playlist_id, None)
            if self.data["last_selection"].get("playlist_id") == playlist_id:
                remaining = list(self.data["playlists"].keys())
                self.data["last_selection"]["playlist_id"] = remaining[0] if remaining else ""
            self.save()

    def get_active_episodes(self, playlist_id: str) -> List[Dict[str, Any]]:
        """取得該清單中未被使用者排除的可播集數。"""
        with self.lock:
            pl = self.data["playlists"].get(playlist_id)
            if not pl:
                return []
            excluded = set(pl.get("excluded_uids", []))
            return [ep for ep in pl.get("episodes", []) if ep.get("uid") not in excluded]

    # --- 記憶與模式紀錄管理（每個清單、每種模式完全分開） ---

    def _ensure_mode_record(self, playlist_id: str, mode: str) -> Dict[str, Any]:
        pl_rec = self.data["records"].setdefault(playlist_id, {})
        mode_rec = pl_rec.setdefault(
            mode,
            {
                "watched_uids": [],
                "last_uid": None,
                "last_completed": True,
                "cycle_count": 0,
            },
        )
        mode_rec.setdefault("watched_uids", [])
        mode_rec.setdefault("last_uid", None)
        mode_rec.setdefault("last_completed", True)
        mode_rec.setdefault("cycle_count", 0)
        return mode_rec

    def get_mode_record(self, playlist_id: str, mode: str) -> Dict[str, Any]:
        with self.lock:
            return dict(self._ensure_mode_record(playlist_id, mode))

    def get_last_selection(self) -> Tuple[str, str]:
        with self.lock:
            sel = self.data.get("last_selection", {})
            pid = sel.get("playlist_id", "")
            mode = sel.get("mode", MODE_UNIQUE_RANDOM)
            if pid not in self.data["playlists"] and self.data["playlists"]:
                pid = next(iter(self.data["playlists"].keys()))
            if mode not in MODE_LABELS:
                mode = MODE_UNIQUE_RANDOM
            return pid, mode

    def save_last_selection(self, playlist_id: str, mode: str) -> None:
        with self.lock:
            self.data["last_selection"] = {
                "playlist_id": playlist_id,
                "mode": mode,
            }
            self.save()

    def get_mode_stats(self, playlist_id: str, mode: str) -> Dict[str, int]:
        """計算該清單在指定模式下的總集數、已看集數、剩餘未看集數。"""
        with self.lock:
            active = self.get_active_episodes(playlist_id)
            active_uids = {ep["uid"] for ep in active}
            rec = self._ensure_mode_record(playlist_id, mode)
            watched_valid = [u for u in rec["watched_uids"] if u in active_uids]
            total = len(active)
            watched = len(set(watched_valid))
            remaining = max(0, total - watched)
            return {
                "total": total,
                "watched": watched,
                "remaining": remaining,
                "cycle_count": int(rec.get("cycle_count", 0)),
            }

    def mark_episode_watched(
        self,
        playlist_id: str,
        mode: str,
        uid: str,
        completed: bool = True,
    ) -> None:
        """
        標記單集已看過（達 90% 或播完時呼叫）。
        """
        with self.lock:
            rec = self._ensure_mode_record(playlist_id, mode)
            if uid not in rec["watched_uids"]:
                rec["watched_uids"].append(uid)
            rec["last_uid"] = uid
            rec["last_completed"] = completed
            self.save()

    def update_last_started(self, playlist_id: str, mode: str, uid: str) -> None:
        """記錄剛開始播放的集數（用於順序播放中途關閉時能正確接續）。"""
        with self.lock:
            rec = self._ensure_mode_record(playlist_id, mode)
            rec["last_uid"] = uid
            # 若此集已曾看過則維持狀態，否則標記尚未看完
            rec["last_completed"] = uid in rec["watched_uids"]
            self.save()

    def reset_mode_record(self, playlist_id: str, mode: str) -> None:
        """重置指定清單與指定模式的觀看紀錄。"""
        with self.lock:
            pl_rec = self.data["records"].setdefault(playlist_id, {})
            pl_rec[mode] = {
                "watched_uids": [],
                "last_uid": None,
                "last_completed": True,
                "cycle_count": 0,
            }
            self.save()

    def pick_next_episode(
        self,
        playlist_id: str,
        mode: str,
        current_uid: Optional[str] = None,
        is_startup: bool = False,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """
        根據播放模式決定下一集要播放的項目。
        回傳：(episode_dict 或 None, 提示訊息或 None)
        """
        with self.lock:
            active = self.get_active_episodes(playlist_id)
            if not active:
                return None, "清單中沒有可播放的集數。"

            rec = self._ensure_mode_record(playlist_id, mode)
            notice: Optional[str] = None

            # --- 模式 1：不重複隨機 ---
            if mode == MODE_UNIQUE_RANDOM:
                watched_set = set(rec["watched_uids"])
                unwatched = [ep for ep in active if ep["uid"] not in watched_set]

                # 若使用者手動點「下一集」但目前這集還沒看完，盡量避免立刻又抽到同一集
                if not is_startup and current_uid and len(unwatched) > 1:
                    candidates = [ep for ep in unwatched if ep["uid"] != current_uid]
                else:
                    candidates = unwatched

                # 全部看完 -> 自動重置進入新一輪
                if not candidates:
                    rec["watched_uids"] = []
                    rec["cycle_count"] = int(rec.get("cycle_count", 0)) + 1
                    self.save()
                    notice = f"🎉 全部集數都已看完！已自動重置，開始第 {rec['cycle_count'] + 1} 輪不重複隨機播放。"
                    candidates = list(active)
                    if current_uid and len(candidates) > 1:
                        candidates = [ep for ep in candidates if ep["uid"] != current_uid]

                return random.choice(candidates), notice

            # --- 模式 2：完全隨機 ---
            if mode == MODE_FULL_RANDOM:
                return random.choice(active), None

            # --- 模式 3：順序播放 ---
            if mode == MODE_SEQUENTIAL:
                uid_to_idx = {ep["uid"]: idx for idx, ep in enumerate(active)}

                if is_startup:
                    last_uid = rec.get("last_uid")
                    last_completed = bool(rec.get("last_completed", True))
                    if last_uid in uid_to_idx:
                        idx = uid_to_idx[last_uid]
                        if last_completed:
                            next_idx = idx + 1
                            if next_idx >= len(active):
                                next_idx = 0
                                notice = "已播至清單最後一集，從第 1 集重新開始順序播放。"
                            return active[next_idx], notice
                        else:
                            return active[idx], "從上次尚未看完的集數繼續播放。"
                    # 若無紀錄或舊集數已被移除，找第一集未看
                    watched_set = set(rec["watched_uids"])
                    for ep in active:
                        if ep["uid"] not in watched_set:
                            return ep, None
                    return active[0], None
                else:
                    # 播放中自動接續或按下一集
                    ref_uid = current_uid or rec.get("last_uid")
                    if ref_uid in uid_to_idx:
                        next_idx = uid_to_idx[ref_uid] + 1
                        if next_idx >= len(active):
                            next_idx = 0
                            rec["cycle_count"] = int(rec.get("cycle_count", 0)) + 1
                            self.save()
                            notice = "🎉 清單已順序播完一輪，自動從第 1 集重新開始！"
                        return active[next_idx], notice
                    return active[0], None

            return active[0], None


# =============================================================================
# 5. Playwright 網頁播放與廣告排除／90% 偵測背景引擎
# =============================================================================

# 注入至網頁端執行的唯讀偵測腳本（絕不使用 alert/confirm）
VIDEO_STATUS_JS = r"""
() => {
    const href = window.location.href || '';
    const isYouTube = href.includes('youtube.com');
    const isBilibili = href.includes('bilibili.com');

    let isAd = false;
    let currentTime = 0;
    let duration = 0;
    let paused = true;
    let ended = false;
    let hasVideo = false;
    let endingOverlay = false;

    const parseTimeText = (txt) => {
        if (!txt) return 0;
        const parts = txt.trim().split(':').map(n => parseInt(n, 10));
        if (parts.some(isNaN)) return 0;
        if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
        if (parts.length === 2) return parts[0] * 60 + parts[1];
        return 0;
    };

    // 檢查元素是否「真正顯示在畫面上」（排除 hidden、opacity: 0、visibility: hidden 等隱藏狀態）
    const isVisibleBox = (el, requirePointer = false) => {
        if (!el) return false;
        if (el.hidden || el.getAttribute('aria-hidden') === 'true') return false;
        const style = window.getComputedStyle(el);
        if (style.display === 'none' || style.visibility === 'hidden') return false;
        if (parseFloat(style.opacity || '1') <= 0.2) return false;
        if (requirePointer && style.pointerEvents === 'none') return false;
        const rect = el.getBoundingClientRect();
        return rect.width > 50 && rect.height > 50;
    };

    if (isYouTube) {
        const player = document.querySelector('#movie_player');
        if (player) {
            if (player.classList.contains('ad-showing') || player.classList.contains('ad-interrupting')) {
                isAd = true;
            }
            if (player.classList.contains('ended-mode')) {
                endingOverlay = true;
            }
        }
        if (document.querySelector('.ytp-ad-player-overlay, .ytp-ad-player-overlay-layout, .ytp-ad-simple-ad-badge')) {
            isAd = true;
        }
        const vid = document.querySelector('video.html5-main-video') || document.querySelector('video');
        if (vid && isFinite(vid.duration) && vid.duration > 0) {
            hasVideo = true;
            currentTime = vid.currentTime || 0;
            duration = vid.duration || 0;
            paused = !!vid.paused;
            ended = !!vid.ended;
        }
        // 偵測 YouTube 播畢後的自動連播倒數畫面（必須真正可見）
        const upNext = document.querySelector('.ytp-autonav-endscreen-upnext-container');
        if (isVisibleBox(upNext, true)) {
            endingOverlay = true;
        }
    } else if (isBilibili) {
        // B站廣告偵測（僅在廣告元件真正可見時才算）
        const adWrap = document.querySelector('.bpx-player-ad-wrap, .ad-player, .bpx-player-adv-wrap');
        if (isVisibleBox(adWrap, false) && adWrap.innerText && adWrap.innerText.includes('广告')) {
            isAd = true;
        }
        const vid = document.querySelector('.bpx-player-video-wrap video') || document.querySelector('video');
        if (vid && isFinite(vid.duration) && vid.duration > 0) {
            hasVideo = true;
            currentTime = vid.currentTime || 0;
            duration = vid.duration || 0;
            paused = !!vid.paused;
            ended = !!vid.ended;
        } else {
            // 備援：B站若以 WASM <bwp-video> 播放，改讀播放器時間 DOM
            const curEl = document.querySelector('.bpx-player-ctrl-time-current');
            const durEl = document.querySelector('.bpx-player-ctrl-time-duration');
            if (curEl && durEl) {
                const c = parseTimeText(curEl.textContent);
                const d = parseTimeText(durEl.textContent);
                if (d > 0) {
                    hasVideo = true;
                    currentTime = c;
                    duration = d;
                    const container = document.querySelector('.bpx-player-container');
                    paused = container ? container.classList.contains('bpx-state-paused') : false;
                }
            }
        }
        // B站播完覆蓋面板偵測：優先檢查播放器狀態類別，排除常駐 DOM 的隱藏面板
        const playerContainer = document.querySelector('.bpx-player-container');
        const hasEndClass = !!(playerContainer && playerContainer.classList.contains('bpx-state-ending'));
        const endPanel = document.querySelector('.bpx-player-ending-panel');
        if (hasEndClass || isVisibleBox(endPanel, true)) {
            endingOverlay = true;
        }
    } else {
        const vid = document.querySelector('video');
        if (vid && isFinite(vid.duration) && vid.duration > 0) {
            hasVideo = true;
            currentTime = vid.currentTime || 0;
            duration = vid.duration || 0;
            paused = !!vid.paused;
            ended = !!vid.ended;
        }
    }

    return {
        href,
        isAd,
        hasVideo,
        currentTime,
        duration,
        paused,
        ended,
        endingOverlay
    };
}
"""

ENSURE_PLAY_AND_RESTART_JS = r"""
(forceRestart) => {
    const vid = document.querySelector('video.html5-main-video')
        || document.querySelector('.bpx-player-video-wrap video')
        || document.querySelector('video');
    if (vid) {
        try {
            if (forceRestart && isFinite(vid.duration) && vid.duration > 15 && vid.currentTime / vid.duration > 0.85) {
                vid.currentTime = 0;
            }
            if (vid.paused) {
                const p = vid.play();
                if (p && typeof p.catch === 'function') p.catch(() => {});
            }
        } catch (e) {}
    }
    // 嘗試關閉 YouTube 內建自動連播，避免播完跳到隨機推薦影片
    const ytAutoplayBtn = document.querySelector('.ytp-autonav-toggle-button[aria-checked="true"]');
    if (ytAutoplayBtn) {
        try { ytAutoplayBtn.click(); } catch (e) {}
    }
}
"""

TOGGLE_THEATER_OR_FULLSCREEN_JS = r"""
() => {
    const href = window.location.href || '';
    if (href.includes('bilibili.com')) {
        const webFs = document.querySelector('.bpx-player-ctrl-web, .bpx-player-ctrl-full');
        if (webFs) { webFs.click(); return 'bili'; }
    } else if (href.includes('youtube.com')) {
        const fsBtn = document.querySelector('.ytp-fullscreen-button, .ytp-size-button');
        if (fsBtn) { fsBtn.click(); return 'yt'; }
    }
    const vid = document.querySelector('video');
    if (vid && vid.requestFullscreen) {
        vid.requestFullscreen().catch(() => {});
        return 'generic';
    }
    return 'none';
}
"""


@dataclass
class PlaybackProgress:
    """回傳給 UI 顯示的即時播放狀態。"""
    episode_uid: str
    current_time: float
    duration: float
    ratio: float
    is_ad: bool
    paused: bool
    threshold_reached: bool
    status_text: str


class BrowserWorker(threading.Thread):
    """
    獨立執行 Playwright 的背景執行緒。
    Playwright Sync API 規定必須由建立它的同一個執行緒操作，
    因此透過 cmd_queue 接收 UI 指令，再以 callback 回報狀態。
    """

    def __init__(
        self,
        profile_dir: Path,
        watched_threshold: float,
        on_progress: Callable[[PlaybackProgress], None],
        on_watched_threshold: Callable[[str], None],
        on_episode_ended: Callable[[str, bool], None],
        on_status: Callable[[str], None],
        on_error: Callable[[str], None],
        on_browser_closed: Callable[[], None],
    ) -> None:
        super().__init__(daemon=True)
        self.profile_dir = profile_dir
        self.watched_threshold = watched_threshold
        self.on_progress = on_progress
        self.on_watched_threshold = on_watched_threshold
        self.on_episode_ended = on_episode_ended
        self.on_status = on_status
        self.on_error = on_error
        self.on_browser_closed = on_browser_closed

        self.cmd_queue: "queue.Queue[Tuple[str, Any]]" = queue.Queue()
        self._stop_event = threading.Event()

        # Playwright 實例（僅在背景執行緒內讀寫）
        self._pw = None
        self._context = None
        self._page = None
        self._launched_channel: Optional[str] = None

        # 目前追蹤中的集數狀態
        self._current_ep: Optional[Dict[str, Any]] = None
        self._episode_loaded_at: float = 0.0
        self._did_initial_restart_check: bool = False
        self._non_ad_seen_seconds: float = 0.0
        self._max_non_ad_ratio: float = 0.0
        self._threshold_notified: bool = False
        self._ended_notified: bool = False
        self._last_poll_ts: float = 0.0

    # --- 供 UI 執行緒呼叫的公開方法 ---

    def play_episode(self, episode: Dict[str, Any]) -> None:
        self.cmd_queue.put(("play", episode))

    def open_url_for_login(self, url: str) -> None:
        self.cmd_queue.put(("open_login", url))

    def open_extensions_manager(self) -> None:
        self.cmd_queue.put(("open_extensions", None))

    def toggle_fullscreen(self) -> None:
        self.cmd_queue.put(("fullscreen", None))

    def stop_tracking(self) -> None:
        self.cmd_queue.put(("stop_tracking", None))

    def shutdown(self) -> None:
        self._stop_event.set()
        self.cmd_queue.put(("shutdown", None))

    # --- 內部瀏覽器生命週期 ---

    def _ensure_browser(self) -> bool:
        if sync_playwright is None:
            detail = f"\n\n詳細原因：{PLAYWRIGHT_IMPORT_ERROR}" if PLAYWRIGHT_IMPORT_ERROR else ""
            self.on_error(f"尚未安裝或無法載入 Playwright 套件，請先執行 pip install playwright{detail}")
            return False

        # 若已開啟且仍存活，直接復用
        if self._context is not None and self._page is not None:
            try:
                if not self._page.is_closed():
                    return True
                # 分頁被關掉但瀏覽器還在 -> 重新開一頁
                self._page = self._context.new_page()
                return True
            except Exception:
                self._close_browser_silently()

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.on_status("正在啟動瀏覽器（保留登入狀態）...")

        if self._pw is None:
            self._pw = sync_playwright().start()

        launch_args = [
            "--autoplay-policy=no-user-gesture-required",
            "--disable-blink-features=AutomationControlled",
            "--start-maximized",
        ]

        # 優先使用 Windows 內建 Edge 或 Chrome（完整支援 H.264/AAC 影片編碼），最後才退回內建 Chromium
        candidates = ["msedge", "chrome", None]
        last_err = None

        for channel in candidates:
            try:
                kwargs: Dict[str, Any] = {
                    "user_data_dir": str(self.profile_dir),
                    "headless": False,
                    "no_viewport": True,
                    "args": launch_args,
                    # 移除會封鎖擴充套件與商店下載的預設參數，讓瀏覽器支援安裝插件
                    "ignore_default_args": [
                        "--enable-automation",
                        "--disable-extensions",
                        "--disable-component-extensions-with-background-pages",
                        "--disable-background-networking",
                    ],
                }
                if channel:
                    kwargs["channel"] = channel
                self._context = self._pw.chromium.launch_persistent_context(**kwargs)
                self._launched_channel = channel
                pages = self._context.pages
                self._page = pages[0] if pages else self._context.new_page()
                browser_label = {"msedge": "Microsoft Edge", "chrome": "Google Chrome", None: "Chromium"}[channel]
                self.on_status(f"已啟動 {browser_label}（登入資料與插件保存於 browser_profile）")
                return True
            except Exception as exc:
                last_err = exc
                continue

        self.on_error(
            f"無法啟動瀏覽器：{last_err}\n"
            "請確認電腦已安裝 Microsoft Edge / Google Chrome，或執行 playwright install chromium。"
        )
        return False

    def _close_browser_silently(self) -> None:
        try:
            if self._context is not None:
                self._context.close()
        except Exception:
            pass
        self._context = None
        self._page = None

    def _is_url_still_on_episode(self, current_href: str, ep: Dict[str, Any]) -> bool:
        """檢查瀏覽器目前網址是否仍停留在目標集數（用於偵測網站自動連播切集）。"""
        href_low = (current_href or "").lower()
        platform = ep.get("platform")
        vid = (ep.get("video_id") or "").lower()
        page_num = int(ep.get("page") or 1)

        if platform == "youtube" and vid:
            return vid in href_low

        if platform == "bilibili" and vid:
            if vid not in href_low:
                return False
            # 檢查分P是否被 B站自動連播切到下一P
            m_p = re.search(r"[?&]p=(\d+)", href_low)
            actual_p = int(m_p.group(1)) if m_p else 1
            if actual_p != page_num:
                return False
            return True

        return True

    def _handle_play(self, ep: Dict[str, Any]) -> None:
        if not self._ensure_browser():
            return

        # 跳轉前先清空追蹤目標，避免在載入舊頁面過渡期間誤判播完
        self._current_ep = None
        self._did_initial_restart_check = False
        self._non_ad_seen_seconds = 0.0
        self._max_non_ad_ratio = 0.0
        self._threshold_notified = False
        self._ended_notified = False

        url = ep["url"]
        self.on_status(f"正在載入：{ep['title']}")
        try:
            self._page.goto(url, wait_until="domcontentloaded", timeout=35000)
            try:
                self._page.bring_to_front()
            except Exception:
                pass
        except Exception as exc:
            self.on_error(f"開啟影片失敗：{url}\n原因：{exc}")
            return

        # 必須等網頁跳轉完成後才開始計算載入時間與輪詢間隔
        now = time.time()
        self._current_ep = ep
        self._episode_loaded_at = now
        self._last_poll_ts = now

    def _poll_playback(self) -> None:
        if self._current_ep is None or self._page is None:
            return

        now = time.time()
        dt = min(2.0, max(0.0, now - self._last_poll_ts)) if self._last_poll_ts else 0.5
        self._last_poll_ts = now

        # 檢查瀏覽器是否被使用者手動關閉
        try:
            if self._page.is_closed():
                self._current_ep = None
                self.on_browser_closed()
                return
        except Exception:
            self._current_ep = None
            self._close_browser_silently()
            self.on_browser_closed()
            return

        ep = self._current_ep
        uid = ep["uid"]

        try:
            info = self._page.evaluate(VIDEO_STATUS_JS)
        except Exception:
            # 頁面跳轉或載入中可能暫時無法 evaluate，略過此次輪詢
            return

        href = str(info.get("href") or "")
        is_ad = bool(info.get("isAd"))
        has_video = bool(info.get("hasVideo"))
        cur = float(info.get("currentTime") or 0.0)
        dur = float(info.get("duration") or 0.0)
        paused = bool(info.get("paused"))
        ended = bool(info.get("ended"))
        ending_overlay = bool(info.get("endingOverlay"))

        elapsed_since_load = now - self._episode_loaded_at

        # 先確認網址已停留在目標集數；避免跳轉期間或使用者手動切頁時誤判
        if not self._is_url_still_on_episode(href, ep):
            if elapsed_since_load > 6.0 and (self._max_non_ad_ratio >= 0.85 or self._threshold_notified):
                if not self._ended_notified:
                    self._ended_notified = True
                    print(
                        f"[TVPlayer] 偵測到網站自動跳集：{ep.get('title')} | "
                        f"href={href} | max_ratio={self._max_non_ad_ratio:.2f}"
                    )
                    self.on_status("偵測到本集播完（網站已跳轉），自動接續清單下一集...")
                    self._current_ep = None
                    self.on_episode_ended(uid, True)
            return

        # 載入後若原網站自動續播在 85% 之後，強制拉回片頭並開始播放
        if has_video and not is_ad and not self._did_initial_restart_check and elapsed_since_load >= 1.2:
            self._did_initial_restart_check = True
            try:
                self._page.evaluate(ENSURE_PLAY_AND_RESTART_JS, True)
            except Exception:
                pass
            # 若剛好從片尾拉回片頭，重置追蹤數值並等待下一秒再計算進度
            if dur > 15 and (cur / dur) > 0.85:
                self._non_ad_seen_seconds = 0.0
                self._max_non_ad_ratio = 0.0
                self._threshold_notified = False
                return

        # 若正在播放廣告：完全不計入觀看進度與播完判定
        if is_ad:
            self.on_progress(
                PlaybackProgress(
                    episode_uid=uid,
                    current_time=0.0,
                    duration=dur,
                    ratio=self._max_non_ad_ratio,
                    is_ad=True,
                    paused=paused,
                    threshold_reached=self._threshold_notified,
                    status_text="廣告播放中（不計入觀看進度）",
                )
            )
            return

        if not has_video or dur <= 1.0:
            self.on_progress(
                PlaybackProgress(
                    episode_uid=uid,
                    current_time=0.0,
                    duration=0.0,
                    ratio=0.0,
                    is_ad=False,
                    paused=True,
                    threshold_reached=self._threshold_notified,
                    status_text="等待影片載入中...",
                )
            )
            return

        # 正片播放中：更新非廣告觀看時間與進度比例
        if not paused:
            self._non_ad_seen_seconds += dt

        ratio = max(0.0, min(1.0, cur / dur))
        # 需確認正片已穩定載入至少 3 秒且非剛開就停在片尾，避免初始跳轉誤判
        if elapsed_since_load >= 3.0 and (self._non_ad_seen_seconds >= 2.0 or ratio < 0.85):
            if ratio > self._max_non_ad_ratio:
                self._max_non_ad_ratio = ratio

        # 1. 達 90% 門檻：立即標記已看過
        if (
            not self._threshold_notified
            and self._max_non_ad_ratio >= self.watched_threshold
            and self._non_ad_seen_seconds >= 2.0
            and elapsed_since_load >= 4.0
        ):
            self._threshold_notified = True
            self.on_watched_threshold(uid)

        # 2. 偵測播完（嚴格防誤判：所有播完條件都必須驗證確實播到接近結尾）
        end_reason = ""
        if elapsed_since_load >= 5.0 and self._non_ad_seen_seconds >= 2.0:
            if dur > 10:
                if ended and (ratio >= 0.90 or self._max_non_ad_ratio >= 0.90) and self._max_non_ad_ratio >= 0.85:
                    end_reason = "video.ended"
                elif ending_overlay and ratio >= 0.90 and self._max_non_ad_ratio >= 0.85:
                    end_reason = "ending_overlay"
                elif not paused and (dur - cur) <= 1.2 and ratio >= 0.95 and self._max_non_ad_ratio >= 0.90:
                    end_reason = "near_end"
            else:
                if ended and ratio >= 0.90:
                    end_reason = "short_video_ended"
        is_finished = bool(end_reason)

        status_text = "已暫停" if paused else "正片播放中"
        if self._threshold_notified:
            status_text += "（已達 90% 已看門檻）"

        self.on_progress(
            PlaybackProgress(
                episode_uid=uid,
                current_time=cur,
                duration=dur,
                ratio=ratio,
                is_ad=False,
                paused=paused,
                threshold_reached=self._threshold_notified,
                status_text=status_text,
            )
        )

        if is_finished and not self._ended_notified:
            self._ended_notified = True
            watched_ok = self._threshold_notified or self._max_non_ad_ratio >= self.watched_threshold or ended
            print(
                f"[TVPlayer] 自動切集：{ep.get('title')} | reason={end_reason} | "
                f"cur={cur:.1f}/{dur:.1f} | max_ratio={self._max_non_ad_ratio:.2f}"
            )
            self.on_status(f"偵測到播完（{end_reason}），自動切換下一集...")
            self._current_ep = None
            self.on_episode_ended(uid, watched_ok)

    def run(self) -> None:
        """背景執行緒主迴圈：處理 UI 指令並每秒輪詢播放狀態。"""
        while not self._stop_event.is_set():
            try:
                cmd, payload = self.cmd_queue.get(timeout=0.5)
                if cmd == "shutdown":
                    break
                elif cmd == "play":
                    self._handle_play(payload)
                    continue
                elif cmd == "open_login":
                    if self._ensure_browser():
                        try:
                            self._page.goto(payload, wait_until="domcontentloaded", timeout=35000)
                            self._page.bring_to_front()
                            self.on_status("已開啟網頁，登入帳號或安裝插件後會自動保存在 browser_profile 中。")
                        except Exception as exc:
                            self.on_error(f"開啟頁面失敗：{exc}")
                elif cmd == "open_extensions":
                    if self._ensure_browser():
                        ext_url = "edge://extensions" if self._launched_channel == "msedge" else "chrome://extensions"
                        try:
                            self._page.goto(ext_url, wait_until="domcontentloaded", timeout=20000)
                            self._page.bring_to_front()
                            self.on_status("已開啟擴充功能管理頁，可檢視或管理已安裝的插件。")
                        except Exception as exc:
                            self.on_error(f"開啟擴充功能管理頁失敗：{exc}")
                elif cmd == "fullscreen":
                    if self._page and not self._page.is_closed():
                        try:
                            self._page.evaluate(TOGGLE_THEATER_OR_FULLSCREEN_JS)
                            self._page.bring_to_front()
                        except Exception:
                            pass
                elif cmd == "stop_tracking":
                    self._current_ep = None
                    self.on_status("已停止電視模式自動連播。")
            except queue.Empty:
                pass
            except Exception as exc:
                self.on_error(f"播放引擎發生錯誤：{exc}")

            # 定期輪詢影片播放進度
            if self._current_ep is not None and not self._stop_event.is_set():
                try:
                    self._poll_playback()
                except Exception:
                    pass

        # 結束前安全關閉瀏覽器以確保 Cookie 與登入狀態完整寫入磁碟
        self._close_browser_silently()
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass


# =============================================================================
# 6. 自訂對話框元件（不使用系統 alert/confirm）
# =============================================================================

class BaseModal(tk.Toplevel):
    """統一樣式的 Apple TV Liquid Glass 液態磨砂玻璃對話框基底。"""

    def __init__(self, parent: tk.Misc, title: str, width: int = 560, height: int = 420) -> None:
        super().__init__(parent)
        self.title(title)
        self.configure(bg=THEME["bg"])
        self.transient(parent)
        self.grab_set()
        self.resizable(True, True)
        self.geometry(f"{width}x{height}")
        self._center_on_parent(parent, width, height)
        apply_dark_titlebar(self)
        add_liquid_glass_highlight(self)

    def _center_on_parent(self, parent: tk.Misc, width: int, height: int) -> None:
        try:
            parent.update_idletasks()
            px = parent.winfo_rootx() + (parent.winfo_width() - width) // 2
            py = parent.winfo_rooty() + (parent.winfo_height() - height) // 2
            self.geometry(f"{width}x{height}+{max(20, px)}+{max(20, py)}")
        except Exception:
            pass


class ConfirmModal(BaseModal):
    """自訂確認對話框。"""

    def __init__(self, parent: tk.Misc, title: str, message: str, confirm_text: str = "確定", danger: bool = False) -> None:
        super().__init__(parent, title, width=480, height=230)
        self.result = False
        self.resizable(False, False)

        body = tk.Frame(self, bg=THEME["bg"], padx=24, pady=20)
        body.pack(fill="both", expand=True)

        tk.Label(
            body,
            text=message,
            bg=THEME["bg"],
            fg=THEME["text"],
            font=(FONT_FAMILY, 11),
            wraplength=425,
            justify="left",
        ).pack(anchor="w", pady=(0, 20))

        btn_row = tk.Frame(body, bg=THEME["bg"])
        btn_row.pack(fill="x", side="bottom")

        create_tv_button(
            btn_row,
            text=confirm_text,
            command=self._on_yes,
            variant="danger_solid" if danger else "primary",
            padx=20,
            pady=8,
            font_size=11,
            bold=True,
        ).pack(side="right", padx=(10, 0))

        create_tv_button(
            btn_row,
            text="取消",
            command=self.destroy,
            variant="tonal",
            padx=18,
            pady=8,
            font_size=11,
            bold=True,
        ).pack(side="right")

        self.bind("<Escape>", lambda e: self.destroy())
        self.wait_window()

    def _on_yes(self) -> None:
        self.result = True
        self.destroy()


class NoticeModal(BaseModal):
    """自訂訊息／錯誤報告對話框（支援多行捲動內容）。"""

    def __init__(self, parent: tk.Misc, title: str, header: str, details: str) -> None:
        super().__init__(parent, title, width=640, height=430)
        self.minsize(480, 320)

        body = tk.Frame(self, bg=THEME["bg"], padx=24, pady=20)
        body.pack(fill="both", expand=True)

        # 先固定底部按鈕列，避免高 DPI 下被文字框擠出視窗
        btn_row = tk.Frame(body, bg=THEME["bg"])
        btn_row.pack(fill="x", side="bottom", pady=(14, 0))

        create_tv_button(
            btn_row,
            text="我知道了",
            command=self.destroy,
            variant="primary",
            padx=22,
            pady=8,
            font_size=11,
            bold=True,
        ).pack(side="right")

        tk.Label(
            body,
            text=header,
            bg=THEME["bg"],
            fg=THEME["warning"],
            font=(FONT_FAMILY, 12, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 10))

        txt_frame = tk.Frame(body, bg=THEME["surface"], highlightbackground=THEME["border"], highlightthickness=1)
        txt_frame.pack(fill="both", expand=True)

        text_box = tk.Text(
            txt_frame,
            bg=THEME["surface"],
            fg=THEME["text"],
            font=(FONT_FAMILY, 11),
            relief="flat",
            wrap="word",
            height=8,
            padx=12,
            pady=10,
            spacing1=2,
            spacing2=3,
        )
        sb = ttk.Scrollbar(txt_frame, orient="vertical", command=text_box.yview, style="GTV.Vertical.TScrollbar")
        text_box.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        text_box.pack(side="left", fill="both", expand=True)
        text_box.insert("1.0", details)
        text_box.configure(state="disabled")

        self.bind("<Escape>", lambda e: self.destroy())
        self.wait_window()


class PlaylistEditorModal(BaseModal):
    """新增或編輯播放清單對話框（支援一次貼上多個網址）。"""

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        init_name: str = "",
        init_urls: Optional[List[str]] = None,
        init_sort_by_ep: bool = True,
    ) -> None:
        super().__init__(parent, title, width=680, height=540)
        self.minsize(540, 440)
        self.result: Optional[Tuple[str, List[str], bool]] = None

        body = tk.Frame(self, bg=THEME["bg"], padx=24, pady=20)
        body.pack(fill="both", expand=True)

        # 底部控制區先 pack(side="bottom")，確保按鈕、錯誤提示與勾選框永遠可見
        bottom_area = tk.Frame(body, bg=THEME["bg"])
        bottom_area.pack(fill="x", side="bottom", pady=(12, 0))

        self.sort_var = tk.BooleanVar(value=init_sort_by_ep)
        tk.Checkbutton(
            bottom_area,
            text="依分集標題中的集數自動排序（適合多來源合併的動畫／劇集，例如 1-200 集接 201-353 集）",
            variable=self.sort_var,
            bg=THEME["bg"],
            fg=THEME["text"],
            selectcolor=THEME["surface_alt"],
            activebackground=THEME["bg"],
            activeforeground=THEME["text"],
            font=(FONT_FAMILY, 10),
            wraplength=610,
            justify="left",
        ).pack(anchor="w", pady=(0, 6))

        self.err_label = tk.Label(bottom_area, text="", bg=THEME["bg"], fg=THEME["danger"], font=(FONT_FAMILY, 10))
        self.err_label.pack(anchor="w", pady=(0, 8))

        btn_row = tk.Frame(bottom_area, bg=THEME["bg"])
        btn_row.pack(fill="x")

        create_tv_button(
            btn_row,
            text="儲存並讀取清單",
            command=self._on_save,
            variant="primary",
            padx=20,
            pady=8,
            font_size=11,
            bold=True,
        ).pack(side="right", padx=(10, 0))

        create_tv_button(
            btn_row,
            text="取消",
            command=self.destroy,
            variant="tonal",
            padx=18,
            pady=8,
            font_size=11,
            bold=True,
        ).pack(side="right")

        # 上半部：清單名稱與網址輸入區
        tk.Label(body, text="清單名稱", bg=THEME["bg"], fg=THEME["text_muted"], font=(FONT_FAMILY, 10, "bold")).pack(anchor="w")
        self.name_var = tk.StringVar(value=init_name)
        name_entry = tk.Entry(
            body,
            textvariable=self.name_var,
            bg=THEME["surface"],
            fg=THEME["text"],
            insertbackground=THEME["text"],
            relief="flat",
            font=(FONT_FAMILY, 11),
            highlightbackground=THEME["border"],
            highlightcolor=THEME["accent"],
            highlightthickness=1,
        )
        name_entry.pack(fill="x", pady=(6, 16), ipady=7)

        tk.Label(
            body,
            text="影片 / 分P / 合集 / 播放清單網址（一行一個，可直接貼上 B站分享文字）",
            bg=THEME["bg"],
            fg=THEME["text_muted"],
            font=(FONT_FAMILY, 10, "bold"),
        ).pack(anchor="w")

        url_frame = tk.Frame(body, bg=THEME["surface"], highlightbackground=THEME["border"], highlightthickness=1)
        url_frame.pack(fill="both", expand=True, pady=(6, 0))

        self.url_text = tk.Text(
            url_frame,
            bg=THEME["surface"],
            fg=THEME["text"],
            insertbackground=THEME["text"],
            font=(FONT_FAMILY, 11),
            relief="flat",
            wrap="word",
            height=7,
            padx=10,
            pady=10,
            spacing2=3,
        )
        sb = ttk.Scrollbar(url_frame, orient="vertical", command=self.url_text.yview, style="GTV.Vertical.TScrollbar")
        self.url_text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.url_text.pack(side="left", fill="both", expand=True)
        if init_urls:
            self.url_text.insert("1.0", "\n".join(init_urls))

        name_entry.focus_set()
        self.bind("<Escape>", lambda e: self.destroy())
        self.wait_window()

    def _on_save(self) -> None:
        name = self.name_var.get().strip()
        raw_urls = self.url_text.get("1.0", "end").strip()
        urls = extract_urls_from_text(raw_urls)

        if not name:
            self.err_label.config(text="請輸入清單名稱。")
            return
        if not urls:
            self.err_label.config(text="請至少貼上一個有效的 http:// 或 https:// 網址。")
            return

        self.result = (name, urls, self.sort_var.get())
        self.destroy()


class AnomalyReportModal(BaseModal):
    """
    集數檢查報告視窗：
    列出缺集、重複、兩集合一、非正片項目，並允許使用者勾選要排除不播的項目。
    """

    def __init__(
        self,
        parent: tk.Misc,
        playlist_name: str,
        episodes: List[Dict[str, Any]],
        excluded_uids: List[str],
        report: Dict[str, Any],
    ) -> None:
        super().__init__(parent, f"🔍 集數檢查報告 — {playlist_name}", width=820, height=630)
        self.minsize(660, 480)
        self.result_excluded: Optional[List[str]] = None
        self.check_vars: Dict[str, tk.BooleanVar] = {}

        body = tk.Frame(self, bg=THEME["bg"], padx=24, pady=18)
        body.pack(fill="both", expand=True)

        # 先整理可勾選排除項目，並把底部按鈕列先固定在最下方
        candidate_items: List[Dict[str, Any]] = []
        seen_c = set()
        for e in report["non_main_items"]:
            if e["uid"] not in seen_c:
                seen_c.add(e["uid"])
                candidate_items.append(e)
        for dup_list in report["duplicates"].values():
            for e in dup_list[1:]:
                if e["uid"] not in seen_c:
                    seen_c.add(e["uid"])
                    candidate_items.append(e)

        btn_row = tk.Frame(body, bg=THEME["bg"])
        btn_row.pack(fill="x", side="bottom", pady=(12, 0))

        create_tv_button(
            btn_row,
            text="確認並套用設定",
            command=self._on_confirm,
            variant="primary",
            padx=20,
            pady=8,
            font_size=11,
            bold=True,
        ).pack(side="right", padx=(10, 0))

        if candidate_items:
            create_tv_button(
                btn_row,
                text="全選排除非正片",
                command=self._select_all_non_main,
                variant="tonal",
                padx=14,
                pady=8,
                font_size=10,
                bold=True,
            ).pack(side="left")

            create_tv_button(
                btn_row,
                text="全部保留（不排除）",
                command=self._clear_all,
                variant="tonal",
                padx=14,
                pady=8,
                font_size=10,
                bold=True,
            ).pack(side="left", padx=(8, 0))

        # 頂部摘要卡片
        summary_frame = tk.Frame(body, bg=THEME["hero_bg"], padx=16, pady=12, highlightbackground=THEME["border"], highlightthickness=1)
        summary_frame.pack(fill="x", pady=(0, 14))

        ep_range = f"第 {report['min_ep']} ~ {report['max_ep']} 集" if report["max_ep"] else "無可識別集數"
        summary_text = (
            f"共讀取 {len(episodes)} 個項目（涵蓋範圍：{ep_range}）   ·   "
            f"缺集：{len(report['missing_nums'])}   ·   "
            f"重複集數：{len(report['duplicates'])}   ·   "
            f"多集合一：{len(report['combined_items'])}   ·   "
            f"非正片/未識別：{len(report['non_main_items'])}"
        )
        tk.Label(
            summary_frame,
            text=summary_text,
            bg=THEME["hero_bg"],
            fg=THEME["warning"] if report["has_anomalies"] else THEME["success"],
            font=(FONT_FAMILY, 11, "bold"),
            anchor="w",
            wraplength=750,
            justify="left",
        ).pack(fill="x")

        # 上半部：詳細文字報告（缺集 / 重複 / 兩集合一）
        tk.Label(body, text="異常明細摘要", bg=THEME["bg"], fg=THEME["text_muted"], font=(FONT_FAMILY, 10, "bold")).pack(anchor="w")
        report_box_frame = tk.Frame(body, bg=THEME["surface"], highlightbackground=THEME["border"], highlightthickness=1)
        report_box_frame.pack(fill="both", expand=True, pady=(6, 12))

        txt = tk.Text(
            report_box_frame,
            bg=THEME["surface"],
            fg=THEME["text"],
            font=(FONT_FAMILY, 10),
            relief="flat",
            wrap="word",
            height=11,
            padx=12,
            pady=10,
            spacing2=3,
        )
        sb1 = ttk.Scrollbar(report_box_frame, orient="vertical", command=txt.yview, style="GTV.Vertical.TScrollbar")
        txt.configure(yscrollcommand=sb1.set)
        sb1.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)

        lines: List[str] = []
        if not report["has_anomalies"]:
            lines.append("✅ 太棒了！未偵測到缺集、重複、兩集合一或非正片項目。")
        else:
            if report["missing_ranges"]:
                lines.append(f"【缺集（共 {len(report['missing_nums'])} 集）】")
                lines.append("  " + "、".join(report["missing_ranges"]))
                lines.append("")
            else:
                lines.append("【缺集】無缺集\n")

            if report["duplicates"]:
                lines.append(f"【重複集數（共 {len(report['duplicates'])} 個集號重複）】")
                for num, dup_eps in report["duplicates"].items():
                    titles = " / ".join(f"[#{e['index']}] {e['title']}" for e in dup_eps)
                    lines.append(f"  第 {num} 集：{titles}")
                lines.append("")
            else:
                lines.append("【重複集數】無重複\n")

            if report["combined_items"]:
                lines.append(f"【兩集合一 / 多集合一（共 {len(report['combined_items'])} 項）】")
                for e in report["combined_items"]:
                    lines.append(f"  [#{e['index']}] 第 {e['ep_start']}-{e['ep_end']} 集：{e['title']}")
                lines.append("")
            else:
                lines.append("【兩集合一 / 多集合一】無\n")

            if report["non_main_items"]:
                lines.append(f"【非正片 / 未識別集數（共 {len(report['non_main_items'])} 項）】")
                for e in report["non_main_items"]:
                    lines.append(f"  [#{e['index']}] {e['title']}  （{e.get('note', '')}）")

        txt.insert("1.0", "\n".join(lines))
        txt.configure(state="disabled")

        # 下半部：可勾選排除項目（列出非正片與重複項目供快速排除）
        excluded_set = set(excluded_uids)
        if candidate_items:
            tk.Label(
                body,
                text="勾選要「排除不播放」的項目（取消勾選則保留在播放清單中）",
                bg=THEME["bg"],
                fg=THEME["text_muted"],
                font=(FONT_FAMILY, 10, "bold"),
            ).pack(anchor="w")

            list_container = tk.Frame(body, bg=THEME["surface"], highlightbackground=THEME["border"], highlightthickness=1)
            list_container.pack(fill="both", expand=True, pady=(6, 0))

            canvas = tk.Canvas(list_container, bg=THEME["surface"], highlightthickness=0, height=130)
            sb2 = ttk.Scrollbar(list_container, orient="vertical", command=canvas.yview, style="GTV.Vertical.TScrollbar")
            inner = tk.Frame(canvas, bg=THEME["surface"])
            inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
            canvas.create_window((0, 0), window=inner, anchor="nw")
            canvas.configure(yscrollcommand=sb2.set)
            sb2.pack(side="right", fill="y")
            canvas.pack(side="left", fill="both", expand=True)

            for e in candidate_items:
                uid = e["uid"]
                var = tk.BooleanVar(value=(uid in excluded_set))
                self.check_vars[uid] = var
                tag = "非正片/未識別" if e.get("is_non_main") else "重複項目"
                lbl = f"[{tag}] #{e['index']}  {e['title']}"
                if e.get("note"):
                    lbl += f"  ({e['note']})"
                tk.Checkbutton(
                    inner,
                    text=lbl,
                    variable=var,
                    bg=THEME["surface"],
                    fg=THEME["text"],
                    selectcolor=THEME["bg"],
                    activebackground=THEME["surface"],
                    activeforeground=THEME["text"],
                    anchor="w",
                    font=(FONT_FAMILY, 10),
                ).pack(fill="x", padx=10, pady=4)

        self._candidate_items = candidate_items
        self._base_excluded = excluded_set - set(self.check_vars.keys())
        self.bind("<Escape>", lambda e: self._on_confirm())
        self.wait_window()

    def _select_all_non_main(self) -> None:
        for e in self._candidate_items:
            if e.get("is_non_main") and e["uid"] in self.check_vars:
                self.check_vars[e["uid"]].set(True)

    def _clear_all(self) -> None:
        for var in self.check_vars.values():
            var.set(False)

    def _on_confirm(self) -> None:
        final_excluded = set(self._base_excluded)
        for uid, var in self.check_vars.items():
            if var.get():
                final_excluded.add(uid)
        self.result_excluded = list(final_excluded)
        self.destroy()


class LoginHelperModal(BaseModal):
    """協助使用者於持久化瀏覽器設定檔中登入 Bilibili / YouTube 與安裝擴充插件。"""

    def __init__(
        self,
        parent: tk.Misc,
        on_open_url: Callable[[str], None],
        on_open_extensions: Callable[[], None],
    ) -> None:
        super().__init__(parent, "🔑 登入帳號與擴充插件", width=580, height=450)
        self.on_open_url = on_open_url
        self.on_open_extensions = on_open_extensions
        self.resizable(False, False)

        body = tk.Frame(self, bg=THEME["bg"], padx=24, pady=20)
        body.pack(fill="both", expand=True)

        create_tv_button(
            body,
            text="完成關閉",
            command=self.destroy,
            variant="tonal",
            padx=20,
            pady=8,
            font_size=11,
            bold=True,
        ).pack(side="bottom", anchor="e", pady=(12, 0))

        # 區塊 1：網站帳號
        card1 = tk.Frame(body, bg=THEME["surface"], padx=16, pady=14, highlightbackground=THEME["border"], highlightthickness=1)
        card1.pack(fill="x", pady=(0, 12))

        tk.Label(
            card1,
            text="保留網站登入狀態（高畫質 / 會員 / 同步紀錄）",
            bg=THEME["surface"],
            fg=THEME["text"],
            font=(FONT_FAMILY, 11, "bold"),
        ).pack(anchor="w", pady=(0, 4))

        tk.Label(
            card1,
            text="登入一次後會自動保存在 browser_profile 資料夾中，之後無須重複登入。",
            bg=THEME["surface"],
            fg=THEME["text_muted"],
            font=(FONT_FAMILY, 10),
            justify="left",
            wraplength=495,
        ).pack(anchor="w", pady=(0, 10))

        btn_frame = tk.Frame(card1, bg=THEME["surface"])
        btn_frame.pack(fill="x")

        bili_btn = tk.Button(
            btn_frame,
            text="登入 Bilibili (B站)",
            command=lambda: self._open("https://www.bilibili.com/"),
            bg="#00A1D6",
            fg="#FFFFFF",
            activebackground="#17B5E8",
            activeforeground="#FFFFFF",
            relief="flat",
            bd=0,
            padx=14,
            pady=8,
            font=(FONT_FAMILY, 11, "bold"),
            cursor="hand2",
        )
        bind_button_hover(bili_btn, "#00A1D6", "#17B5E8")
        bili_btn.pack(side="left", expand=True, fill="x", padx=(0, 6))

        yt_btn = tk.Button(
            btn_frame,
            text="登入 YouTube",
            command=lambda: self._open("https://www.youtube.com/"),
            bg="#D93025",
            fg="#FFFFFF",
            activebackground="#EA4335",
            activeforeground="#FFFFFF",
            relief="flat",
            bd=0,
            padx=14,
            pady=8,
            font=(FONT_FAMILY, 11, "bold"),
            cursor="hand2",
        )
        bind_button_hover(yt_btn, "#D93025", "#EA4335")
        yt_btn.pack(side="left", expand=True, fill="x", padx=(6, 0))

        # 區塊 2：擴充插件
        card2 = tk.Frame(body, bg=THEME["surface"], padx=16, pady=14, highlightbackground=THEME["border"], highlightthickness=1)
        card2.pack(fill="x")

        tk.Label(
            card2,
            text="安裝與管理瀏覽器插件（擴充功能）",
            bg=THEME["surface"],
            fg=THEME["text"],
            font=(FONT_FAMILY, 11, "bold"),
        ).pack(anchor="w", pady=(0, 4))

        tk.Label(
            card2,
            text="可直接從官方商店安裝擋廣告、字幕或畫質插件，安裝後會永久保留。",
            bg=THEME["surface"],
            fg=THEME["text_muted"],
            font=(FONT_FAMILY, 10),
            justify="left",
            wraplength=495,
        ).pack(anchor="w", pady=(0, 10))

        ext_row = tk.Frame(card2, bg=THEME["surface"])
        ext_row.pack(fill="x", pady=(0, 8))

        create_tv_button(
            ext_row,
            text="🧩 Edge 擴充商店",
            command=lambda: self._open("https://microsoftedge.microsoft.com/addons/Microsoft-Edge-Extensions-Home"),
            variant="primary",
            padx=12,
            pady=8,
            font_size=10,
            bold=True,
        ).pack(side="left", expand=True, fill="x", padx=(0, 6))

        create_tv_button(
            ext_row,
            text="🧩 Chrome 擴充商店",
            command=lambda: self._open("https://chromewebstore.google.com/"),
            variant="primary",
            padx=12,
            pady=8,
            font_size=10,
            bold=True,
        ).pack(side="left", expand=True, fill="x", padx=(6, 0))

        create_tv_button(
            card2,
            text="⚙️ 開啟擴充功能管理頁（管理 / 停用已安裝的插件）",
            command=self.on_open_extensions,
            variant="tonal",
            padx=12,
            pady=8,
            font_size=10,
            bold=True,
        ).pack(fill="x")

        self.bind("<Escape>", lambda e: self.destroy())

    def _open(self, url: str) -> None:
        self.on_open_url(url)


class EpisodeFolderModal(BaseModal):
    """
    Apple TV 資料夾展開視窗（Liquid Glass 置中磨砂玻璃面板）：
    用於檢視與雙擊指定清單的完整集數，保持首頁純淨零資訊雜訊。
    """

    def __init__(
        self,
        parent: tk.Misc,
        playlist_name: str,
        mode_label: str,
        stats: Dict[str, int],
        episodes: List[Dict[str, Any]],
        watched_uids: set,
        excluded_uids: set,
        playing_uid: Optional[str],
        on_play_episode: Callable[[Dict[str, Any]], None],
        on_open_anomaly: Callable[[], None],
        on_refresh: Callable[[], None],
        on_closed: Callable[[], None],
    ) -> None:
        super().__init__(parent, f"📂 {playlist_name}", width=860, height=610)
        self.minsize(660, 460)
        self._on_play_episode = on_play_episode
        self._on_closed = on_closed
        self._all_episodes = list(episodes)
        self._watched_uids = set(watched_uids)
        self._excluded_uids = set(excluded_uids)
        self._playing_uid = playing_uid
        self._tree_uid_map: Dict[str, Dict[str, Any]] = {}

        body = tk.Frame(self, bg=THEME["bg"], padx=24, pady=18)
        body.pack(fill="both", expand=True)

        # 頂部玻璃標題與資訊膠囊
        top_row = tk.Frame(body, bg=THEME["bg"])
        top_row.pack(fill="x", pady=(0, 12))

        title_col = tk.Frame(top_row, bg=THEME["bg"])
        title_col.pack(side="left", fill="x", expand=True)

        tk.Label(
            title_col,
            text=playlist_name,
            bg=THEME["bg"],
            fg=THEME["text"],
            font=(FONT_FAMILY, 17, "bold"),
            anchor="w",
        ).pack(fill="x")

        self.meta_lbl = tk.Label(
            title_col,
            text=(
                f"{mode_label}  ·  共 {stats['total']} 集  ·  "
                f"已看 {stats['watched']} 集  ·  剩餘未看 {stats['remaining']} 集  ·  雙擊任一集直接播放"
            ),
            bg=THEME["bg"],
            fg=THEME["text_muted"],
            font=(FONT_FAMILY, 10),
            anchor="w",
        )
        self.meta_lbl.pack(fill="x", pady=(4, 0))

        # 頂部右側快捷玻璃按鈕
        top_btns = tk.Frame(top_row, bg=THEME["bg"])
        top_btns.pack(side="right")
        create_tv_button(
            top_btns,
            text="🔍 集數檢查",
            command=lambda: self._close_and_run(on_open_anomaly),
            variant="tonal",
            padx=14,
            pady=7,
            font_size=10,
            bold=True,
        ).pack(side="left", padx=(0, 6))
        create_tv_button(
            top_btns,
            text="🔄 重新整理",
            command=lambda: self._close_and_run(on_refresh),
            variant="tonal",
            padx=14,
            pady=7,
            font_size=10,
            bold=True,
        ).pack(side="left")

        # 底部操作列（先固定，防止高 DPI 擠出畫面）
        bottom_row = tk.Frame(body, bg=THEME["bg"])
        bottom_row.pack(fill="x", side="bottom", pady=(12, 0))

        create_tv_button(
            bottom_row,
            text="▶ 播放選中集數",
            command=self._play_selected,
            variant="primary",
            padx=22,
            pady=8,
            font_size=11,
            bold=True,
        ).pack(side="left")

        create_tv_button(
            bottom_row,
            text="關閉資料夾",
            command=self._close,
            variant="tonal",
            padx=18,
            pady=8,
            font_size=11,
            bold=True,
        ).pack(side="right")

        # 磨砂玻璃集數表格容器
        table_card = tk.Frame(
            body,
            bg=THEME["surface"],
            highlightbackground=THEME["border"],
            highlightthickness=1,
        )
        table_card.pack(fill="both", expand=True)

        cols = ("idx", "ep_num", "title", "status")
        self.tree = ttk.Treeview(table_card, columns=cols, show="headings", selectmode="browse")
        self.tree.heading("idx", text="序號")
        self.tree.heading("ep_num", text="集數")
        self.tree.heading("title", text="標題")
        self.tree.heading("status", text="狀態")

        self.tree.column("idx", width=62, anchor="center", stretch=False)
        self.tree.column("ep_num", width=96, anchor="center", stretch=False)
        self.tree.column("title", width=480, anchor="w", stretch=True)
        self.tree.column("status", width=110, anchor="center", stretch=False)

        self.tree.tag_configure("even", background=THEME["row_even"], foreground=THEME["text"])
        self.tree.tag_configure("odd", background=THEME["row_odd"], foreground=THEME["text"])
        self.tree.tag_configure("watched", background=THEME["row_even"], foreground=THEME["success"])
        self.tree.tag_configure("playing", background=THEME["badge_bg"], foreground=THEME["accent"])
        self.tree.tag_configure("excluded", background=THEME["bg_deep"], foreground=THEME["text_subtle"])

        sb = ttk.Scrollbar(table_card, orient="vertical", command=self.tree.yview, style="GTV.Vertical.TScrollbar")
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda _e: self._play_selected())

        self.populate(episodes, watched_uids, excluded_uids, playing_uid, stats, mode_label)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())
        self.bind("<Return>", lambda _e: self._play_selected())

    def populate(
        self,
        episodes: List[Dict[str, Any]],
        watched_uids: set,
        excluded_uids: set,
        playing_uid: Optional[str],
        stats: Dict[str, int],
        mode_label: str,
    ) -> None:
        self._all_episodes = list(episodes)
        self._watched_uids = set(watched_uids)
        self._excluded_uids = set(excluded_uids)
        self._playing_uid = playing_uid
        self._tree_uid_map.clear()

        self.meta_lbl.config(
            text=(
                f"{mode_label}  ·  共 {stats['total']} 集  ·  "
                f"已看 {stats['watched']} 集  ·  剩餘未看 {stats['remaining']} 集  ·  雙擊任一集直接播放"
            )
        )

        for row in self.tree.get_children():
            self.tree.delete(row)

        for row_idx, ep in enumerate(episodes):
            uid = ep["uid"]
            if ep.get("ep_start") is not None:
                if ep.get("is_combined") and ep.get("ep_end"):
                    ep_num_str = f"第 {ep['ep_start']}-{ep['ep_end']} 集"
                else:
                    ep_num_str = f"第 {ep['ep_start']} 集"
            else:
                ep_num_str = "未識別"

            base_tag = "even" if row_idx % 2 == 0 else "odd"
            if uid in excluded_uids:
                status_str = "🚫 已排除"
                row_tag = "excluded"
            elif playing_uid and playing_uid == uid:
                status_str = "▶ 播放中"
                row_tag = "playing"
            elif uid in watched_uids:
                status_str = "✓ 已看過"
                row_tag = "watched"
            else:
                status_str = "未看"
                row_tag = base_tag

            iid = self.tree.insert(
                "",
                "end",
                values=(ep.get("index", ""), ep_num_str, ep["title"], status_str),
                tags=(row_tag,),
            )
            self._tree_uid_map[iid] = ep

    def _play_selected(self) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        ep = self._tree_uid_map.get(sel[0])
        if not ep:
            return
        self._close()
        self._on_play_episode(ep)

    def _close_and_run(self, fn: Callable[[], None]) -> None:
        self._close()
        fn()

    def _close(self) -> None:
        try:
            self._on_closed()
        except Exception:
            pass
        if self.winfo_exists():
            self.destroy()


class ControlCenterModal(BaseModal):
    """
    Apple TV 風格浮動控制中心（Liquid Glass 壓暗磨砂玻璃浮層）：
    集中放置帳號與插件、目前清單管理與個人化外觀設定（桌布、時鐘、磁貼名稱、焦點樣式）。
    """

    def __init__(
        self,
        parent: tk.Misc,
        playlist_name: str,
        ui_prefs: Dict[str, Any],
        always_on_top_var: tk.BooleanVar,
        on_pref_change: Callable[[str, Any], None],
        on_toggle_topmost: Callable[[], None],
        actions: Dict[str, Callable[[], None]],
    ) -> None:
        super().__init__(parent, "控制中心", width=470, height=675)
        self.resizable(False, False)
        self._actions = actions
        self._on_pref_change = on_pref_change
        self._ui_prefs = dict(ui_prefs)

        # 錨定於主視窗右上角，呼應 tvOS 控制中心位置
        try:
            parent.update_idletasks()
            sh = parent.winfo_screenheight()
            px = parent.winfo_rootx() + parent.winfo_width() - 470 - 24
            py = parent.winfo_rooty() + 64
            py = max(20, min(py, max(20, sh - 715)))
            self.geometry(f"470x675+{max(20, px)}+{py}")
        except Exception:
            pass

        body = tk.Frame(self, bg=THEME["bg"], padx=20, pady=16)
        body.pack(fill="both", expand=True)

        # 標題列
        hdr = tk.Frame(body, bg=THEME["bg"])
        hdr.pack(fill="x", pady=(0, 12))
        tk.Label(
            hdr,
            text="控制中心",
            bg=THEME["bg"],
            fg=THEME["text"],
            font=(FONT_FAMILY, 17, "bold"),
        ).pack(side="left")
        create_tv_button(
            hdr,
            text="完成",
            command=self.destroy,
            variant="tonal",
            padx=16,
            pady=5,
            font_size=10,
            bold=True,
        ).pack(side="right")

        # 區塊 1：目前清單管理
        sec1 = tk.Frame(body, bg=THEME["surface"], padx=14, pady=12, highlightbackground=THEME["border"], highlightthickness=1)
        sec1.pack(fill="x", pady=(0, 10))
        tk.Label(
            sec1,
            text=f"目前清單：{playlist_name}",
            bg=THEME["surface"],
            fg=THEME["text_muted"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        r1 = tk.Frame(sec1, bg=THEME["surface"])
        r1.pack(fill="x", pady=(0, 6))
        create_tv_button(r1, "＋ 新增清單", lambda: self._run("add"), variant="primary", padx=8, pady=7, font_size=10, bold=True).pack(side="left", expand=True, fill="x", padx=(0, 4))
        create_tv_button(r1, "✎ 編輯/加網址", lambda: self._run("edit"), variant="tonal", padx=8, pady=7, font_size=10, bold=True).pack(side="left", expand=True, fill="x", padx=(4, 0))

        r2 = tk.Frame(sec1, bg=THEME["surface"])
        r2.pack(fill="x", pady=(0, 6))
        create_tv_button(r2, "🔄 重新整理", lambda: self._run("refresh"), variant="tonal", padx=8, pady=7, font_size=10, bold=True).pack(side="left", expand=True, fill="x", padx=(0, 4))
        create_tv_button(r2, "🔍 集數檢查", lambda: self._run("anomaly"), variant="tonal", padx=8, pady=7, font_size=10, bold=True).pack(side="left", expand=True, fill="x", padx=(4, 0))

        r3 = tk.Frame(sec1, bg=THEME["surface"])
        r3.pack(fill="x")
        create_tv_button(r3, "♻️ 重置模式紀錄", lambda: self._run("reset"), variant="warning", padx=8, pady=7, font_size=10, bold=True).pack(side="left", expand=True, fill="x", padx=(0, 4))
        create_tv_button(r3, "🗑 刪除清單", lambda: self._run("delete"), variant="danger", padx=8, pady=7, font_size=10, bold=True).pack(side="left", expand=True, fill="x", padx=(4, 0))

        # 區塊 2：帳號與瀏覽器插件
        sec2 = tk.Frame(body, bg=THEME["surface"], padx=14, pady=12, highlightbackground=THEME["border"], highlightthickness=1)
        sec2.pack(fill="x", pady=(0, 10))
        tk.Label(
            sec2,
            text="帳號與瀏覽器擴充插件",
            bg=THEME["surface"],
            fg=THEME["text_muted"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))
        create_tv_button(
            sec2,
            text="🔑 登入 B站 / YouTube 與擴充商店",
            command=lambda: self._run("login"),
            variant="tonal",
            padx=12,
            pady=8,
            font_size=10,
            bold=True,
        ).pack(fill="x")

        # 區塊 3：桌面個人化（純外觀設定）
        sec3 = tk.Frame(body, bg=THEME["surface"], padx=14, pady=12, highlightbackground=THEME["border"], highlightthickness=1)
        sec3.pack(fill="x")
        tk.Label(
            sec3,
            text="桌面個人化（tvOS 風格）",
            bg=THEME["surface"],
            fg=THEME["text_muted"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        self._pref_buttons: Dict[str, Dict[Any, tk.Button]] = {}

        self._build_pref_row(
            sec3,
            "風景桌布",
            "wallpaper",
            [(k, v["label"]) for k, v in WALLPAPER_PRESETS.items()],
        )
        self._build_pref_row(
            sec3,
            "時鐘大小",
            "clock_size",
            [("normal", "標準"), ("large", "大字"), ("hidden", "隱藏")],
        )
        self._build_pref_row(
            sec3,
            "時鐘位置",
            "clock_pos",
            [("left", "左上"), ("center", "置中")],
        )
        self._build_pref_row(
            sec3,
            "磁貼名稱",
            "show_tile_names",
            [(True, "顯示"), (False, "隱藏")],
        )
        self._build_pref_row(
            sec3,
            "焦點樣式",
            "focus_style",
            [("white_ring", "純白光框"), ("glass_glow", "液態柔光")],
        )

        tk.Checkbutton(
            sec3,
            text="📌 遙控器視窗保持最上層",
            variable=always_on_top_var,
            command=on_toggle_topmost,
            bg=THEME["surface"],
            fg=THEME["text"],
            selectcolor=THEME["bg_deep"],
            activebackground=THEME["surface"],
            activeforeground=THEME["text"],
            font=(FONT_FAMILY, 10),
        ).pack(anchor="w", pady=(8, 0))

        self._refresh_pref_button_styles()
        self.bind("<Escape>", lambda _e: self.destroy())

    def _build_pref_row(
        self,
        parent: tk.Misc,
        label: str,
        key: str,
        options: List[Tuple[Any, str]],
    ) -> None:
        row = tk.Frame(parent, bg=THEME["surface"])
        row.pack(fill="x", pady=4)
        tk.Label(
            row,
            text=label,
            bg=THEME["surface"],
            fg=THEME["text"],
            font=(FONT_FAMILY, 10),
            width=8,
            anchor="w",
        ).pack(side="left")

        btn_map: Dict[Any, tk.Button] = {}
        for val, text in options:
            btn = tk.Button(
                row,
                text=text,
                command=lambda k=key, v=val: self._set_pref(k, v),
                relief="flat",
                bd=0,
                padx=10,
                pady=5,
                font=(FONT_FAMILY, 10, "bold"),
                cursor="hand2",
                highlightthickness=1,
            )
            btn.pack(side="left", expand=True, fill="x", padx=2)
            btn_map[val] = btn
        self._pref_buttons[key] = btn_map

    def _set_pref(self, key: str, val: Any) -> None:
        self._ui_prefs[key] = val
        self._refresh_pref_button_styles()
        self._on_pref_change(key, val)

    def _refresh_pref_button_styles(self) -> None:
        for key, btn_map in self._pref_buttons.items():
            cur = self._ui_prefs.get(key)
            for val, btn in btn_map.items():
                if val == cur:
                    btn.configure(
                        bg=THEME["cta_bg"],
                        fg=THEME["cta_fg"],
                        activebackground=THEME["cta_hover"],
                        activeforeground=THEME["cta_fg"],
                        highlightbackground=THEME["focus_ring"],
                    )
                else:
                    btn.configure(
                        bg=THEME["surface_alt"],
                        fg=THEME["text_muted"],
                        activebackground=THEME["surface_hover"],
                        activeforeground=THEME["text"],
                        highlightbackground=THEME["border"],
                    )

    def _run(self, key: str) -> None:
        fn = self._actions.get(key)
        self.destroy()
        if fn:
            fn()


# =============================================================================
# 7. 主應用程式介面（Apple TV Liquid Glass 桌面 + 浮動遙控器雙視圖）
# =============================================================================

def format_seconds(sec: float) -> str:
    s = max(0, int(sec))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


class TVPlayerApp:
    """Windows 桌面電視模式萬用影片播放器主程式。"""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        resolve_ui_fonts(self.root)
        self.root.title(APP_TITLE)
        self.root.configure(bg=THEME["bg"])

        # 依螢幕解析度提供最適合的預設視窗大小，支援 1366×768 / 1600×900 / 1920×1080
        try:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            if sw >= 1600 and sh >= 900:
                init_w, init_h = 1360, 820
            elif sw >= 1280 and sh >= 720:
                init_w, init_h = 1200, 720
            else:
                init_w, init_h = 1120, 680
            ix = max(0, (sw - init_w) // 2)
            iy = max(0, (sh - init_h) // 2 - 16)
            self.root.geometry(f"{init_w}x{init_h}+{ix}+{iy}")
            self._saved_normal_geometry = f"{init_w}x{init_h}"
        except Exception:
            self.root.geometry("1200x720")
            self._saved_normal_geometry = "1200x720"

        self.root.minsize(900, 600)
        apply_dark_titlebar(self.root)

        self.data_mgr = DataManager(DATA_FILE)
        self.selected_playlist_id, initial_mode = self.data_mgr.get_last_selection()
        self.mode_var = tk.StringVar(value=initial_mode)
        self.always_on_top_var = tk.BooleanVar(
            value=bool(self.data_mgr.data["settings"].get("always_on_top", True))
        )
        saved_ui = self.data_mgr.data["settings"].get("ui_prefs", {})
        self.ui_prefs: Dict[str, Any] = {**DEFAULT_UI_PREFS, **(saved_ui if isinstance(saved_ui, dict) else {})}

        # 目前播放中的狀態
        self.is_playing = False
        self.is_remote_mode = False
        self.is_fetching = False
        self.current_episode: Optional[Dict[str, Any]] = None
        self.active_playlist_id: Optional[str] = None
        self.active_mode: Optional[str] = None

        # Apple TV 首頁 Canvas 互動與微動畫狀態
        self._sidebar_ids: List[str] = []
        self._canvas_hitboxes: List[Dict[str, Any]] = []
        self._hovered_hit_id: Optional[str] = None
        self._dock_first_idx: int = 0
        self._resize_after_id: Optional[str] = None
        self._clock_after_id: Optional[str] = None
        self._folder_modal: Optional[EpisodeFolderModal] = None
        self.start_btn = _CanvasButtonProxy(self._schedule_home_redraw)

        # 圖像快取、字型量測快取與流暢微動畫計時器
        self._img_cache: Dict[Any, Any] = {}
        self._active_photos: List[Any] = []
        self._font_cache: Dict[Tuple[str, int, str], tkfont.Font] = {}
        self._card_hover_t: Dict[str, float] = {}
        self._card_anim_id: Optional[str] = None
        self._card_anim_active: bool = False
        self._card_slot_meta: Dict[str, Dict[str, Any]] = {}
        self._mode_order = (MODE_UNIQUE_RANDOM, MODE_FULL_RANDOM, MODE_SEQUENTIAL)
        self._mode_indicator_t: float = float(self._mode_order.index(initial_mode)) if initial_mode in self._mode_order else 0.0
        self._mode_anim_id: Optional[str] = None
        self._mode_anim_start: float = 0.0
        self._mode_anim_from: float = self._mode_indicator_t
        self._mode_anim_to: float = self._mode_indicator_t
        self._seg_geom: Optional[Dict[str, Any]] = None
        self._bg_ambient_cur: Optional[Tuple[float, float, float]] = None
        self._bg_ambient_from: Tuple[float, float, float] = (34.0, 62.0, 99.0)
        self._bg_ambient_to: Tuple[float, float, float] = (34.0, 62.0, 99.0)
        self._bg_anim_id: Optional[str] = None
        self._bg_anim_start: float = 0.0
        self._bg_last_key: Optional[Tuple[Any, ...]] = None
        self._bg_photo_ref: Any = None
        self._canvas_size: Tuple[int, int] = (1200, 690)
        self._card_last_click_time: float = 0.0

        # 啟動背景 Playwright 播放引擎
        threshold = float(self.data_mgr.data["settings"].get("watched_threshold", 0.90))
        self.worker = BrowserWorker(
            profile_dir=PROFILE_DIR,
            watched_threshold=threshold,
            on_progress=lambda p: self.root.after(0, self._on_progress_update, p),
            on_watched_threshold=lambda uid: self.root.after(0, self._on_watched_threshold, uid),
            on_episode_ended=lambda uid, ok: self.root.after(0, self._on_episode_ended, uid, ok),
            on_status=lambda msg: self.root.after(0, self._set_status, msg),
            on_error=lambda err: self.root.after(0, self._on_worker_error, err),
            on_browser_closed=lambda: self.root.after(0, self._on_browser_closed),
        )
        self.worker.start()

        self._configure_ttk_styles()
        self._build_ui()
        self._refresh_playlist_sidebar()
        self._render_selected_playlist()
        self._tick_clock()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # 啟動後自動檢查環境與預設清單
        self.root.after(250, self._on_startup_tasks)

    # --- 樣式設定 ---

    def _configure_ttk_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        style.configure(
            "Treeview",
            background=THEME["surface"],
            foreground=THEME["text"],
            fieldbackground=THEME["surface"],
            borderwidth=0,
            relief="flat",
            rowheight=42,
            font=(FONT_FAMILY, 10),
        )
        style.configure(
            "Treeview.Heading",
            background=THEME["bg_deep"],
            foreground=THEME["text_muted"],
            borderwidth=0,
            relief="flat",
            padding=(10, 10),
            font=(FONT_FAMILY, 10, "bold"),
        )
        style.map(
            "Treeview.Heading",
            background=[("active", THEME["surface_alt"])],
            foreground=[("active", THEME["text"])],
        )
        style.map(
            "Treeview",
            background=[("selected", THEME["surface_hover"])],
            foreground=[("selected", THEME["text"])],
        )
        style.configure(
            "GTV.Vertical.TScrollbar",
            background=THEME["surface_alt"],
            troughcolor=THEME["surface"],
            bordercolor=THEME["surface"],
            arrowcolor=THEME["text_muted"],
            relief="flat",
            width=10,
        )
        style.map(
            "GTV.Vertical.TScrollbar",
            background=[("active", THEME["surface_hover"])],
        )
        style.configure(
            "TV.Horizontal.TProgressbar",
            troughcolor="#1B2434",
            background="#F5F7FB",
            bordercolor="#1B2434",
            lightcolor="#F5F7FB",
            darkcolor="#F5F7FB",
            thickness=5,
        )

    # --- 建構雙視圖 UI ---

    def _build_ui(self) -> None:
        # 頂部極細微光線（低調不搶焦點）
        tk.Frame(self.root, bg="#1B2536", height=1).pack(fill="x", side="top")
        # 共用底部狀態列（極簡低存在感深黑底條，提升文字清晰度與可讀對比）
        self.status_bar = tk.Frame(self.root, bg=THEME["bg_deep"], height=30)
        self.status_bar.pack(side="bottom", fill="x")
        tk.Frame(self.status_bar, bg="#121824", height=1).pack(fill="x", side="top")
        self.status_label = tk.Label(
            self.status_bar,
            text="準備就緒",
            bg=THEME["bg_deep"],
            fg=THEME["text_subtle"],
            font=(FONT_FAMILY, 10),
            anchor="w",
            padx=20,
            pady=4,
        )
        self.status_label.pack(side="left", fill="x", expand=True)

        # 主容器（切換「Apple TV 電影級首頁」與「浮動遙控器模式」）
        self.main_container = tk.Frame(self.root, bg=THEME["bg"])
        self.main_container.pack(fill="both", expand=True)

        self._build_launcher_view()
        self._build_remote_view()
        self.launcher_frame.pack(fill="both", expand=True)

    def _build_launcher_view(self) -> None:
        """
        建立 Apple TV (tvOS) 風格沉浸式電影串流首頁：
        全螢幕電影感環境背景 + 極簡透明頂部導覽列 + Hero Banner 焦點專區 +
        Apple TV Segmented Control + 左對齊橫向 16:9 電影海報卡片列。
        """
        self.launcher_frame = tk.Frame(self.main_container, bg=THEME["bg"])
        self.home_canvas = tk.Canvas(
            self.launcher_frame,
            bg=THEME["bg"],
            highlightthickness=0,
            bd=0,
        )
        self.home_canvas.pack(fill="both", expand=True)

        self.home_canvas.bind("<Configure>", self._on_home_canvas_configure)
        self.home_canvas.bind("<Motion>", self._on_home_canvas_motion)
        self.home_canvas.bind("<Leave>", self._on_home_canvas_leave)
        self.home_canvas.bind("<Button-1>", self._on_home_canvas_click)
        self.home_canvas.bind("<Double-Button-1>", self._on_home_canvas_double_click)
        self.home_canvas.bind("<MouseWheel>", self._on_dock_wheel)

        # 保留鍵盤左右切換清單、上鍵開控制中心操作
        self.root.bind("<Left>", self._on_key_left)
        self.root.bind("<Right>", self._on_key_right)
        self.root.bind("<Up>", self._on_key_up)

    # --- 字型與快取輔助 ---

    def _get_font(self, family: str, px_size: int, weight: str = "normal") -> tkfont.Font:
        """快取像素單位字型物件（負值 px 可跨 Windows 100%/125%/150%/175% DPI 精確排版不重疊，最小 12px）。"""
        key = (family, -max(12, int(px_size)), weight)
        fnt = self._font_cache.get(key)
        if fnt is None:
            fnt = tkfont.Font(root=self.root, family=family, size=key[1], weight=weight)
            self._font_cache[key] = fnt
        return fnt

    def _measure_px(self, text: str, family: str, px_size: int, weight: str = "normal") -> int:
        return int(self._get_font(family, px_size, weight).measure(text or ""))

    def _line_height_px(self, family: str, px_size: int, weight: str = "normal") -> int:
        m = self._get_font(family, px_size, weight).metrics()
        return int(m.get("linespace", px_size * 1.3))

    def _ascent_px(self, family: str, px_size: int, weight: str = "normal") -> int:
        return int(self._get_font(family, px_size, weight).metrics().get("ascent", px_size))

    def _cache_get(self, key: Any) -> Any:
        return self._img_cache.get(key)

    def _cache_put(self, key: Any, val: Any, limit: int = 128) -> Any:
        if len(self._img_cache) >= limit:
            # 移除最舊的 24 筆快取避免記憶體膨脹
            for old_key in list(self._img_cache.keys())[:24]:
                self._img_cache.pop(old_key, None)
        self._img_cache[key] = val
        return val

    def _get_pill_photo(
        self,
        w: int,
        h: int,
        r: float,
        fill_top: Tuple[int, int, int, int],
        fill_bottom: Tuple[int, int, int, int],
        border_color: Tuple[int, int, int, int],
        border_width: float = 1.0,
        top_highlight: Tuple[int, int, int, int] = (255, 255, 255, 42),
    ) -> Optional[tk.PhotoImage]:
        key = ("pill", int(w), int(h), round(r, 1), fill_top, fill_bottom, border_color, round(border_width, 2), top_highlight)
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        png = _build_rounded_glass_png(w, h, r, fill_top, fill_bottom, border_color, border_width, top_highlight)
        photo = _png_bytes_to_photo(png)
        if photo is not None:
            self._cache_put(key, photo)
        return photo

    def _get_shadow_photo(
        self,
        w: int,
        h: int,
        r: float,
        spread: int = 18,
        max_alpha: int = 140,
        y_offset: int = 6,
    ) -> Optional[tk.PhotoImage]:
        key = ("shadow", int(w), int(h), round(r, 1), int(spread), int(max_alpha), int(y_offset))
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        png = _build_soft_shadow_png(w, h, r, spread, max_alpha, y_offset)
        photo = _png_bytes_to_photo(png)
        if photo is not None:
            self._cache_put(key, photo)
        return photo

    def _get_card_photo(
        self,
        w: int,
        h: int,
        r: float,
        palette_idx: int,
        bright_boost: float,
        border_hex: str,
        border_alpha: int,
        border_width: float,
        cover_path: Optional[Path] = None,
    ) -> Optional[tk.PhotoImage]:
        cover_sig = ""
        if cover_path is not None:
            try:
                cover_sig = f"{cover_path}:{int(cover_path.stat().st_mtime)}"
            except Exception:
                cover_sig = str(cover_path)
        key = (
            "card", int(w), int(h), round(r, 1), palette_idx,
            int(round(bright_boost)), border_hex, int(border_alpha),
            round(border_width, 2), cover_sig,
        )
        cached = self._cache_get(key)
        if cached is not None:
            return cached

        photo: Optional[tk.PhotoImage] = None
        if cover_path is not None:
            photo = _build_cover_card_photo(cover_path, w, h, r, bright_boost, border_hex, border_alpha, border_width)
        if photo is None:
            top_hex, bot_hex, accent_hex = TILE_PALETTES[palette_idx % len(TILE_PALETTES)]
            png = _build_poster_card_png(w, h, r, top_hex, bot_hex, accent_hex, bright_boost, border_hex, border_alpha, border_width)
            photo = _png_bytes_to_photo(png)
        if photo is not None:
            self._cache_put(key, photo)
        return photo

    def _compute_target_ambient_rgb(self, preset_key: str, pl_idx: int) -> Tuple[float, float, float]:
        """依據目前桌布主題與選中清單調性融合柔和的環境主光色。"""
        preset = WALLPAPER_PRESETS.get(preset_key, WALLPAPER_PRESETS["twilight_fjord"])
        pr, pg, pb = _hex_to_rgb(preset.get("ambient", "#223E63"))
        if pl_idx >= 0:
            pal_hex = TILE_PALETTES[pl_idx % len(TILE_PALETTES)][0]
            tr, tg, tb = _hex_to_rgb(pal_hex)
            # 溫和混合 38% 清單色調，讓切換清單時有電影氛圍呼吸變化但不花俏
            return (
                pr * 0.62 + tr * 1.12 * 0.38,
                pg * 0.62 + tg * 1.12 * 0.38,
                pb * 0.62 + tb * 1.15 * 0.38,
            )
        return (float(pr), float(pg), float(pb))

    def _render_backdrop_layer(self, w: int, h: int, preset_key: str, ambient_rgb: Tuple[float, float, float], pl: Optional[Dict[str, Any]]) -> None:
        """繪製或更新全螢幕電影感背景層（支援真實封面模糊壓暗與純色深藍黑環境光暈）。"""
        c = self.home_canvas
        cover_path = _get_playlist_cover_path(pl)
        cover_sig = ""
        if cover_path is not None and _HAS_PIL:
            try:
                cover_sig = f"{cover_path}:{int(cover_path.stat().st_mtime)}"
            except Exception:
                cover_sig = str(cover_path)

        amb_key = (int(round(ambient_rgb[0] / 2.0)) * 2, int(round(ambient_rgb[1] / 2.0)) * 2, int(round(ambient_rgb[2] / 2.0)) * 2)
        bg_key = (preset_key, amb_key, w, h, cover_sig)

        if bg_key == self._bg_last_key and c.find_withtag("layer_bg"):
            return

        c.delete("layer_bg")
        self._bg_last_key = bg_key

        photo: Optional[tk.PhotoImage] = None
        if cover_path is not None and _HAS_PIL:
            photo = self._cache_get(("bg_cover", bg_key))
            if photo is None:
                photo = _build_cover_backdrop_photo(cover_path, w, h, preset_key)
                if photo is not None:
                    self._cache_put(("bg_cover", bg_key), photo, limit=16)

        if photo is None:
            cached = self._cache_get(("bg_amb", bg_key))
            if cached is not None:
                photo = cached
            else:
                png, zoom = _build_cinematic_backdrop_png(w, h, preset_key, ambient_rgb)
                base_img = _png_bytes_to_photo(png)
                if base_img is not None:
                    photo = base_img.zoom(zoom, zoom) if zoom > 1 else base_img
                    self._cache_put(("bg_amb", bg_key), photo, limit=24)

        if photo is not None:
            self._bg_photo_ref = photo
            c.create_image(0, 0, image=photo, anchor="nw", tags=("layer_bg",))
        else:
            draw_wallpaper_background(c, w, h, preset_key)
            c.addtag_withtag("layer_bg", "bg")

        c.tag_lower("layer_bg")

    def _start_bg_crossfade(self, target_rgb: Tuple[float, float, float]) -> None:
        """切換播放清單時平滑漸變背景環境光色（自然克制，240ms 完成）。"""
        if self._bg_anim_id is not None:
            try:
                self.root.after_cancel(self._bg_anim_id)
            except Exception:
                pass
            self._bg_anim_id = None

        if self._bg_ambient_cur is None:
            self._bg_ambient_cur = target_rgb
            return

        cur = self._bg_ambient_cur
        if abs(cur[0] - target_rgb[0]) + abs(cur[1] - target_rgb[1]) + abs(cur[2] - target_rgb[2]) < 4.0:
            self._bg_ambient_cur = target_rgb
            return

        self._bg_ambient_from = cur
        self._bg_ambient_to = target_rgb
        self._bg_anim_start = time.perf_counter()
        self._tick_bg_crossfade()

    def _tick_bg_crossfade(self) -> None:
        self._bg_anim_id = None
        if self.is_remote_mode or not hasattr(self, "home_canvas") or not self.home_canvas.winfo_exists():
            return
        duration = 0.24
        p = min(1.0, (time.perf_counter() - self._bg_anim_start) / duration)
        ease = 1.0 - (1.0 - p) ** 3
        cur = _lerp_rgb(self._bg_ambient_from, self._bg_ambient_to, ease)
        self._bg_ambient_cur = cur
        w, h = self._canvas_size
        preset_key = self.ui_prefs.get("wallpaper", "twilight_fjord")
        pl = self.data_mgr.get_playlist(self.selected_playlist_id)
        self._render_backdrop_layer(w, h, preset_key, cur, pl)
        if p < 1.0:
            self._bg_anim_id = self.root.after(20, self._tick_bg_crossfade)

    def _tick_clock(self) -> None:
        """每秒更新首頁懸浮數位時鐘與日期（不重繪整張畫布）。"""
        self._clock_after_id = None
        if not self.root.winfo_exists():
            return
        if not self.is_remote_mode and hasattr(self, "home_canvas") and self.home_canvas.winfo_exists():
            if self.ui_prefs.get("clock_size", "normal") != "hidden":
                now = datetime.now()
                time_str = now.strftime("%H:%M")
                weekday_names = ("週一", "週二", "週三", "週四", "週五", "週六", "週日")
                date_str = f"{now.month}月{now.day}日  {weekday_names[now.weekday()]}"
                for item_id in self.home_canvas.find_withtag("clock_time"):
                    self.home_canvas.itemconfigure(item_id, text=time_str)
                for item_id in self.home_canvas.find_withtag("clock_date"):
                    self.home_canvas.itemconfigure(item_id, text=date_str)
        self._clock_after_id = self.root.after(1000, self._tick_clock)

    def _on_home_canvas_configure(self, event: Any) -> None:
        w = max(320, int(event.width))
        h = max(240, int(event.height))
        if (w, h) != self._canvas_size:
            self._canvas_size = (w, h)
            self._schedule_home_redraw(delay_ms=25)

    def _schedule_home_redraw(self, delay_ms: int = 16) -> None:
        if self._resize_after_id is not None:
            try:
                self.root.after_cancel(self._resize_after_id)
            except Exception:
                pass
        self._resize_after_id = self.root.after(delay_ms, self._run_scheduled_redraw)

    def _run_scheduled_redraw(self) -> None:
        self._resize_after_id = None
        self._redraw_home_canvas()

    def _add_hitbox(
        self,
        hit_id: str,
        rect: Tuple[float, float, float, float],
        on_click: Optional[Callable[[], Any]] = None,
        on_double_click: Optional[Callable[[], Any]] = None,
        is_card: bool = False,
    ) -> None:
        self._canvas_hitboxes.append({
            "id": hit_id,
            "rect": rect,
            "on_click": on_click,
            "on_double_click": on_double_click,
            "is_card": is_card,
        })

    def _truncate_px(self, text: str, max_px: float, family: str, px_size: int, weight: str = "normal") -> str:
        if not text:
            return ""
        if self._measure_px(text, family, px_size, weight) <= max_px:
            return text
        ellipsis = "…"
        lo, hi = 0, len(text)
        best = ellipsis
        while lo <= hi:
            mid = (lo + hi) // 2
            cand = text[:mid].rstrip() + ellipsis
            if self._measure_px(cand, family, px_size, weight) <= max_px:
                best = cand
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def _wrap_text_lines(
        self,
        text: str,
        max_px: float,
        family: str,
        px_size: int,
        weight: str = "normal",
        max_lines: int = 2,
    ) -> List[str]:
        if not text:
            return [""]
        if self._measure_px(text, family, px_size, weight) <= max_px or max_lines <= 1:
            return [self._truncate_px(text, max_px, family, px_size, weight)]
        lines: List[str] = []
        rem = text.strip()
        while rem and len(lines) < max_lines:
            if len(lines) == max_lines - 1:
                lines.append(self._truncate_px(rem, max_px, family, px_size, weight))
                break
            if self._measure_px(rem, family, px_size, weight) <= max_px:
                lines.append(rem)
                break
            lo, hi = 1, len(rem)
            cut = 1
            while lo <= hi:
                mid = (lo + hi) // 2
                if self._measure_px(rem[:mid], family, px_size, weight) <= max_px:
                    cut = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
            lines.append(rem[:cut].rstrip())
            rem = rem[cut:].lstrip()
        return lines or [""]

    def _draw_capsule_button(
        self,
        hit_id: str,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        label: str,
        icon_name: Optional[str] = None,
        variant: str = "glass",
        font_px: int = 15,
        bold: bool = True,
        disabled: bool = False,
        on_click: Optional[Callable[[], Any]] = None,
    ) -> None:
        c = self.home_canvas
        is_hover = (self._hovered_hit_id == hit_id) and not disabled
        bx1, by1, bx2, by2 = float(x1), float(y1), float(x2), float(y2)
        if is_hover and variant == "primary":
            bx1 -= 2.0
            bx2 += 2.0
            by1 -= 1.0
            by2 += 1.0

        bw = max(16, int(round(bx2 - bx1)))
        bh = max(16, int(round(by2 - by1)))
        r = bh * 0.5

        if variant == "primary":
            if disabled:
                top_c, bot_c = (158, 166, 180, 235), (140, 148, 162, 235)
                brd_c, hl_c = (210, 218, 230, 120), (255, 255, 255, 40)
                fg = "#1E2532"
            elif is_hover:
                top_c, bot_c = (255, 255, 255, 255), (244, 247, 252, 255)
                brd_c, hl_c = (255, 255, 255, 220), (255, 255, 255, 90)
                fg = THEME["cta_fg"]
            else:
                top_c, bot_c = (247, 249, 253, 255), (233, 238, 246, 255)
                brd_c, hl_c = (255, 255, 255, 160), (255, 255, 255, 70)
                fg = THEME["cta_fg"]

            sh_photo = self._get_shadow_photo(bw, bh, r, spread=14, max_alpha=125 if is_hover else 95, y_offset=4)
            if sh_photo is not None:
                self._active_photos.append(sh_photo)
                c.create_image(bx1 - 14, by1 - 12, image=sh_photo, anchor="nw")
        elif variant == "success":
            if is_hover:
                top_c, bot_c = (44, 128, 84, 225), (30, 98, 63, 235)
                brd_c, hl_c = (135, 235, 174, 130), (255, 255, 255, 55)
            else:
                top_c, bot_c = (32, 102, 66, 205), (22, 76, 48, 220)
                brd_c, hl_c = (112, 218, 154, 90), (255, 255, 255, 36)
            fg = "#F4FFF8"
        elif variant == "nav":
            if is_hover:
                top_c, bot_c = (42, 54, 74, 185), (28, 38, 54, 200)
                brd_c, hl_c = (210, 224, 246, 95), (255, 255, 255, 50)
            else:
                top_c, bot_c = (26, 35, 50, 135), (16, 22, 34, 155)
                brd_c, hl_c = (176, 194, 222, 52), (255, 255, 255, 30)
            fg = "#FFFFFF" if is_hover else "#E6EDF8"
        else:
            if is_hover:
                top_c, bot_c = (46, 58, 80, 205), (32, 42, 60, 218)
                brd_c, hl_c = (216, 228, 248, 110), (255, 255, 255, 55)
            else:
                top_c, bot_c = (28, 37, 52, 168), (18, 25, 37, 188)
                brd_c, hl_c = (180, 198, 226, 58), (255, 255, 255, 34)
            fg = "#FFFFFF" if is_hover else "#EBF1FA"

        photo = self._get_pill_photo(bw, bh, r, top_c, bot_c, brd_c, 1.0, hl_c)
        if photo is not None:
            self._active_photos.append(photo)
            c.create_image(bx1, by1, image=photo, anchor="nw")
        else:
            fallback_bg = THEME["cta_bg"] if variant == "primary" else (THEME["surface_hover"] if is_hover else THEME["surface_alt"])
            draw_rounded_rect(c, bx1, by1, bx2, by2, r, fill=fallback_bg, outline=THEME["border"], width=1.0)

        weight = "bold" if bold else "normal"
        tw = self._measure_px(label, FONT_FAMILY, font_px, weight)
        ic_size = max(13, int(round(font_px * 0.92)))
        ic_gap = 9 if icon_name else 0
        total_w = tw + (ic_size + ic_gap if icon_name else 0)
        cx_start = bx1 + (bw - total_w) * 0.5
        mid_y = (by1 + by2) * 0.5

        if icon_name:
            draw_vector_icon(c, icon_name, cx_start + ic_size * 0.5, mid_y, ic_size, fg)
            cx_start += ic_size + ic_gap

        c.create_text(
            cx_start, mid_y, text=label, fill=fg,
            font=self._get_font(FONT_FAMILY, font_px, weight), anchor="w",
        )

        if not disabled and on_click:
            self._add_hitbox(hit_id, (x1, y1, x2, y2), on_click=on_click)

    def _draw_circle_chevron(
        self,
        hit_id: str,
        cx: float,
        cy: float,
        radius: float,
        icon_name: str,
        on_click: Callable[[], Any],
    ) -> None:
        c = self.home_canvas
        is_hover = (self._hovered_hit_id == hit_id)
        d = int(round(radius * 2))
        if is_hover:
            top_c, bot_c = (56, 70, 94, 215), (38, 48, 66, 225)
            brd_c = (224, 234, 250, 120)
            fg = "#FFFFFF"
        else:
            top_c, bot_c = (28, 37, 52, 165), (18, 25, 37, 185)
            brd_c = (180, 198, 226, 62)
            fg = "#D4DEEE"
        photo = self._get_pill_photo(d, d, radius, top_c, bot_c, brd_c, 1.0, (255, 255, 255, 36))
        if photo is not None:
            self._active_photos.append(photo)
            c.create_image(cx - radius, cy - radius, image=photo, anchor="nw")
        else:
            c.create_oval(cx - radius, cy - radius, cx + radius, cy + radius, fill=THEME["surface_alt"], outline=THEME["border"], width=1.0)
        draw_vector_icon(c, icon_name, cx, cy, 13, fg)
        self._add_hitbox(hit_id, (cx - radius, cy - radius, cx + radius, cy + radius), on_click=on_click)

    def _redraw_segmented_control(self) -> None:
        if not self._seg_geom or not hasattr(self, "home_canvas") or not self.home_canvas.winfo_exists():
            return
        c = self.home_canvas
        c.delete("seg_ctrl")

        x1, y1, x2, y2 = self._seg_geom["rect"]
        pad = self._seg_geom["pad"]
        tab_w = self._seg_geom["tab_w"]
        font_px = self._seg_geom["font_px"]

        pill_x1 = x1 + pad + self._mode_indicator_t * tab_w
        pill_y1 = y1 + pad
        pill_w = max(24, int(round(tab_w)))
        pill_h = max(20, int(round((y2 - y1) - pad * 2)))
        pill_r = pill_h * 0.5

        ind_photo = self._get_pill_photo(
            pill_w, pill_h, pill_r,
            (246, 249, 254, 255), (232, 237, 246, 255),
            (255, 255, 255, 190), 1.0, (255, 255, 255, 80),
        )
        if ind_photo is not None:
            self._active_photos.append(ind_photo)
            c.create_image(pill_x1, pill_y1, image=ind_photo, anchor="nw", tags=("seg_ctrl",))
        else:
            draw_rounded_rect(c, pill_x1, pill_y1, pill_x1 + pill_w, pill_y1 + pill_h, pill_r, fill=THEME["cta_bg"], outline="", width=0, tags=("seg_ctrl",))

        cur_mode = self.mode_var.get()
        labels = {
            MODE_UNIQUE_RANDOM: ("不重複隨機", "unique_random"),
            MODE_FULL_RANDOM: ("完全隨機", "full_random"),
            MODE_SEQUENTIAL: ("順序播放", "sequential"),
        }
        mid_y = (y1 + y2) * 0.5
        for idx, mk in enumerate(self._mode_order):
            tx1 = x1 + pad + idx * tab_w
            text_str, ic_name = labels[mk]
            is_sel = (mk == cur_mode)
            is_hov = (self._hovered_hit_id == f"mode_{mk}")
            fg = THEME["cta_fg"] if is_sel else ("#F5F8FE" if is_hov else "#C8D2E3")
            tw = self._measure_px(text_str, FONT_FAMILY, font_px, "bold")
            ic_s = 14
            gap = 7
            start_x = tx1 + (tab_w - (tw + ic_s + gap)) * 0.5
            draw_vector_icon(c, ic_name, start_x + ic_s * 0.5, mid_y, ic_s, fg, tags=("seg_ctrl",))
            c.create_text(
                start_x + ic_s + gap, mid_y, text=text_str, fill=fg,
                font=self._get_font(FONT_FAMILY, font_px, "bold"), anchor="w", tags=("seg_ctrl",),
            )

    def _start_mode_animation(self, mode_key: str) -> None:
        if mode_key not in self._mode_order:
            return
        if self._mode_anim_id is not None:
            try:
                self.root.after_cancel(self._mode_anim_id)
            except Exception:
                pass
            self._mode_anim_id = None
        self._mode_anim_from = self._mode_indicator_t
        self._mode_anim_to = float(self._mode_order.index(mode_key))
        self._mode_anim_start = time.perf_counter()
        self._tick_mode_animation()

    def _tick_mode_animation(self) -> None:
        self._mode_anim_id = None
        if self.is_remote_mode or not hasattr(self, "home_canvas") or not self.home_canvas.winfo_exists():
            return
        duration = 0.18
        p = min(1.0, (time.perf_counter() - self._mode_anim_start) / duration)
        ease = 1.0 - (1.0 - p) ** 3
        self._mode_indicator_t = self._mode_anim_from + (self._mode_anim_to - self._mode_anim_from) * ease
        self._redraw_segmented_control()
        if p < 1.0:
            self._mode_anim_id = self.root.after(16, self._tick_mode_animation)

    def _draw_card_slot(self, hit_id: str) -> None:
        meta = self._card_slot_meta.get(hit_id)
        if not meta or not hasattr(self, "home_canvas") or not self.home_canvas.winfo_exists():
            return
        c = self.home_canvas
        tag = f"card_{hit_id}"
        c.delete(tag)

        x1, y1, x2, y2 = meta["rect"]
        base_w = x2 - x1
        base_h = y2 - y1
        t = max(0.0, min(1.0, self._card_hover_t.get(hit_id, 0.0)))
        is_sel = bool(meta.get("is_selected"))
        focus_style = self.ui_prefs.get("focus_style", "white_ring")
        show_names = bool(self.ui_prefs.get("show_tile_names", True))

        scale = 1.0 + 0.038 * t
        lift_y = 4.0 * t
        cw = int(round(base_w * scale))
        ch = int(round(base_h * scale))
        cx = (x1 + x2) * 0.5
        cy = (y1 + y2) * 0.5 - lift_y
        dx1 = cx - cw * 0.5
        dy1 = cy - ch * 0.5
        dx2 = dx1 + cw
        dy2 = dy1 + ch
        radius = 18.0 if base_w >= 240 else 15.0

        spread = 18 if (is_sel or t > 0.1) else 14
        sh_alpha = int(round(92 + (46 if is_sel else 0) + 42 * t))
        sh_photo = self._get_shadow_photo(cw, ch, radius, spread=spread, max_alpha=sh_alpha, y_offset=6)
        if sh_photo is not None:
            self._active_photos.append(sh_photo)
            c.create_image(dx1 - spread, dy1 - spread + 4, image=sh_photo, anchor="nw", tags=(tag,))

        if meta["kind"] == "playlist":
            pl_item = meta["pl"]
            stats = meta["stats"]
            palette_idx = meta["palette_idx"]
            cover_path = meta.get("cover_path")
            bright = (8.0 if is_sel else 0.0) + 14.0 * t

            if is_sel:
                border_hex = THEME["focus_glow"] if focus_style == "glass_glow" else THEME["focus_ring"]
                border_alpha = 235 if focus_style == "white_ring" else 210
                border_w = 2.2
            elif t > 0.05:
                border_hex = "#D6E2F5"
                border_alpha = int(round(75 + 110 * t))
                border_w = 1.4
            else:
                border_hex = "#5A7094"
                border_alpha = 72
                border_w = 1.0

            card_photo = self._get_card_photo(cw, ch, radius, palette_idx, bright, border_hex, border_alpha, border_w, cover_path)
            if card_photo is not None:
                self._active_photos.append(card_photo)
                c.create_image(dx1, dy1, image=card_photo, anchor="nw", tags=(tag,))
            else:
                top_hex = TILE_PALETTES[palette_idx % len(TILE_PALETTES)][0]
                draw_rounded_rect(c, dx1, dy1, dx2, dy2, radius, fill=top_hex, outline=border_hex, width=border_w, tags=(tag,))

            if cover_path is None:
                pl_title = pl_item.get("name", "")
                short_mark = pl_title[:2] if len(pl_title) >= 2 else (pl_title or "TV")
                mark_px = max(24, int(round(ch * 0.23)))
                c.create_text(
                    cx, cy - (4 if stats["watched"] > 0 else 0),
                    text=short_mark,
                    fill="#F4F7FC",
                    font=self._get_font(FONT_FAMILY, mark_px, "bold"),
                    anchor="center",
                    tags=(tag,),
                )

            badge_txt = f"{stats['total']} 集"
            badge_px = 13
            bw_pill = self._measure_px(badge_txt, FONT_FAMILY, badge_px, "bold") + 20
            bh_pill = 24
            bx_p = dx2 - bw_pill - 10
            by_p = dy1 + 10
            bp_photo = self._get_pill_photo(
                bw_pill, bh_pill, bh_pill * 0.5,
                (10, 15, 24, 195), (6, 10, 18, 210),
                (210, 224, 246, 70), 1.0, (255, 255, 255, 28),
            )
            if bp_photo is not None:
                self._active_photos.append(bp_photo)
                c.create_image(bx_p, by_p, image=bp_photo, anchor="nw", tags=(tag,))
            else:
                draw_rounded_rect(c, bx_p, by_p, bx_p + bw_pill, by_p + bh_pill, bh_pill * 0.5, fill="#0D1320", outline=THEME["border"], width=1.0, tags=(tag,))
            c.create_text(
                bx_p + bw_pill * 0.5, by_p + bh_pill * 0.5,
                text=badge_txt, fill="#F2F6FC",
                font=self._get_font(FONT_FAMILY, badge_px, "bold"),
                anchor="center", tags=(tag,),
            )

            if stats["total"] > 0 and stats["watched"] > 0:
                bar_m = 14
                bar_y = dy2 - 11
                bar_w = max(20.0, cw - bar_m * 2)
                ratio = max(0.04, min(1.0, stats["watched"] / float(stats["total"])))
                c.create_rectangle(dx1 + bar_m, bar_y, dx1 + bar_m + bar_w, bar_y + 3, fill="#2A364B", outline="", tags=(tag,))
                c.create_rectangle(dx1 + bar_m, bar_y, dx1 + bar_m + bar_w * ratio, bar_y + 3, fill="#F5F7FB", outline="", tags=(tag,))

            if show_names:
                t_px = meta["font_title"]
                m_px = meta["font_meta"]
                name_y = y2 + 12
                c.create_text(
                    x1 + 2, name_y,
                    text=self._truncate_px(pl_item.get("name", ""), base_w - 4, FONT_FAMILY, t_px, "bold"),
                    fill="#FFFFFF" if (is_sel or t > 0.2) else "#E6EDF8",
                    font=self._get_font(FONT_FAMILY, t_px, "bold"),
                    anchor="nw", tags=(tag,),
                )
                sub_y = name_y + self._line_height_px(FONT_FAMILY, t_px, "bold") + 3
                sub_txt = f"已看 {stats['watched']} / {stats['total']} 集"
                c.create_text(
                    x1 + 2, sub_y,
                    text=self._truncate_px(sub_txt, base_w - 4, FONT_FAMILY, m_px, "normal"),
                    fill=THEME["text_subtle"],
                    font=self._get_font(FONT_FAMILY, m_px, "normal"),
                    anchor="nw", tags=(tag,),
                )
        else:
            top_a = int(round(135 + 48 * t))
            bot_a = int(round(160 + 48 * t))
            brd_a = int(round(75 + 95 * t))
            add_photo = self._get_pill_photo(
                cw, ch, radius,
                (28, 37, 52, top_a), (16, 23, 35, bot_a),
                (198, 214, 240, brd_a), 1.2, (255, 255, 255, int(round(36 + 34 * t))),
            )
            if add_photo is not None:
                self._active_photos.append(add_photo)
                c.create_image(dx1, dy1, image=add_photo, anchor="nw", tags=(tag,))
            else:
                draw_rounded_rect(c, dx1, dy1, dx2, dy2, radius, fill=THEME["surface_alt"], outline=THEME["border"], width=1.2, tags=(tag,))

            fg = "#FFFFFF" if t > 0.2 else "#DDE6F4"
            draw_vector_icon(c, "plus", cx, cy - 12, 28, fg, tags=(tag,))
            c.create_text(
                cx, cy + 20, text="新增清單", fill=fg,
                font=self._get_font(FONT_FAMILY, meta["font_title"], "bold"),
                anchor="center", tags=(tag,),
            )

        if t > 0.05:
            c.tag_raise(tag)

    def _ensure_card_hover_anim(self) -> None:
        if not self._card_anim_active:
            self._card_anim_active = True
            self._tick_card_hover_anim()

    def _tick_card_hover_anim(self) -> None:
        self._card_anim_id = None
        if self.is_remote_mode or not hasattr(self, "home_canvas") or not self.home_canvas.winfo_exists():
            self._card_anim_active = False
            return

        still_moving = False
        for hit_id in list(self._card_slot_meta.keys()):
            target = 1.0 if self._hovered_hit_id == hit_id else 0.0
            cur = self._card_hover_t.get(hit_id, 0.0)
            diff = target - cur
            if abs(diff) > 0.02:
                nxt = cur + diff * 0.32
                self._card_hover_t[hit_id] = nxt
                self._draw_card_slot(hit_id)
                still_moving = True
            elif cur != target:
                self._card_hover_t[hit_id] = target
                self._draw_card_slot(hit_id)

        if still_moving:
            self._card_anim_id = self.root.after(16, self._tick_card_hover_anim)
        else:
            self._card_anim_active = False

    def _redraw_home_canvas(self) -> None:
        if self.is_remote_mode or not hasattr(self, "home_canvas") or not self.home_canvas.winfo_exists():
            return
        c = self.home_canvas
        w = max(320, c.winfo_width() if c.winfo_width() > 2 else self._canvas_size[0])
        h = max(240, c.winfo_height() if c.winfo_height() > 2 else self._canvas_size[1])
        self._canvas_size = (w, h)

        for item in c.find_all():
            if "layer_bg" not in c.gettags(item):
                c.delete(item)
        self._canvas_hitboxes.clear()
        self._card_slot_meta.clear()
        self._active_photos.clear()

        preset_key = self.ui_prefs.get("wallpaper", "twilight_fjord")

        # 1. 全螢幕電影感深藍黑背景（優先使用既有本地封面圖模糊壓暗；無圖片時使用精緻環境光暈漸層）
        playlists = self.data_mgr.get_playlists()
        pl = self.data_mgr.get_playlist(self.selected_playlist_id)
        pl_idx = next((i for i, p in enumerate(playlists) if p["id"] == self.selected_playlist_id), -1)
        target_amb = self._compute_target_ambient_rgb(preset_key, pl_idx)
        if self._bg_ambient_cur is None:
            self._bg_ambient_cur = target_amb
        ambient_rgb = self._bg_ambient_cur if self._bg_anim_id is not None else target_amb
        self._render_backdrop_layer(w, h, preset_key, ambient_rgb, pl)

        # 響應式字級與版面比例（嚴格對齊 Apple TV 字級規範，清晰適應 1366×768 / 1600×900 / 1920×1080）
        if w >= 1700 and h >= 920:
            margin_x = 76
            clock_base_px = 48
            date_fpx = 14
            hero_title_px = 42
            section_px = 24
            tile_w, tile_h, tile_gap = 300, 169, 26
            cta_h, sec_h, seg_h, nav_h = 52, 46, 48, 42
            play_fpx, sec_fpx, nav_fpx, seg_fpx = 16, 15, 15, 15
            kicker_fpx, chip_fpx, meta_fpx, hint_fpx = 14, 14, 14, 13
            card_title_px, card_meta_px = 15, 13
        elif w >= 1480 and h >= 800:
            margin_x = 60
            clock_base_px = 46
            date_fpx = 14
            hero_title_px = 42
            section_px = 24
            tile_w, tile_h, tile_gap = 264, 148, 22
            cta_h, sec_h, seg_h, nav_h = 50, 44, 46, 42
            play_fpx, sec_fpx, nav_fpx, seg_fpx = 16, 15, 15, 15
            kicker_fpx, chip_fpx, meta_fpx, hint_fpx = 14, 14, 14, 13
            card_title_px, card_meta_px = 15, 13
        elif w >= 1260 and h >= 680:
            margin_x = 48
            clock_base_px = 44
            date_fpx = 13
            hero_title_px = 40
            section_px = 23
            tile_w, tile_h, tile_gap = 232, 130, 18
            cta_h, sec_h, seg_h, nav_h = 48, 44, 46, 42
            play_fpx, sec_fpx, nav_fpx, seg_fpx = 16, 15, 15, 15
            kicker_fpx, chip_fpx, meta_fpx, hint_fpx = 13, 13, 13, 13
            card_title_px, card_meta_px = 14, 13
        elif w >= 1060:
            margin_x = 40
            clock_base_px = 42
            date_fpx = 13
            hero_title_px = 38
            section_px = 22
            tile_w, tile_h, tile_gap = 216, 122, 16
            cta_h, sec_h, seg_h, nav_h = 48, 42, 44, 40
            play_fpx, sec_fpx, nav_fpx, seg_fpx = 16, 15, 15, 15
            kicker_fpx, chip_fpx, meta_fpx, hint_fpx = 13, 13, 13, 13
            card_title_px, card_meta_px = 14, 13
        else:
            margin_x = 28
            clock_base_px = 42
            date_fpx = 13
            hero_title_px = 38
            section_px = 22
            tile_w, tile_h, tile_gap = 192, 108, 14
            cta_h, sec_h, seg_h, nav_h = 46, 40, 42, 40
            play_fpx, sec_fpx, nav_fpx, seg_fpx = 15, 14, 14, 14
            kicker_fpx, chip_fpx, meta_fpx, hint_fpx = 13, 13, 13, 12
            card_title_px, card_meta_px = 14, 13

        # 2. 極簡透明頂部導覽列（時鐘 + 日期 + 膠囊式控制按鈕，零厚重邊框）
        clock_size = self.ui_prefs.get("clock_size", "normal")
        clock_pos = self.ui_prefs.get("clock_pos", "left")
        top_pad = 24 if h >= 780 else (18 if h >= 680 else 14)
        nav_bottom = top_pad + nav_h + 4

        if clock_size != "hidden":
            now = datetime.now()
            time_str = now.strftime("%H:%M")
            weekday_names = ("週一", "週二", "週三", "週四", "週五", "週六", "週日")
            date_str = f"{now.month}月{now.day}日  {weekday_names[now.weekday()]}"
            t_px = min(48, int(round(clock_base_px * (1.14 if clock_size == "large" else 1.0))))
            d_px = date_fpx
            cx = (w * 0.5) if clock_pos == "center" else float(margin_x)
            anchor = "n" if clock_pos == "center" else "nw"

            c.create_text(
                cx, top_pad + 2, text=time_str, fill="#04070D",
                font=self._get_font(FONT_DISPLAY, t_px, "bold"), anchor=anchor, tags=("clock_time",),
            )
            c.create_text(
                cx, top_pad, text=time_str, fill=THEME["text"],
                font=self._get_font(FONT_DISPLAY, t_px, "bold"), anchor=anchor, tags=("clock_time",),
            )
            # 關鍵修正：以真實字型 ascent 計算日期 Y 座標，並移除小字陰影避免中文字重影模糊
            date_y = top_pad + self._ascent_px(FONT_DISPLAY, t_px, "bold") + 8
            c.create_text(
                cx + (0 if clock_pos == "center" else 2), date_y, text=date_str, fill=THEME["text_muted"],
                font=self._get_font(FONT_FAMILY, d_px, "normal"), anchor=anchor, tags=("clock_date",),
            )
            nav_bottom = max(nav_bottom, date_y + self._line_height_px(FONT_FAMILY, d_px, "normal") + 4)

        # 右上角膠囊導覽按鈕
        nav_y1 = top_pad + 4
        nav_y2 = nav_y1 + nav_h
        cursor_rx = float(w - margin_x)

        cc_lbl = "控制中心"
        cc_w = self._measure_px(cc_lbl, FONT_FAMILY, nav_fpx, "bold") + 56
        self._draw_capsule_button(
            "top_control_center", cursor_rx - cc_w, nav_y1, cursor_rx, nav_y2,
            cc_lbl, icon_name="sliders", variant="nav", font_px=nav_fpx, bold=True,
            on_click=self._open_control_center,
        )
        cursor_rx -= (cc_w + 10)

        login_lbl = "登入 / 插件"
        login_w = self._measure_px(login_lbl, FONT_FAMILY, nav_fpx, "bold") + 56
        self._draw_capsule_button(
            "top_login", cursor_rx - login_w, nav_y1, cursor_rx, nav_y2,
            login_lbl, icon_name="key", variant="nav", font_px=nav_fpx, bold=True,
            on_click=self._open_login_helper,
        )
        cursor_rx -= (login_w + 10)

        if self.is_playing:
            rem_lbl = "回到遙控器"
            rem_w = self._measure_px(rem_lbl, FONT_FAMILY, nav_fpx, "bold") + 56
            self._draw_capsule_button(
                "top_remote", cursor_rx - rem_w, nav_y1, cursor_rx, nav_y2,
                rem_lbl, icon_name="tv", variant="success", font_px=nav_fpx, bold=True,
                on_click=self._show_remote_view,
            )

        # 3. 底部橫向播放清單區域幾何計算（無多餘大型外框，左對齊電影平台內容列）
        show_names = bool(self.ui_prefs.get("show_tile_names", True))
        sec_lh = self._line_height_px(FONT_FAMILY, section_px, "bold")
        below_card_h = (12 + self._line_height_px(FONT_FAMILY, card_title_px, "bold") + 4 + self._line_height_px(FONT_FAMILY, card_meta_px, "normal")) if show_names else 6
        shelf_bottom_pad = 32 if h >= 820 else (20 if h >= 680 else 14)
        shelf_gap = 16 if h >= 760 else 12
        shelf_cards_y2 = h - shelf_bottom_pad - below_card_h
        shelf_cards_y1 = shelf_cards_y2 - tile_h
        shelf_hdr_y = shelf_cards_y1 - sec_lh - shelf_gap

        # 4. 中央 Hero Banner 焦點專區（精準置中於導覽列與播放清單之間，確保永不重疊）
        mode = self.mode_var.get()
        if pl:
            stats = self.data_mgr.get_mode_stats(pl["id"], mode)
            excluded_cnt = len(pl.get("excluded_uids", []))
            raw_ref = pl.get("last_refreshed") or ""
            refreshed = raw_ref.replace("T", " ")[:16] if raw_ref else "尚未讀取"
            sort_txt = "依集數排序" if pl.get("sort_by_episode") else "依來源原順序"
            pl_name = pl["name"]
            meta_line = f"來源 {len(pl.get('urls', []))} 個  ·  {sort_txt}  ·  已排除 {excluded_cnt} 項  ·  上次更新 {refreshed}"
            accent_dot = TILE_PALETTES[max(0, pl_idx) % len(TILE_PALETTES)][2]
            kicker_txt = "正在播放中" if (self.is_playing and self.active_playlist_id == pl["id"]) else "目前選取清單"
        else:
            stats = {"total": 0, "watched": 0, "remaining": 0, "cycle_count": 0}
            pl_name = "尚未選擇清單"
            meta_line = "點擊下方「新增清單」即可貼上 B站或 YouTube 網址。"
            accent_dot = "#8CBDF8"
            kicker_txt = "電視模式播放系統"

        # 預先計算 Hero 標題換行與總高度
        hero_max_w = min(int(w * 0.66), 880)
        title_lines = self._wrap_text_lines(pl_name, hero_max_w, FONT_FAMILY, hero_title_px, "bold", max_lines=2)
        title_lh = self._line_height_px(FONT_FAMILY, hero_title_px, "bold")
        title_step = title_lh + 3
        hero_title_h = (len(title_lines) - 1) * title_step + title_lh
        kicker_h = self._line_height_px(FONT_FAMILY, kicker_fpx, "bold")
        chips_h = 30
        meta_h = self._line_height_px(FONT_FAMILY, meta_fpx, "normal")
        hint_h = self._line_height_px(FONT_FAMILY, hint_fpx, "normal")

        # 依可用高度微調垂直間距，確保小視窗也不發生元素擠壓重疊
        g_kicker, g_title, g_chips, g_meta, g_cta, g_seg = 6, 12, 10, 20, 15, 9
        hero_total_h = kicker_h + g_kicker + hero_title_h + g_title + chips_h + g_chips + meta_h + g_meta + cta_h + g_cta + seg_h + g_seg + hint_h
        avail_top = nav_bottom + (14 if h >= 700 else 8)
        avail_bot = shelf_hdr_y - (24 if h >= 700 else 12)
        if hero_total_h > max(1, avail_bot - avail_top):
            g_kicker, g_title, g_chips, g_meta, g_cta, g_seg = 4, 8, 7, 13, 10, 6
            hero_total_h = kicker_h + g_kicker + hero_title_h + g_title + chips_h + g_chips + meta_h + g_meta + cta_h + g_cta + seg_h + g_seg + hint_h
        free_space = max(0, (avail_bot - avail_top) - hero_total_h)
        hero_y = avail_top + int(free_space * 0.56)

        # Kicker 小標
        dot_y = hero_y + kicker_h * 0.5
        c.create_oval(margin_x, dot_y - 3.5, margin_x + 7, dot_y + 3.5, fill=THEME["success"] if kicker_txt == "正在播放中" else accent_dot, outline="")
        c.create_text(
            margin_x + 15, dot_y, text=kicker_txt, fill="#D2DBE8",
            font=self._get_font(FONT_FAMILY, kicker_fpx, "bold"), anchor="w",
        )

        # Hero 主標題（大字體 + 細緻柔和文字陰影）
        ty = hero_y + kicker_h + g_kicker
        for line in title_lines:
            c.create_text(
                margin_x, ty + 2, text=line, fill="#04070D",
                font=self._get_font(FONT_FAMILY, hero_title_px, "bold"), anchor="nw",
            )
            c.create_text(
                margin_x, ty, text=line, fill=THEME["text"],
                font=self._get_font(FONT_FAMILY, hero_title_px, "bold"), anchor="nw",
            )
            ty += title_step
        ty -= (title_step - title_lh)

        # 簡潔資訊標籤（共 X 集 / 已看 X / 剩餘 X 集）
        chip_y1 = ty + g_title
        chip_y2 = chip_y1 + chips_h
        chip_x = float(margin_x)
        chips_spec = [
            (f"共 {stats['total']} 集", "#F7F9FC", None, 152),
            (f"已看 {stats['watched']}", "#80E8A7" if stats["watched"] > 0 else "#DEE6F2", "check" if stats["watched"] > 0 else None, 140),
            (f"剩餘 {stats['remaining']} 集", "#C7DFFF", None, 152),
        ]
        for chip_txt, chip_fg, ic_name, alpha in chips_spec:
            tw = self._measure_px(chip_txt, FONT_FAMILY, chip_fpx, "bold")
            ic_w = 18 if ic_name else 0
            cw = tw + ic_w + 26
            ch_photo = self._get_pill_photo(
                cw, chips_h, chips_h * 0.5,
                (28, 38, 54, alpha), (17, 24, 36, alpha + 22),
                (180, 198, 228, 58), 1.0, (255, 255, 255, 34),
            )
            if ch_photo is not None:
                self._active_photos.append(ch_photo)
                c.create_image(chip_x, chip_y1, image=ch_photo, anchor="nw")
            else:
                draw_rounded_rect(c, chip_x, chip_y1, chip_x + cw, chip_y2, chips_h * 0.5, fill=THEME["chip_bg"], outline=THEME["border"], width=1.0)
            mid_y = (chip_y1 + chip_y2) * 0.5
            tx = chip_x + (cw - (tw + ic_w)) * 0.5
            if ic_name:
                draw_vector_icon(c, ic_name, tx + 6, mid_y, 12, chip_fg)
                tx += ic_w
            c.create_text(tx, mid_y, text=chip_txt, fill=chip_fg, font=self._get_font(FONT_FAMILY, chip_fpx, "bold"), anchor="w")
            chip_x += cw + 10

        # 清晰灰白輔助資訊行（來源 / 排序 / 排除數 / 更新時間）
        meta_y = chip_y2 + g_chips
        c.create_text(
            margin_x, meta_y,
            text=self._truncate_px(meta_line, w - margin_x * 2, FONT_FAMILY, meta_fpx, "normal"),
            fill="#B8C5D8",
            font=self._get_font(FONT_FAMILY, meta_fpx, "normal"),
            anchor="nw",
        )

        # 主操作按鈕列（Apple TV 白色膠囊 CTA + 清晰深色半透明次要膠囊）
        act_y1 = meta_y + meta_h + g_meta
        act_y2 = act_y1 + cta_h
        ax = float(margin_x)

        raw_start_txt = self.start_btn.text.replace("▶", "").replace("⏳", "").strip() or "開始電視模式播放"
        start_disabled = (self.start_btn.state == "disabled")
        start_icon = "loading" if start_disabled else "play"
        play_w = max(224, self._measure_px(raw_start_txt, FONT_FAMILY, play_fpx, "bold") + 78)
        self._draw_capsule_button(
            "hero_start", ax, act_y1, ax + play_w, act_y2,
            raw_start_txt, icon_name=start_icon, variant="primary",
            font_px=play_fpx, bold=True, disabled=start_disabled,
            on_click=self._start_tv_playback,
        )
        ax += play_w + 14

        sec_y1 = act_y1 + (cta_h - sec_h) * 0.5
        sec_y2 = sec_y1 + sec_h
        sec_gap = 10 if w >= 1260 else 8
        sec_actions = [
            ("hero_folder", f"集數資料夾 ({stats['total']})", "folder", self._open_episode_folder),
            ("hero_refresh", "重新整理", "refresh", self._refresh_selected_playlist),
            ("hero_anomaly", "集數檢查", "search", self._open_anomaly_check),
            ("hero_edit", "編輯", "edit", self._edit_playlist),
            ("hero_reset", "重置", "reset", self._reset_current_mode_record),
        ]
        for hit_id, lbl, ic_name, fn in sec_actions:
            bw = self._measure_px(lbl, FONT_FAMILY, sec_fpx, "bold") + 46
            if ax + bw <= w - margin_x:
                self._draw_capsule_button(
                    hit_id, ax, sec_y1, ax + bw, sec_y2,
                    lbl, icon_name=ic_name, variant="glass", font_px=sec_fpx, bold=True,
                    on_click=fn,
                )
                ax += bw + sec_gap

        # Apple TV 圓角膠囊式播放模式 Segmented Control（帶平滑滑動亮底）
        seg_y1 = act_y2 + g_cta
        seg_y2 = seg_y1 + seg_h
        seg_w = min(540, max(440, w - margin_x * 2))
        seg_photo = self._get_pill_photo(
            seg_w, seg_h, seg_h * 0.5,
            (17, 25, 38, 192), (12, 18, 28, 210),
            (176, 194, 222, 58), 1.0, (255, 255, 255, 28),
        )
        if seg_photo is not None:
            self._active_photos.append(seg_photo)
            c.create_image(margin_x, seg_y1, image=seg_photo, anchor="nw")
        else:
            draw_rounded_rect(c, margin_x, seg_y1, margin_x + seg_w, seg_y2, seg_h * 0.5, fill=THEME["surface"], outline=THEME["border"], width=1.0)

        seg_pad = 4
        tab_w = (seg_w - seg_pad * 2) / 3.0
        self._seg_geom = {
            "rect": (margin_x, seg_y1, margin_x + seg_w, seg_y2),
            "pad": seg_pad,
            "tab_w": tab_w,
            "font_px": seg_fpx,
        }
        # 若無滑動動畫進行中，立即同步指示位置
        if self._mode_anim_id is None and mode in self._mode_order:
            self._mode_indicator_t = float(self._mode_order.index(mode))
        self._redraw_segmented_control()

        for idx, mk in enumerate(self._mode_order):
            tx1 = margin_x + seg_pad + idx * tab_w
            tx2 = tx1 + tab_w
            self._add_hitbox(f"mode_{mk}", (tx1, seg_y1 + seg_pad, tx2, seg_y2 - seg_pad), on_click=lambda m=mk: self._select_mode(m))

        c.create_text(
            margin_x + 8, seg_y2 + g_seg,
            text=MODE_DESCRIPTIONS.get(mode, ""),
            fill=THEME["text_subtle"],
            font=self._get_font(FONT_FAMILY, hint_fpx, "normal"),
            anchor="nw",
        )

        # 5. 橫向播放清單分類列（左對齊、無笨重底部大框、大型 16:9 圓角海報卡）
        c.create_text(
            margin_x, shelf_hdr_y, text="播放清單",
            fill=THEME["text"], font=self._get_font(FONT_FAMILY, section_px, "bold"),
            anchor="nw", tags=("layer_shelf",),
        )
        hdr_w = self._measure_px("播放清單", FONT_FAMILY, section_px, "bold")
        c.create_text(
            margin_x + hdr_w + 12, shelf_hdr_y + sec_lh - 4,
            text=f"{len(playlists)}",
            fill=THEME["text_subtle"], font=self._get_font(FONT_DISPLAY, max(15, section_px - 5), "bold"),
            anchor="sw", tags=("layer_shelf",),
        )

        dock_items: List[Dict[str, Any]] = [{"kind": "playlist", "pl": item, "palette_idx": i} for i, item in enumerate(playlists)]
        dock_items.append({"kind": "add"})

        avail_row_w = max(tile_w, w - margin_x * 2)
        visible_slots = max(1, (avail_row_w + tile_gap) // (tile_w + tile_gap))
        max_first = max(0, len(dock_items) - visible_slots)
        self._dock_first_idx = max(0, min(self._dock_first_idx, max_first))

        # 若清單超過一頁，於區域標題右側提供優雅的圓形翻頁按鈕
        if max_first > 0:
            chev_cy = shelf_hdr_y + sec_lh * 0.5
            r_btn = 15
            if self._dock_first_idx < max_first:
                self._draw_circle_chevron("dock_next", w - margin_x - r_btn, chev_cy, r_btn, "chevron_right", lambda: self._scroll_dock(1))
            if self._dock_first_idx > 0:
                self._draw_circle_chevron("dock_prev", w - margin_x - r_btn * 3 - 8, chev_cy, r_btn, "chevron_left", lambda: self._scroll_dock(-1))

        shown = dock_items[self._dock_first_idx:self._dock_first_idx + visible_slots]
        for slot_i, item in enumerate(shown):
            tx1 = margin_x + slot_i * (tile_w + tile_gap)
            tx2 = tx1 + tile_w
            ty1 = shelf_cards_y1
            ty2 = shelf_cards_y2

            if item["kind"] == "playlist":
                pl_item = item["pl"]
                pid = pl_item["id"]
                hit_id = f"dock_pl_{pid}"
                is_sel = (pid == self.selected_playlist_id)
                self._card_slot_meta[hit_id] = {
                    "kind": "playlist",
                    "rect": (tx1, ty1, tx2, ty2),
                    "pl": pl_item,
                    "palette_idx": item["palette_idx"],
                    "cover_path": _get_playlist_cover_path(pl_item),
                    "stats": self.data_mgr.get_mode_stats(pid, mode),
                    "is_selected": is_sel,
                    "font_title": card_title_px,
                    "font_meta": card_meta_px,
                }
                if self._hovered_hit_id == hit_id and hit_id not in self._card_hover_t:
                    self._card_hover_t[hit_id] = 1.0
                self._draw_card_slot(hit_id)
                self._add_hitbox(
                    hit_id,
                    (tx1, ty1, tx2, ty2 + (below_card_h if show_names else 0)),
                    on_click=lambda p=pid: self._select_playlist_by_id(p),
                    on_double_click=lambda p=pid: self._open_playlist_folder_by_id(p),
                    is_card=True,
                )
            else:
                hit_id = "dock_add_new"
                self._card_slot_meta[hit_id] = {
                    "kind": "add",
                    "rect": (tx1, ty1, tx2, ty2),
                    "is_selected": False,
                    "font_title": card_title_px,
                    "font_meta": card_meta_px,
                }
                if self._hovered_hit_id == hit_id and hit_id not in self._card_hover_t:
                    self._card_hover_t[hit_id] = 1.0
                self._draw_card_slot(hit_id)
                self._add_hitbox(hit_id, (tx1, ty1, tx2, ty2), on_click=self._add_playlist, is_card=True)

    # --- 首頁 Canvas 互動事件 ---

    def _find_hitbox(self, x: float, y: float) -> Optional[Dict[str, Any]]:
        for hb in reversed(self._canvas_hitboxes):
            x1, y1, x2, y2 = hb["rect"]
            if x1 <= x <= x2 and y1 <= y <= y2:
                return hb
        return None

    def _on_home_canvas_motion(self, event: Any) -> None:
        hb = self._find_hitbox(event.x, event.y)
        new_id = hb["id"] if hb else None
        if new_id != self._hovered_hit_id:
            prev_id = self._hovered_hit_id
            self._hovered_hit_id = new_id
            self.home_canvas.configure(cursor="hand2" if new_id else "")

            prev_is_card = bool(prev_id and prev_id in self._card_slot_meta)
            new_is_card = bool(new_id and new_id in self._card_slot_meta)
            prev_is_mode = bool(prev_id and prev_id.startswith("mode_"))
            new_is_mode = bool(new_id and new_id.startswith("mode_"))

            if prev_is_card or new_is_card:
                self._ensure_card_hover_anim()
            if (prev_is_mode or new_is_mode) and not (prev_is_card or new_is_card):
                self._redraw_segmented_control()
            # 非卡片控制項（主 CTA / 次要按鈕 / 導覽列 / 翻頁鈕）進行輕量亮度更新
            if (prev_id and not prev_is_card and not prev_is_mode) or (new_id and not new_is_card and not new_is_mode):
                self._redraw_home_canvas()

    def _on_home_canvas_leave(self, _event: Any = None) -> None:
        if self._hovered_hit_id is not None:
            prev_id = self._hovered_hit_id
            self._hovered_hit_id = None
            self.home_canvas.configure(cursor="")
            if prev_id in self._card_slot_meta:
                self._ensure_card_hover_anim()
            elif prev_id.startswith("mode_"):
                self._redraw_segmented_control()
            else:
                self._redraw_home_canvas()

    def _on_home_canvas_click(self, event: Any) -> None:
        self.home_canvas.focus_set()
        hb = self._find_hitbox(event.x, event.y)
        if hb and hb.get("on_click"):
            hb["on_click"]()

    def _on_home_canvas_double_click(self, event: Any) -> None:
        hb = self._find_hitbox(event.x, event.y)
        if hb and hb.get("on_double_click"):
            hb["on_double_click"]()

    def _on_dock_wheel(self, event: Any) -> None:
        delta = -1 if event.delta > 0 else 1
        self._scroll_dock(delta)

    def _scroll_dock(self, delta: int) -> None:
        self._dock_first_idx = max(0, self._dock_first_idx + delta)
        self._redraw_home_canvas()

    def _ensure_selected_in_shelf_view(self) -> None:
        """鍵盤左右切換清單時，自動將選中卡片捲動至可視範圍內。"""
        if self.selected_playlist_id not in self._sidebar_ids:
            return
        idx = self._sidebar_ids.index(self.selected_playlist_id)
        if idx < self._dock_first_idx:
            self._dock_first_idx = idx
        else:
            visible_pl_cards = sum(1 for m in self._card_slot_meta.values() if m["kind"] == "playlist")
            if visible_pl_cards > 0 and idx >= self._dock_first_idx + visible_pl_cards:
                self._dock_first_idx = max(0, idx - visible_pl_cards + 1)

    def _on_key_left(self, _event: Any = None) -> None:
        if self.is_remote_mode or self.root.grab_current() is not None or not self._sidebar_ids:
            return
        if isinstance(self.root.focus_get(), (tk.Entry, tk.Text)):
            return
        if self.selected_playlist_id in self._sidebar_ids:
            idx = self._sidebar_ids.index(self.selected_playlist_id)
            if idx > 0:
                self._select_playlist_by_id(self._sidebar_ids[idx - 1])

    def _on_key_right(self, _event: Any = None) -> None:
        if self.is_remote_mode or self.root.grab_current() is not None or not self._sidebar_ids:
            return
        if isinstance(self.root.focus_get(), (tk.Entry, tk.Text)):
            return
        if self.selected_playlist_id in self._sidebar_ids:
            idx = self._sidebar_ids.index(self.selected_playlist_id)
            if idx < len(self._sidebar_ids) - 1:
                self._select_playlist_by_id(self._sidebar_ids[idx + 1])

    def _on_key_up(self, _event: Any = None) -> None:
        if not self.is_remote_mode and self.root.grab_current() is None:
            if not isinstance(self.root.focus_get(), (tk.Entry, tk.Text)):
                self._open_control_center()

    def _select_playlist_by_id(self, playlist_id: str) -> None:
        if playlist_id == self.selected_playlist_id:
            return
        self.selected_playlist_id = playlist_id
        self.data_mgr.save_last_selection(self.selected_playlist_id, self.mode_var.get())
        self._ensure_selected_in_shelf_view()
        playlists = self.data_mgr.get_playlists()
        pl_idx = next((i for i, p in enumerate(playlists) if p["id"] == playlist_id), -1)
        preset_key = self.ui_prefs.get("wallpaper", "twilight_fjord")
        target_amb = self._compute_target_ambient_rgb(preset_key, pl_idx)
        self._render_selected_playlist()
        self._start_bg_crossfade(target_amb)

    def _select_mode(self, mode_key: str) -> None:
        if self.mode_var.get() == mode_key:
            return
        self.mode_var.set(mode_key)
        self._start_mode_animation(mode_key)
        self.data_mgr.save_last_selection(self.selected_playlist_id, mode_key)
        self._render_selected_playlist()

    def _open_playlist_folder_by_id(self, playlist_id: str) -> None:
        self.selected_playlist_id = playlist_id
        self.data_mgr.save_last_selection(self.selected_playlist_id, self.mode_var.get())
        self._render_selected_playlist()
        self._open_episode_folder()

    def _open_episode_folder(self) -> None:
        """開啟 Apple TV 置中 Liquid Glass 集數資料夾面板。"""
        pl = self.data_mgr.get_playlist(self.selected_playlist_id)
        if not pl:
            return
        if self._folder_modal and self._folder_modal.winfo_exists():
            self._folder_modal.lift()
            return
        mode = self.mode_var.get()
        stats = self.data_mgr.get_mode_stats(pl["id"], mode)
        rec = self.data_mgr.get_mode_record(pl["id"], mode)
        playing_uid = (
            self.current_episode.get("uid")
            if (self.is_playing and self.current_episode and self.active_playlist_id == pl["id"])
            else None
        )
        self._folder_modal = EpisodeFolderModal(
            parent=self.root,
            playlist_name=pl["name"],
            mode_label=MODE_LABELS.get(mode, mode),
            stats=stats,
            episodes=pl.get("episodes", []),
            watched_uids=set(rec.get("watched_uids", [])),
            excluded_uids=set(pl.get("excluded_uids", [])),
            playing_uid=playing_uid,
            on_play_episode=self._on_folder_episode_play,
            on_open_anomaly=self._open_anomaly_check,
            on_refresh=self._refresh_selected_playlist,
            on_closed=self._on_folder_closed,
        )

    def _on_folder_closed(self) -> None:
        self._folder_modal = None

    def _on_folder_episode_play(self, ep: Dict[str, Any]) -> None:
        pl = self.data_mgr.get_playlist(self.selected_playlist_id)
        if pl and ep["uid"] in set(pl.get("excluded_uids", [])):
            self._set_status("此項目已被排除，若要觀看請先至「🔍 集數檢查」取消排除。")
            return
        self._start_tv_playback(specific_episode=ep)

    def _open_control_center(self) -> None:
        """開啟右上角浮動 Liquid Glass 控制中心面板。"""
        pl = self.data_mgr.get_playlist(self.selected_playlist_id)
        pl_name = pl["name"] if pl else "尚未選擇"
        ControlCenterModal(
            parent=self.root,
            playlist_name=pl_name,
            ui_prefs=self.ui_prefs,
            always_on_top_var=self.always_on_top_var,
            on_pref_change=self._on_ui_pref_changed,
            on_toggle_topmost=self._apply_always_on_top,
            actions={
                "add": self._add_playlist,
                "edit": self._edit_playlist,
                "refresh": self._refresh_selected_playlist,
                "anomaly": self._open_anomaly_check,
                "reset": self._reset_current_mode_record,
                "delete": self._delete_playlist,
                "login": self._open_login_helper,
            },
        )

    def _on_ui_pref_changed(self, key: str, value: Any) -> None:
        self.ui_prefs[key] = value
        self.data_mgr.data["settings"]["ui_prefs"] = dict(self.ui_prefs)
        self.data_mgr.save()
        if key == "wallpaper":
            playlists = self.data_mgr.get_playlists()
            pl_idx = next((i for i, p in enumerate(playlists) if p["id"] == self.selected_playlist_id), -1)
            self._start_bg_crossfade(self._compute_target_ambient_rgb(value, pl_idx))
        self._redraw_home_canvas()

    def _build_remote_view(self) -> None:
        """建立 Apple TV Liquid Glass 風格的極簡浮動遙控器視圖。"""
        self.remote_frame = tk.Frame(self.main_container, bg=THEME["bg"], padx=22, pady=20)

        # 頂部：清單名稱 + 磨砂模式膠囊
        top_row = tk.Frame(self.remote_frame, bg=THEME["bg"])
        top_row.pack(fill="x", pady=(0, 12))

        self.remote_pl_label = tk.Label(
            top_row,
            text="",
            bg=THEME["bg"],
            fg=THEME["text_muted"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        )
        self.remote_pl_label.pack(side="left", fill="x", expand=True)

        self.remote_mode_badge = tk.Label(
            top_row,
            text="",
            bg=THEME["surface_alt"],
            fg=THEME["text"],
            font=(FONT_FAMILY, 10, "bold"),
            padx=12,
            pady=4,
            highlightbackground=THEME["border"],
            highlightthickness=1,
        )
        self.remote_mode_badge.pack(side="right")

        # 播放資訊玻璃卡片（Now Playing Liquid Glass Card）
        now_card = tk.Frame(
            self.remote_frame,
            bg=THEME["hero_bg"],
            highlightbackground=THEME["border"],
            highlightthickness=1,
        )
        now_card.pack(fill="x", pady=(0, 14))
        tk.Frame(now_card, bg=THEME["glass_highlight"], height=1).pack(fill="x", side="top")

        now_inner = tk.Frame(now_card, bg=THEME["hero_bg"], padx=18, pady=16)
        now_inner.pack(fill="x")

        self.remote_ep_counter = tk.Label(
            now_inner,
            text="目前集數：--   ·   剩餘未看：-- 集",
            bg=THEME["hero_bg"],
            fg=THEME["text_muted"],
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        )
        self.remote_ep_counter.pack(fill="x", pady=(0, 6))

        self.remote_ep_title = tk.Label(
            now_inner,
            text="準備播放...",
            bg=THEME["hero_bg"],
            fg=THEME["text"],
            font=(FONT_FAMILY, 15, "bold"),
            anchor="w",
            wraplength=490,
            justify="left",
        )
        self.remote_ep_title.pack(fill="x", pady=(0, 14))

        self.progress_bar = ttk.Progressbar(
            now_inner,
            style="TV.Horizontal.TProgressbar",
            orient="horizontal",
            mode="determinate",
            maximum=100,
            value=0,
        )
        self.progress_bar.pack(fill="x", pady=(0, 8))

        prog_text_row = tk.Frame(now_inner, bg=THEME["hero_bg"])
        prog_text_row.pack(fill="x")

        self.remote_prog_label = tk.Label(
            prog_text_row,
            text="00:00 / 00:00 (0.0%)",
            bg=THEME["hero_bg"],
            fg=THEME["text_muted"],
            font=(FONT_DISPLAY, 10, "bold"),
        )
        self.remote_prog_label.pack(side="left")

        self.remote_state_label = tk.Label(
            prog_text_row,
            text="等待載入",
            bg=THEME["hero_bg"],
            fg=THEME["warning"],
            font=(FONT_FAMILY, 10, "bold"),
        )
        self.remote_state_label.pack(side="right")

        # 主要遙控器控制膠囊列
        ctrl_row1 = tk.Frame(self.remote_frame, bg=THEME["bg"])
        ctrl_row1.pack(fill="x", pady=(0, 8))

        create_tv_button(
            ctrl_row1,
            text="⏭  下一集",
            command=self._play_next_manual,
            variant="primary",
            pady=11,
            font_size=12,
            bold=True,
        ).pack(side="left", expand=True, fill="x", padx=(0, 6))

        create_tv_button(
            ctrl_row1,
            text="📋  切換清單 / 模式",
            command=self._show_launcher_view,
            variant="tonal",
            pady=11,
            font_size=11,
            bold=True,
        ).pack(side="left", expand=True, fill="x", padx=(6, 0))

        ctrl_row2 = tk.Frame(self.remote_frame, bg=THEME["bg"])
        ctrl_row2.pack(fill="x", pady=(0, 12))

        create_tv_button(
            ctrl_row2,
            text="♻️ 重置紀錄",
            command=self._reset_active_mode_record,
            variant="warning",
            padx=8,
            pady=8,
            font_size=10,
            bold=True,
        ).pack(side="left", expand=True, fill="x", padx=(0, 4))

        create_tv_button(
            ctrl_row2,
            text="⛶ 網頁全螢幕",
            command=self.worker.toggle_fullscreen,
            variant="tonal",
            padx=8,
            pady=8,
            font_size=10,
            bold=True,
        ).pack(side="left", expand=True, fill="x", padx=4)

        create_tv_button(
            ctrl_row2,
            text="⏹ 停止連播",
            command=self._stop_playback,
            variant="danger",
            padx=8,
            pady=8,
            font_size=10,
            bold=True,
        ).pack(side="left", expand=True, fill="x", padx=(4, 0))

        # 置頂切換
        tk.Checkbutton(
            self.remote_frame,
            text="📌 遙控器視窗保持最上層（方便邊看影片邊切換）",
            variable=self.always_on_top_var,
            command=self._apply_always_on_top,
            bg=THEME["bg"],
            fg=THEME["text_muted"],
            selectcolor=THEME["surface_alt"],
            activebackground=THEME["bg"],
            activeforeground=THEME["text"],
            font=(FONT_FAMILY, 10),
        ).pack(anchor="w")

    # --- 視圖切換 ---

    def _show_remote_view(self) -> None:
        if self._folder_modal and self._folder_modal.winfo_exists():
            self._folder_modal.destroy()
            self._folder_modal = None
        if not self.is_remote_mode:
            self._saved_normal_geometry = self.root.geometry()
        self.is_remote_mode = True
        self.launcher_frame.pack_forget()
        self.remote_frame.pack(fill="both", expand=True)
        self.root.minsize(500, 380)
        self.root.geometry("560x420")
        self._apply_always_on_top()
        self._update_remote_header()

    def _show_launcher_view(self) -> None:
        self.is_remote_mode = False
        self.root.attributes("-topmost", False)
        self.remote_frame.pack_forget()
        self.launcher_frame.pack(fill="both", expand=True)
        self.root.minsize(880, 600)
        self.root.geometry(self._saved_normal_geometry)
        self._render_selected_playlist()

    def _apply_always_on_top(self) -> None:
        flag = bool(self.always_on_top_var.get())
        self.data_mgr.data["settings"]["always_on_top"] = flag
        self.data_mgr.save()
        if self.is_remote_mode:
            self.root.attributes("-topmost", flag)

    # --- 啟動自動化檢查 ---

    def _on_startup_tasks(self) -> None:
        missing = []
        err_details = []
        if yt_dlp is None:
            missing.append("yt-dlp")
            if YTDLP_IMPORT_ERROR:
                err_details.append(f"yt-dlp 載入失敗：{YTDLP_IMPORT_ERROR}")
        if sync_playwright is None:
            missing.append("playwright")
            if PLAYWRIGHT_IMPORT_ERROR:
                err_details.append(f"playwright 載入失敗：{PLAYWRIGHT_IMPORT_ERROR}")
        if missing:
            detail_block = ("\n\n詳細錯誤：\n" + "\n".join(err_details)) if err_details else ""
            NoticeModal(
                self.root,
                "缺少必要套件",
                f"無法載入以下 Python 套件：{', '.join(missing)}",
                "請先在 PyCharm 的 Terminal 執行：\n\n"
                ".\\.venv\\Scripts\\python.exe -m pip install yt-dlp playwright\n\n"
                "若為打包後的 .exe，請確認是使用 .venv 環境重新打包。"
                + detail_block,
            )
            return

        # 檢查目前選中清單（首次啟動為烏龍派出所）是否尚未讀取集數
        pl = self.data_mgr.get_playlist(self.selected_playlist_id)
        if not pl:
            return

        if not pl.get("episodes") and pl.get("urls"):
            self._set_status(f"首次啟動，正在讀取「{pl['name']}」的集數清單...")
            self._fetch_playlist_async(pl["id"], open_anomaly_on_done=True)
        elif pl.get("sort_by_episode") and not pl.get("anomaly_confirmed") and pl.get("episodes"):
            # 啟動時檢查缺集、重複、兩集合一或非正片項目，列出供使用者確認
            report = analyze_playlist_anomalies(pl["episodes"])
            if report["has_anomalies"]:
                self._show_anomaly_modal(pl["id"], report)

    # --- 清單列表與顯示更新 ---

    def _refresh_playlist_sidebar(self) -> None:
        playlists = self.data_mgr.get_playlists()
        self._sidebar_ids = [pl["id"] for pl in playlists]
        if self._sidebar_ids and self.selected_playlist_id not in self._sidebar_ids:
            self.selected_playlist_id = self._sidebar_ids[0]
        self._redraw_home_canvas()

    def _render_selected_playlist(self) -> None:
        self._redraw_home_canvas()
        # 若集數資料夾目前處於展開狀態，同步更新內容
        if self._folder_modal and self._folder_modal.winfo_exists():
            pl = self.data_mgr.get_playlist(self.selected_playlist_id)
            if pl:
                mode = self.mode_var.get()
                stats = self.data_mgr.get_mode_stats(pl["id"], mode)
                rec = self.data_mgr.get_mode_record(pl["id"], mode)
                playing_uid = (
                    self.current_episode.get("uid")
                    if (self.is_playing and self.current_episode and self.active_playlist_id == pl["id"])
                    else None
                )
                self._folder_modal.populate(
                    episodes=pl.get("episodes", []),
                    watched_uids=set(rec.get("watched_uids", [])),
                    excluded_uids=set(pl.get("excluded_uids", [])),
                    playing_uid=playing_uid,
                    stats=stats,
                    mode_label=MODE_LABELS.get(mode, mode),
                )

    def _on_mode_changed(self) -> None:
        self.data_mgr.save_last_selection(self.selected_playlist_id, self.mode_var.get())
        self._render_selected_playlist()

    # --- 清單 CRUD 操作 ---

    def _add_playlist(self) -> None:
        if self.is_fetching:
            self._set_status("正在讀取清單中，請稍候再操作。")
            return
        modal = PlaylistEditorModal(self.root, "＋ 新增播放清單", init_sort_by_ep=True)
        if not modal.result:
            return
        name, urls, sort_by_ep = modal.result
        pl = self.data_mgr.create_playlist(name, urls, sort_by_ep)
        self.selected_playlist_id = pl["id"]
        self.data_mgr.save_last_selection(pl["id"], self.mode_var.get())
        self._refresh_playlist_sidebar()
        self._render_selected_playlist()
        self._fetch_playlist_async(pl["id"], open_anomaly_on_done=sort_by_ep)

    def _edit_playlist(self) -> None:
        if self.is_fetching:
            self._set_status("正在讀取清單中，請稍候再操作。")
            return
        pl = self.data_mgr.get_playlist(self.selected_playlist_id)
        if not pl:
            return
        modal = PlaylistEditorModal(
            self.root,
            f"✎ 編輯清單 — {pl['name']}",
            init_name=pl["name"],
            init_urls=pl.get("urls", []),
            init_sort_by_ep=bool(pl.get("sort_by_episode", False)),
        )
        if not modal.result:
            return
        name, urls, sort_by_ep = modal.result
        self.data_mgr.update_playlist_meta(pl["id"], name, urls, sort_by_ep)
        self._refresh_playlist_sidebar()
        self._fetch_playlist_async(pl["id"], open_anomaly_on_done=sort_by_ep)

    def _delete_playlist(self) -> None:
        pl = self.data_mgr.get_playlist(self.selected_playlist_id)
        if not pl:
            return
        confirm = ConfirmModal(
            self.root,
            "刪除清單",
            f"確定要刪除清單「{pl['name']}」及其所有觀看紀錄嗎？此動作無法復原。",
            confirm_text="確定刪除",
            danger=True,
        )
        if not confirm.result:
            return
        if self.active_playlist_id == pl["id"]:
            self._stop_playback()
        self.data_mgr.delete_playlist(pl["id"])
        self.selected_playlist_id, _ = self.data_mgr.get_last_selection()
        self._refresh_playlist_sidebar()
        self._render_selected_playlist()
        self._set_status(f"已刪除清單：{pl['name']}")

    def _refresh_selected_playlist(self) -> None:
        if self.is_fetching:
            self._set_status("正在讀取中，請稍候...")
            return
        pl = self.data_mgr.get_playlist(self.selected_playlist_id)
        if not pl:
            return
        self._fetch_playlist_async(pl["id"], open_anomaly_on_done=bool(pl.get("sort_by_episode")))

    def _fetch_playlist_async(self, playlist_id: str, open_anomaly_on_done: bool = False) -> None:
        pl = self.data_mgr.get_playlist(playlist_id)
        if not pl:
            return
        self.is_fetching = True
        self.start_btn.config(state="disabled", text="⏳ 正在讀取清單...")
        urls = list(pl.get("urls", []))
        sort_by_ep = bool(pl.get("sort_by_episode", False))

        def worker_fn() -> None:
            episodes, errors = fetch_episodes_from_urls(
                urls=urls,
                sort_by_episode=sort_by_ep,
                progress_cb=lambda msg: self.root.after(0, self._set_status, msg),
            )
            self.root.after(
                0,
                self._on_fetch_done,
                playlist_id,
                episodes,
                errors,
                open_anomaly_on_done,
            )

        threading.Thread(target=worker_fn, daemon=True).start()

    def _on_fetch_done(
        self,
        playlist_id: str,
        episodes: List[Dict[str, Any]],
        errors: List[Dict[str, str]],
        open_anomaly_on_done: bool,
    ) -> None:
        self.is_fetching = False
        self.start_btn.config(state="normal", text="▶  開始電視模式播放")

        pl = self.data_mgr.get_playlist(playlist_id)
        if not pl:
            return

        # 若有成功讀到集數才更新快取；若全部失敗則保留舊快取讓使用者仍可看其他清單
        if episodes:
            self.data_mgr.update_playlist_episodes(playlist_id, episodes, reset_confirm=True)
            self._set_status(f"「{pl['name']}」讀取完成，共 {len(episodes)} 筆項目。")
        else:
            self._set_status(f"「{pl['name']}」讀取失敗，已保留既有資料，其他清單仍可正常使用。")

        self._refresh_playlist_sidebar()
        self._render_selected_playlist()

        # 顯示部分或全部網址的讀取失敗原因
        if errors:
            detail_lines = []
            for err in errors:
                detail_lines.append(f"網址：{err['url']}\n原因：{err['reason']}\n")
            NoticeModal(
                self.root,
                "部分網址讀取失敗",
                f"清單「{pl['name']}」有 {len(errors)} 個網址讀取失敗（不影響其他清單正常使用）：",
                "\n".join(detail_lines),
            )

        # 若需集數檢查，自動分析並於發現異常時列出供確認
        if open_anomaly_on_done and episodes:
            report = analyze_playlist_anomalies(episodes)
            if report["has_anomalies"]:
                self._show_anomaly_modal(playlist_id, report)
            else:
                self.data_mgr.set_excluded_uids(playlist_id, pl.get("excluded_uids", []), confirmed=True)

    def _open_anomaly_check(self) -> None:
        pl = self.data_mgr.get_playlist(self.selected_playlist_id)
        if not pl or not pl.get("episodes"):
            self._set_status("此清單尚未讀取集數，請先點擊「🔄 重新整理」。")
            return
        report = analyze_playlist_anomalies(pl["episodes"])
        self._show_anomaly_modal(pl["id"], report)

    def _show_anomaly_modal(self, playlist_id: str, report: Dict[str, Any]) -> None:
        pl = self.data_mgr.get_playlist(playlist_id)
        if not pl:
            return
        modal = AnomalyReportModal(
            self.root,
            pl["name"],
            pl.get("episodes", []),
            pl.get("excluded_uids", []),
            report,
        )
        if modal.result_excluded is not None:
            self.data_mgr.set_excluded_uids(playlist_id, modal.result_excluded, confirmed=True)
            self._refresh_playlist_sidebar()
            self._render_selected_playlist()
            self._set_status(f"已更新集數檢查確認設定（排除 {len(modal.result_excluded)} 項）。")

    # --- 播放控制邏輯 ---

    def _start_tv_playback(self, specific_episode: Optional[Dict[str, Any]] = None) -> None:
        pl = self.data_mgr.get_playlist(self.selected_playlist_id)
        if not pl:
            return

        if not pl.get("episodes"):
            NoticeModal(
                self.root,
                "尚未讀取集數",
                f"清單「{pl['name']}」目前沒有集數資料。",
                "請先點擊「🔄 重新整理」讀取集數後再開始播放。",
            )
            return

        active_eps = self.data_mgr.get_active_episodes(pl["id"])
        if not active_eps:
            NoticeModal(
                self.root,
                "無可播放集數",
                "此清單中的所有集數都被設為排除狀態。",
                "請點擊「🔍 集數檢查」取消部分排除項目後再試。",
            )
            return

        mode = self.mode_var.get()
        self.data_mgr.save_last_selection(pl["id"], mode)
        self.active_playlist_id = pl["id"]
        self.active_mode = mode
        self.is_playing = True

        if specific_episode is not None:
            ep, notice = specific_episode, None
        else:
            ep, notice = self.data_mgr.pick_next_episode(pl["id"], mode, is_startup=True)

        if notice:
            self._set_status(notice)
        if ep:
            self._launch_episode(ep)
            self._show_remote_view()

    def _launch_episode(self, ep: Dict[str, Any]) -> None:
        if not self.active_playlist_id or not self.active_mode:
            return
        self.current_episode = ep
        self.data_mgr.update_last_started(self.active_playlist_id, self.active_mode, ep["uid"])
        self._update_remote_header()
        self.progress_bar["value"] = 0
        self.remote_prog_label.config(text="00:00 / 00:00 (0.0%)")
        self.remote_state_label.config(text="正在開啟影片...", fg=THEME["warning"])
        self.worker.play_episode(ep)

    def _play_next_manual(self) -> None:
        if not self.active_playlist_id or not self.active_mode:
            return
        cur_uid = self.current_episode["uid"] if self.current_episode else None
        ep, notice = self.data_mgr.pick_next_episode(
            self.active_playlist_id,
            self.active_mode,
            current_uid=cur_uid,
            is_startup=False,
        )
        if notice:
            self._set_status(notice)
        if ep:
            self._launch_episode(ep)

    def _stop_playback(self) -> None:
        self.is_playing = False
        self.current_episode = None
        self.worker.stop_tracking()
        self._show_launcher_view()

    def _reset_current_mode_record(self) -> None:
        pl = self.data_mgr.get_playlist(self.selected_playlist_id)
        if not pl:
            return
        mode = self.mode_var.get()
        self._confirm_and_reset(pl["id"], pl["name"], mode)

    def _reset_active_mode_record(self) -> None:
        if not self.active_playlist_id or not self.active_mode:
            return
        pl = self.data_mgr.get_playlist(self.active_playlist_id)
        if not pl:
            return
        self._confirm_and_reset(pl["id"], pl["name"], self.active_mode)

    def _confirm_and_reset(self, playlist_id: str, playlist_name: str, mode: str) -> None:
        confirm = ConfirmModal(
            self.root,
            "重置觀看紀錄",
            f"確定要重置「{playlist_name}」在【{MODE_LABELS[mode]}】模式下的觀看紀錄嗎？\n（其他清單及其他模式的紀錄不會受影響）",
            confirm_text="確定重置",
            danger=True,
        )
        if not confirm.result:
            return
        self.data_mgr.reset_mode_record(playlist_id, mode)
        self._render_selected_playlist()
        self._update_remote_header()
        self._set_status(f"已重置「{playlist_name}」— {MODE_LABELS[mode]} 紀錄。")

    def _update_remote_header(self) -> None:
        if not self.active_playlist_id or not self.active_mode:
            return
        pl = self.data_mgr.get_playlist(self.active_playlist_id)
        if not pl:
            return
        stats = self.data_mgr.get_mode_stats(self.active_playlist_id, self.active_mode)
        self.remote_pl_label.config(text=f"📺 {pl['name']}")
        self.remote_mode_badge.config(text=MODE_LABELS.get(self.active_mode, self.active_mode))

        if self.current_episode:
            ep = self.current_episode
            if ep.get("ep_start") is not None:
                if ep.get("is_combined") and ep.get("ep_end"):
                    ep_tag = f"第 {ep['ep_start']}-{ep['ep_end']} 集"
                else:
                    ep_tag = f"第 {ep['ep_start']} 集"
            else:
                ep_tag = f"第 {ep.get('index', '?')} 項"

            self.remote_ep_counter.config(
                text=f"目前集數：{ep_tag}（清單 {ep.get('index', '?')}/{stats['total']}）  ·  剩餘未看：{stats['remaining']} 集"
            )
            self.remote_ep_title.config(text=ep.get("title", ""))

    # --- 播放引擎回呼（於主執行緒安全執行） ---

    def _on_progress_update(self, prog: PlaybackProgress) -> None:
        if not self.current_episode or prog.episode_uid != self.current_episode.get("uid"):
            return
        pct = prog.ratio * 100.0
        self.progress_bar["value"] = pct
        self.remote_prog_label.config(
            text=f"{format_seconds(prog.current_time)} / {format_seconds(prog.duration)}  ({pct:.1f}%)"
        )
        if prog.is_ad:
            self.remote_state_label.config(text="⏳ 廣告播放中（不計入進度）", fg=THEME["warning"])
        elif prog.threshold_reached:
            self.remote_state_label.config(text="✓ 已達 90%（計為已看過）", fg=THEME["success"])
        else:
            self.remote_state_label.config(text=prog.status_text, fg=THEME["text_muted"])

    def _on_watched_threshold(self, uid: str) -> None:
        if not self.active_playlist_id or not self.active_mode:
            return
        if not self.current_episode or uid != self.current_episode.get("uid"):
            return
        self.data_mgr.mark_episode_watched(self.active_playlist_id, self.active_mode, uid, completed=True)
        self._update_remote_header()
        self._set_status("已看超過 90%，已自動寫入觀看紀錄。")

    def _on_episode_ended(self, uid: str, watched_ok: bool) -> None:
        if not self.is_playing or not self.active_playlist_id or not self.active_mode:
            return
        if not self.current_episode or uid != self.current_episode.get("uid"):
            return
        if watched_ok:
            self.data_mgr.mark_episode_watched(self.active_playlist_id, self.active_mode, uid, completed=True)

        # 一集播完 -> 自動播下一集，像看電視一樣
        ep, notice = self.data_mgr.pick_next_episode(
            self.active_playlist_id,
            self.active_mode,
            current_uid=uid,
            is_startup=False,
        )
        if notice:
            self._set_status(notice)
        if ep:
            self._set_status(f"本集播完，自動接續下一集：{ep['title']}")
            self._launch_episode(ep)

    def _on_worker_error(self, message: str) -> None:
        self._set_status("播放器發生錯誤")
        NoticeModal(self.root, "播放器提示", "執行播放時遇到問題：", message)

    def _on_browser_closed(self) -> None:
        self.is_playing = False
        self.current_episode = None
        self._set_status("播放視窗已關閉，隨時可重新開始播放。")
        if self.is_remote_mode:
            self._show_launcher_view()

    def _open_login_helper(self) -> None:
        LoginHelperModal(self.root, self.worker.open_url_for_login, self.worker.open_extensions_manager)

    def _set_status(self, text: str) -> None:
        self.status_label.config(text=text)

    def _on_close(self) -> None:
        for attr in ("_clock_after_id", "_resize_after_id", "_card_anim_id", "_mode_anim_id", "_bg_anim_id"):
            timer_id = getattr(self, attr, None)
            if timer_id is not None:
                try:
                    self.root.after_cancel(timer_id)
                except Exception:
                    pass
                setattr(self, attr, None)
        try:
            self.data_mgr.save()
        except Exception:
            pass
        self._set_status("正在安全關閉瀏覽器並保存登入狀態...")
        self.root.update_idletasks()
        self.worker.shutdown()
        self.worker.join(timeout=3.0)
        self.root.destroy()


# =============================================================================
# 8. 程式進入點
# =============================================================================

def main() -> None:
    root = tk.Tk()
    TVPlayerApp(root)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()