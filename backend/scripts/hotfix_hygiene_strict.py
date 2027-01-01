"""hotfix — 위생등급 매칭을 엄격하게(정확 이름 일치) 다시 계산한다.

기존: fuzzy (유사도 82%+) → "몽"이 "몽슈슈"로 매칭되는 식의 오매칭 포함.
이후: 지역 주소 내 normalize_name 완전 일치만. 2건 이상이면 "확인 불가" 강등.

실행: uv run ./backend/scripts/hotfix_hygiene_strict.py  (API 호출 없음)
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "scripts"))

from count import (  # noqa: E402
    MFDS_FIELDS,
    REGION_ADDR_KEYWORDS,
    _hygiene_kind,
    normalize_name,
)

DATA = ROOT / "data"
FRONT = ROOT / "frontend" / "data"
C004_FILE = DATA / "mfds_c004_live_2027-01-01.json"

if not C004_FILE.exists():
    print(f"[에러] C004 원본 없음: {C004_FILE}")
    sys.exit(1)

c004 = json.loads(C004_FILE.read_text(encoding="utf-8"))
name_field = MFDS_FIELDS["C004"]["name"]
addr_field = MFDS_FIELDS["C004"]["addr"]

# 지역별로 이름-정규화 → 행 리스트 인덱스 구성 (주소 prefix 로 선 필터)
region_idx: dict[str, dict[str, list[dict]]] = {}
for slug, keywords in REGION_ADDR_KEYWORDS.items():
    rows = [r for r in c004 if any((r.get(addr_field) or "").startswith(k) for k in keywords)]
    idx: dict[str, list[dict]] = {}
    for r in rows:
        k = normalize_name(r.get(name_field, ""))
        if k:
            idx.setdefault(k, []).append(r)
    region_idx[slug] = idx

stats = {"total": 0, "confirmed": 0, "ambiguous": 0, "no_match": 0}

for p in sorted(FRONT.glob("report_*.json")):
    doc = json.loads(p.read_text(encoding="utf-8"))
    slug = doc.get("region_slug")
    idx = region_idx.get(slug, {})
    changed = False
    for r in doc["restaurants"]:
        stats["total"] += 1
        norm = normalize_name(r.get("name", ""))
        matches = idx.get(norm, []) if norm else []
        if len(matches) == 1:
            kind, detail = _hygiene_kind(matches[0])
            r["sections"]["hygiene"] = {
                "status": kind,
                "detail": detail,
                "source": "식약처 C004",
                "address": matches[0].get(addr_field),
            }
            stats["confirmed"] += 1
        elif len(matches) >= 2:
            r["sections"]["hygiene"] = {
                "status": "unknown",
                "detail": "위생등급 확인 불가 (같은 이름의 가게가 이 지역에 여러 곳)",
                "source": "식약처 C004",
            }
            stats["ambiguous"] += 1
        else:
            r["sections"]["hygiene"] = {
                "status": "unknown",
                "detail": "위생등급 미지정",
                "source": "식약처 C004",
            }
            stats["no_match"] += 1
        changed = True
    if changed:
        p.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

# index.json verified_hygiene 재계산
idx_path = FRONT / "index.json"
idx_doc = json.loads(idx_path.read_text(encoding="utf-8"))
grand_verified = 0
for region in idx_doc["regions"]:
    rf = region.get("report_file")
    if not rf:
        continue
    rp = FRONT / rf
    if not rp.exists() or not rp.is_file():
        continue
    rdoc = json.loads(rp.read_text(encoding="utf-8"))
    v = sum(
        1 for r in rdoc["restaurants"]
        if r["sections"].get("hygiene", {}).get("status", "").startswith("ok")
    )
    if region.get("stats"):
        region["stats"]["verified"] = v
    grand_verified += v
idx_doc["totals"]["verified_hygiene"] = grand_verified
idx_path.write_text(json.dumps(idx_doc, ensure_ascii=False, indent=2), encoding="utf-8")

print(f"식당 총: {stats['total']}")
print(f"  확정(1건): {stats['confirmed']}")
print(f"  불확실(2건+): {stats['ambiguous']}")
print(f"  미매칭: {stats['no_match']}")
print(f"  verified_hygiene 총합: {grand_verified}")
