"""2-1 스펙 — 첫 화면 문구용 실수치 계산.

출력:
  - AI 답(response) 총 수, 위생/처분 키워드 들어간 답 수·비율
  - AI 추천 식당 총 수, 공개 중인 처분 기록 있는 식당 수
  - 샘플 질문 10개 (키워드 걸린 것 — 사람이 오탐 여부 확인용)

실행: uv run --project backend backend/scripts/calc_hero_numbers.py
API 호출 없음.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "scripts"))

from count import HYGIENE_KEYWORDS  # noqa: E402

DATA = ROOT / "data"
FRONT = ROOT / "frontend" / "data"
GENRANK = DATA / "genrank_live_2027-01-01.json"

if not GENRANK.exists():
    print(f"[에러] GenRank 원본 없음: {GENRANK}")
    sys.exit(1)

g = json.loads(GENRANK.read_text(encoding="utf-8"))

# --- 1. AI 답 단위 집계 ---
total_responses = 0
mentioned_responses = 0
mentioned_samples: list[dict] = []
keyword_counter: Counter = Counter()

for region_slug, region_data in g.get("results", {}).items():
    for result in region_data.get("results", []):
        q_text = (result.get("question", {}) or {}).get("text", "")
        for resp in result.get("responses", []):
            total_responses += 1
            text = resp.get("response_text") or ""
            hit_kws = [kw for kw in HYGIENE_KEYWORDS if kw in text]
            if hit_kws:
                mentioned_responses += 1
                for kw in hit_kws:
                    keyword_counter[kw] += 1
                if len(mentioned_samples) < 20:
                    snippet_i = max(0, text.find(hit_kws[0]) - 30)
                    mentioned_samples.append({
                        "region": region_slug,
                        "question": q_text,
                        "model": resp.get("model_id"),
                        "keywords": hit_kws,
                        "snippet": text[snippet_i:snippet_i + 180].replace("\n", " "),
                    })

ratio = mentioned_responses / total_responses * 100 if total_responses else 0.0

# --- 2. 식당별 집계 (현재 report_*.json 기준 — fuzzy 매칭 결과) ---
total_restaurants = 0
with_sanction = 0  # sections.sanction.status 가 'bad' 또는 'warn'
with_verified_hygiene = 0

for rp in sorted(FRONT.glob("report_*.json")):
    doc = json.loads(rp.read_text(encoding="utf-8"))
    for r in doc.get("restaurants", []):
        total_restaurants += 1
        sanc = (r.get("sections", {}).get("sanction", {}) or {}).get("status", "")
        hyg = (r.get("sections", {}).get("hygiene", {}) or {}).get("status", "") or ""
        if sanc in ("bad", "warn"):
            with_sanction += 1
        if hyg.startswith("ok"):
            with_verified_hygiene += 1

san_ratio = with_sanction / total_restaurants * 100 if total_restaurants else 0.0
hyg_ratio = with_verified_hygiene / total_restaurants * 100 if total_restaurants else 0.0

print("=" * 70)
print("AI 답 기준 (genrank_live_2027-01-01.json)")
print(f"  전체 답:              {total_responses:,}편")
print(f"  위생/처분 언급 답:    {mentioned_responses:,}편  ({ratio:.1f}%)")
print(f"  키워드별 매칭:")
for kw, n in keyword_counter.most_common():
    print(f"    {kw:8s} {n:,}")
print()
print("AI 추천 식당 기준 (frontend/data/report_*.json)")
print(f"  전체 AI 추천 식당:    {total_restaurants:,}곳")
print(f"  공개 중 처분 기록:    {with_sanction:,}곳  ({san_ratio:.1f}%)")
print(f"  위생등급 확인:        {with_verified_hygiene:,}곳  ({hyg_ratio:.1f}%)")
print("=" * 70)
print()
print("키워드 걸린 답 샘플 10개 (오탐 여부 사람이 확인):")
for i, s in enumerate(mentioned_samples[:10], 1):
    print(f"\n[{i}] [{s['region']}] {s['model']}")
    print(f"    Q: {s['question'][:60]}")
    print(f"    KW: {s['keywords']}")
    print(f"    …{s['snippet']}…")
