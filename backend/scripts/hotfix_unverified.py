"""hotfix — 검증 안 된 처분·유령 판정 전부 내리고 'unknown'으로 돌린다.

실행: uv run ./backend/scripts/hotfix_unverified.py  (API 호출 없음)

대상:
- frontend/data/report_*.json   : sections.sanction/status → unknown, addr → None
- frontend/data/search_*.json   : has_sanction → false, sanction → None
- frontend/data/index.json      : totals.ghost_restaurants → 0, 각 region.stats.ghost → 0
"""
import json
from pathlib import Path

D = Path(__file__).resolve().parents[2] / "frontend" / "data"


def save(p, d):
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


for p in D.glob("report_*.json"):
    d = json.loads(p.read_text(encoding="utf-8"))
    for r in d["restaurants"]:
        s = r["sections"]
        s["sanction"] = {"status": "unknown", "detail": "처분 기록 대조 전", "source": "식약처 I2630"}
        s["status"] = {"status": "unknown", "detail": "영업 상태 대조 전", "source": "행정안전부 공공데이터"}
        r["addr"] = None
    save(p, d)

for p in D.glob("search_*.json"):
    d = json.loads(p.read_text(encoding="utf-8"))
    for r in d["restaurants"]:
        r["has_sanction"], r["sanction"] = False, None
    save(p, d)

p = D / "index.json"
d = json.loads(p.read_text(encoding="utf-8"))
d["totals"]["ghost_restaurants"] = 0
for r in d["regions"]:
    if r.get("stats"):
        r["stats"]["ghost"] = 0
save(p, d)

print("hotfix 완료")
