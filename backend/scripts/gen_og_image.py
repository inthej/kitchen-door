"""OG 이미지(1200x630 PNG) 생성 — Pillow 로 직접 드로잉.

실행: uv run --project backend backend/scripts/gen_og_image.py
결과: frontend/og-image.png
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = Path(__file__).resolve().parent.parent.parent
OUT = ROOT / "frontend" / "og-image.png"

# Windows 기본 Malgun Gothic, 없으면 fallback
FONT_CANDIDATES = [
    "C:/Windows/Fonts/malgun.ttf",
    "C:/Windows/Fonts/malgunbd.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
]


def get_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        p = Path(path)
        if p.exists():
            # bold 변종이 있으면 선호
            if bold:
                b = p.with_name(p.stem + "bd" + p.suffix)
                if b.exists():
                    return ImageFont.truetype(str(b), size)
            return ImageFont.truetype(str(p), size)
    print("[경고] 한글 폰트 없음 — 기본 폰트로 fallback (글자 깨질 수 있음)", file=sys.stderr)
    return ImageFont.load_default()


def make() -> None:
    W, H = 1200, 630
    # 배경: 좌상 → 우하 그라데이션 (F5F1EB → FFE9E3)
    bg = Image.new("RGB", (W, H), (245, 241, 235))
    overlay = Image.new("RGB", (W, H), (255, 233, 227))
    mask = Image.new("L", (W, H), 0)
    mdraw = ImageDraw.Draw(mask)
    # 대각선 그라데이션
    for y in range(H):
        for x in range(0, W, 8):
            t = int(255 * ((x + y) / (W + H)))
            mdraw.rectangle([x, y, x + 8, y + 1], fill=t)
    bg = Image.composite(overlay, bg, mask)

    d = ImageDraw.Draw(bg)

    # 상단 배지 (좌측 여백 70)
    badge = "🚪 주방문 · X-레이"
    badge_w, badge_h = 260, 44
    d.rounded_rectangle([70, 90, 70 + badge_w, 90 + badge_h], radius=22, fill=(232, 90, 79))
    bf = get_font(18, bold=True)
    d.text(
        (70 + badge_w // 2, 90 + badge_h // 2),
        badge,
        fill="white",
        font=bf,
        anchor="mm",
    )

    # 메인 카피
    h1_font = get_font(76, bold=True)
    d.text((70, 180), "AI가 추천한 맛집,", fill=(26, 24, 22), font=h1_font, anchor="lt")
    d.text((70, 270), "진짜 믿을만한가?", fill=(232, 90, 79), font=h1_font, anchor="lt")

    # 서브
    sub_font = get_font(24)
    d.text((70, 370), "ChatGPT · Claude · Gemini 추천을 공공데이터로 X-레이.", fill=(90, 82, 74), font=sub_font, anchor="lt")
    d.text((70, 406), "위생등급 · 행정처분 · 영업상태 · 💀 유령 식당 탐지.", fill=(90, 82, 74), font=sub_font, anchor="lt")

    # 핵심 수치 박스
    box_x, box_y = 70, 470
    box_w, box_h = 560, 110
    d.rounded_rectangle([box_x, box_y, box_x + box_w, box_y + box_h], radius=20, fill="white", outline=(233, 226, 215), width=1)
    small_font = get_font(14, bold=True)
    d.text((box_x + 22, box_y + 22), "2026-12-31 실측", fill=(138, 130, 120), font=small_font, anchor="lt")
    box_title_font = get_font(22, bold=True)
    d.text((box_x + 22, box_y + 60), "강남·마포·서면 AI 추천 467곳 중", fill=(26, 24, 22), font=box_title_font, anchor="lt")
    big_red = get_font(40, bold=True)
    d.text((box_x + box_w - 22, box_y + 55), "💀 25곳", fill=(232, 90, 79), font=big_red, anchor="rt")

    # 푸터
    foot_font = get_font(15)
    d.text((70, 605), "출처: GenRank.com · 식약처 · 행안부 LOCALDATA", fill=(138, 130, 120), font=foot_font, anchor="ls")

    # 우측 문 일러스트 (단순 직사각형 + 둥근 위쪽)
    door_x, door_y = 870, 130
    door_w, door_h = 240, 370
    # 그림자
    d.rounded_rectangle([door_x + 12, door_y + 12, door_x + 12 + door_w, door_y + 12 + door_h], radius=120, fill=(0, 0, 0, 20))
    # 문 본체 — 그라데이션 흉내 (세로 2단)
    d.rounded_rectangle([door_x, door_y, door_x + door_w, door_y + door_h], radius=120, fill=(142, 104, 85), outline=(142, 104, 85), width=6)
    # 손잡이
    d.ellipse([door_x + 195, door_y + 180, door_x + 215, door_y + 200], fill=(255, 209, 102), outline=(142, 104, 85), width=3)
    # 문 열림 암시 점선 (우측 호)
    for t in range(0, 20):
        y_ = door_y + 50 + t * 12
        x_ = door_x + door_w + 10 + int(25 * (1 - abs(t - 10) / 10))
        d.ellipse([x_ - 2, y_ - 2, x_ + 2, y_ + 2], fill=(232, 90, 79))

    OUT.parent.mkdir(parents=True, exist_ok=True)
    bg.save(OUT, "PNG", optimize=True)
    print(f"저장: {OUT}  ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    make()
