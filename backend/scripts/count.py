"""
숫자 세기 — CLAUDE.md 1단계

젠랭크 AI 추천 식당을 받아 식약처 자료와 맞춘다. 지역은 CLI 로 지정 (기본 인천 trio).
결과 파일명에 label 포함:
  - data/genrank_<label>_<날짜>.json       : 젠랭크 원본
  - data/mfds_i2630_<label>_<날짜>.json    : 식약처 행정처분 (주소 필터)
  - data/mfds_c004_<label>_<날짜>.json     : 식약처 위생등급 (주소 필터)
  - data/matches_<label>_<날짜>.csv        : 사람이 눈으로 확인할 매칭 후보
  - data/summary_<label>_<날짜>.json       : 숫자 요약

사용 (레포 루트에서):
  uv run --project backend backend/scripts/count.py                  # 인천 전체 (기본)
  uv run --project backend backend/scripts/count.py genrank          # 파트 A만
  uv run --project backend backend/scripts/count.py --label wider \\
     --regions seoul-gangnam,seoul-mapo,busan-seomyeon \\
     --mfds-filter "서울|부산"                                        # 지역 넓혀 재조사

규칙 (CLAUDE.md "꼭 지킬 것"):
  - 키는 .env 에만. 로그·에러에 URL 원문 찍지 않기 (식약처는 URL에 키).
  - 이름+주소 둘 다 맞아야 매칭. 애매하면 "확인 못함".
  - 공개기한 지난 처분 제외.
  - 매칭 CSV 는 "후보"이고 사람 확인 대상.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import httpx
from dotenv import load_dotenv
from rapidfuzz import fuzz, process

# Windows 콘솔 기본 cp949 에서 한국어/대시 깨짐 방지
for _s in (sys.stdout, sys.stderr):
    if hasattr(_s, "reconfigure") and (_s.encoding or "").lower() != "utf-8":
        _s.reconfigure(encoding="utf-8")

# 레포 루트: backend/scripts/count.py → parent.parent.parent
ROOT = Path(__file__).resolve().parent.parent.parent
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)

# 기본 조사 지역 — 인천 세 곳 (CLAUDE.md 1단계). CLI 로 override.
DEFAULT_REGION_SLUGS = ("incheon", "incheon-bupyeong", "incheon-songdo")
DEFAULT_LABEL = "incheon"
DEFAULT_MFDS_FILTER = "인천"
CATEGORY_KEY = "places-dining"

# 하루 100 한도 (일반 키). 이걸 넘을 것 같으면 중단하고 사람에게 물어본다.
GENRANK_DAILY_LIMIT = 100
GENRANK_MIN_INTERVAL_S = 6.1  # 분당 10회 = 6초 간격

# AI 답에서 셀 키워드 — "위생이나 처분을 말한 답이 몇 편인지"
HYGIENE_KEYWORDS = (
    "위생", "처분", "적발", "단속", "영업정지", "과태료", "시정명령",
    "식중독", "유통기한", "위생등급",
)


def today_kst() -> str:
    now = dt.datetime.now(dt.UTC) + dt.timedelta(hours=9)
    return now.strftime("%Y-%m-%d")


# ---------- 공통 유틸 ----------

def redact_url(url: str) -> str:
    """식약처 URL 은 경로에 키가 들어간다. 로그·에러에 그대로 노출 금지."""
    return re.sub(r"/api/[^/]+/", "/api/REDACTED/", url)


class RateBudget:
    """GenRank 호출 간 최소 간격 + 일일 한도 추적."""

    def __init__(self, min_interval_s: float, daily_limit: int):
        self.min_interval_s = min_interval_s
        self.daily_limit = daily_limit
        self.used = 0
        self._last = 0.0

    def before_call(self, cost: int = 1) -> None:
        if self.used + cost > self.daily_limit:
            raise RuntimeError(
                f"일일 한도 초과 예상: 쓴 {self.used} + 다음 {cost} > {self.daily_limit}. "
                "중단합니다."
            )
        gap = time.monotonic() - self._last
        if gap < self.min_interval_s:
            time.sleep(self.min_interval_s - gap)
        self._last = time.monotonic()

    def record(self, cost: int) -> None:
        self.used += cost


# ---------- 파트 A: 젠랭크 ----------

GENRANK_BASE = "https://www.genrank.com/api/v2"


def genrank_get(
    client: httpx.Client,
    path: str,
    params: dict,
    budget: RateBudget,
    cost: int = 1,
) -> dict:
    budget.before_call(cost=cost)
    url = f"{GENRANK_BASE}{path}"
    r = client.get(url, params=params, timeout=30.0)
    budget.record(cost=cost)
    if r.status_code == 429:
        # 분당 한도 걸림 — 60초 쉬고 1회 재시도
        time.sleep(60)
        r = client.get(url, params=params, timeout=30.0)
    r.raise_for_status()
    return r.json()


def fetch_genrank(date: str, label: str, region_slugs: tuple[str, ...]) -> dict:
    api_key = os.environ.get("GENRANK_API_KEY")
    if not api_key:
        sys.exit(".env 에 GENRANK_API_KEY 가 없음")

    headers = {"Authorization": f"Bearer {api_key}", "User-Agent": "kitchen-door/0.0.1"}
    budget = RateBudget(GENRANK_MIN_INTERVAL_S, GENRANK_DAILY_LIMIT)

    with httpx.Client(headers=headers) as client:
        # 1) 지역 목록
        print(f"[젠랭크][{label}] /regions 호출 ({len(region_slugs)}곳 대상)")
        regions_resp = genrank_get(client, "/regions", {"language": "ko"}, budget)
        all_regions = regions_resp.get("regions", [])
        wanted = {slug: None for slug in region_slugs}
        for r in all_regions:
            if r.get("slug") in wanted:
                wanted[r["slug"]] = r

        missing = [s for s, v in wanted.items() if v is None]
        if missing:
            sys.exit(f"지역을 못 찾았음: {missing}. /regions 응답 확인 필요")

        # places-dining 측정 여부 확인
        for slug, region in wanted.items():
            leaves = {leaf.get("key"): leaf for leaf in region.get("leaves", [])}
            leaf = leaves.get(CATEGORY_KEY)
            if not leaf or not leaf.get("published"):
                print(
                    f"  경고: {slug} 에 {CATEGORY_KEY} 측정이 없거나 미공개. "
                    f"leaf={leaf}"
                )
            else:
                print(
                    f"  {slug} ({region['name_ko']}): "
                    f"{leaf.get('weeks_measured')}주 측정"
                )

        # 2) 지역별 질문 목록
        region_questions: dict[str, list[dict]] = {}
        total_q = 0
        for slug, region in wanted.items():
            print(f"[젠랭크] /categories/{CATEGORY_KEY}/questions region={slug}")
            qresp = genrank_get(
                client,
                f"/categories/{CATEGORY_KEY}/questions",
                {"language": "ko", "region_id": region["id"]},
                budget,
            )
            qs = qresp.get("questions", [])
            # 공개된 질문만 (gate.published)
            published_qs = [q for q in qs if q.get("gate", {}).get("published")]
            region_questions[slug] = published_qs
            total_q += len(published_qs)
            print(f"  {slug}: 질문 {len(qs)}개 중 공개 {len(published_qs)}개")

        # 3) 예산 체크 — /questions/results 는 질문당 1건 차감
        projected = budget.used + total_q
        print(
            f"\n[예산] 지금까지 {budget.used}회, "
            f"결과 조회 예정 {total_q}건 → 총 {projected}/{GENRANK_DAILY_LIMIT}"
        )
        if projected > GENRANK_DAILY_LIMIT:
            sys.exit(
                "일일 한도 초과 예상. 질문 수를 줄이거나 공모전 트랙 키로 바꾸고 다시 실행."
            )

        # 4) 질문별 결과 (지역마다 /questions/results 로 batch)
        region_results: dict[str, dict] = {}
        for slug, qs in region_questions.items():
            if not qs:
                region_results[slug] = {"results": [], "missing": [], "unchanged": []}
                continue
            slugs = [q["slug"] for q in qs]
            region = wanted[slug]
            print(
                f"[젠랭크] /questions/results region={slug} 질문 {len(slugs)}개 "
                f"(차감 {len(slugs)}건)"
            )
            # 한 번에 최대 50개
            batched = {"results": [], "missing": [], "unchanged": []}
            for i in range(0, len(slugs), 50):
                chunk = slugs[i : i + 50]
                resp = genrank_get(
                    client,
                    "/questions/results",
                    {
                        "language": "ko",
                        "region_id": region["id"],
                        "slugs": ",".join(chunk),
                    },
                    budget,
                    cost=len(chunk),
                )
                batched["results"].extend(resp.get("results", []))
                batched["missing"].extend(resp.get("missing", []))
                batched["unchanged"].extend(resp.get("unchanged", []))
            region_results[slug] = batched

    out = {
        "date": date,
        "category": CATEGORY_KEY,
        "regions": {
            slug: {
                "id": region["id"],
                "slug": region["slug"],
                "name_ko": region["name_ko"],
            }
            for slug, region in wanted.items()
        },
        "questions": {
            slug: [
                {"id": q["id"], "slug": q["slug"], "text": q.get("text"), "intent": q.get("intent")}
                for q in qs
            ]
            for slug, qs in region_questions.items()
        },
        "results": region_results,
        "api_calls_used": budget.used,
    }
    path = DATA / f"genrank_{label}_{date}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n저장: {path}  (API 호출 {budget.used}회)")
    return out


# ---------- 파트 B: 식약처 ----------

MFDS_BASE = "http://openapi.foodsafetykorea.go.kr/api"

# 서비스별 필드 매핑 — 실제 응답으로 확인
MFDS_FIELDS = {
    "I2630": {  # 행정처분
        "name": "PRCSCITYPOINT_BSSHNM",
        "addr": "ADDR",
        "lcns": "LCNS_NO",
        "public_end": "PUBLIC_DT",  # 공개기한. 지난 건 제외.
    },
    "C004": {  # 위생등급
        "name": "BSSH_NM",
        "addr": "ADDR",
        "lcns": "LCNS_NO",
    },
}


def _parse_mfds_date(s: str | None) -> dt.date | None:
    if not s:
        return None
    s = str(s).strip()
    if not s or s == "-":
        return None
    # 흔한 포맷: "YYYY-MM-DD HH:MM:SS.s" / "YYYY-MM-DD" / "YYYYMMDD"
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y%m%d"):
        try:
            return dt.datetime.strptime(s[: len(fmt) + 4], fmt).date()
        except ValueError:
            continue
    try:
        return dt.datetime.strptime(s[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def mfds_fetch_service(service: str, date: str, label: str, addr_filter: str) -> list[dict]:
    """식약처 OpenAPI 한 서비스 전체를 받아 주소 필터(정규식) 통과하는 행만 반환.
    CLAUDE.md: I2630 은 공개기한(PUBLIC_DT) 지난 것 제외.
    """
    api_key = os.environ.get("FOODSAFETY_API_KEY")
    if not api_key:
        sys.exit(".env 에 FOODSAFETY_API_KEY 가 없음")

    fields = MFDS_FIELDS[service]
    today = _parse_mfds_date(today_kst())
    assert today is not None
    addr_re = re.compile(addr_filter)

    rows: list[dict] = []
    page = 1
    page_size = 1000
    total_count: int | None = None
    hidden_by_public_end = 0

    with httpx.Client() as client:
        while True:
            start = page
            end = page + page_size - 1
            url = f"{MFDS_BASE}/{api_key}/{service}/json/{start}/{end}"
            try:
                r = client.get(url, timeout=60.0)
            except httpx.HTTPError as e:
                print(f"[식약처 {service}] 요청 오류 ({redact_url(str(e))})")
                raise
            if r.status_code != 200:
                print(f"[식약처 {service}] HTTP {r.status_code}")
                r.raise_for_status()
            data = r.json()
            block = data.get(service, {})
            if total_count is None:
                total_count = int(block.get("total_count") or 0)
                print(f"[식약처 {service}] 전국 total_count={total_count}")
            batch = block.get("row", [])
            if not batch:
                break
            for row in batch:
                addr = row.get(fields["addr"], "") or ""
                if not addr_re.search(addr):
                    continue
                if "public_end" in fields:
                    pend = _parse_mfds_date(row.get(fields["public_end"]))
                    if pend is not None and pend < today:
                        hidden_by_public_end += 1
                        continue
                rows.append(row)
            got = len(batch)
            print(
                f"[식약처 {service}][{label}] {start}~{end} 수신 {got}건 "
                f"→ 필터({addr_filter}) 누적 {len(rows)}"
                + (f", 공개기한 지난 제외 {hidden_by_public_end}" if "public_end" in fields else "")
            )
            if got < page_size or (total_count and end >= total_count):
                break
            page += page_size
            time.sleep(0.5)

    path = DATA / f"mfds_{service.lower()}_{label}_{date}.json"
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"저장: {path}  ({len(rows)}건, 필터={addr_filter})")
    return rows


def fetch_mfds(date: str, label: str, addr_filter: str) -> dict:
    i2630 = mfds_fetch_service("I2630", date, label, addr_filter)
    c004 = mfds_fetch_service("C004", date, label, addr_filter)
    return {"I2630": i2630, "C004": c004}


# ---------- 매칭 + 요약 ----------

_NORMALIZE_RE = re.compile(r"[\s\(\)\[\]（）【】·_\-]+")


def normalize_name(name: str) -> str:
    if not name:
        return ""
    name = name.strip()
    # 괄호 내용 제거 (분점 표기 등)
    name = re.sub(r"\([^)]*\)", "", name)
    name = re.sub(r"\[[^\]]*\]", "", name)
    # 흔한 꼬리 제거
    for tail in ("본점", "분점", "지점", "점"):
        if name.endswith(tail):
            name = name[: -len(tail)]
    return _NORMALIZE_RE.sub("", name).lower()


def iter_ai_restaurants(genrank: dict) -> Iterable[dict]:
    """젠랭크 결과에서 AI가 추천한 식당(엔티티)을 지역별로 묶어 중복 없이."""
    for region_slug, region_data in genrank["results"].items():
        seen: dict[str, dict] = {}
        for result in region_data["results"]:
            for resp in result.get("responses", []):
                for ent in resp.get("entities", []) or []:
                    key = ent.get("id") or ent.get("slug") or ent.get("name")
                    if not key or key in seen:
                        continue
                    seen[key] = {
                        "region_slug": region_slug,
                        "entity_id": ent.get("id"),
                        "entity_slug": ent.get("slug"),
                        "name": ent.get("name"),
                    }
        yield from seen.values()


def count_hygiene_mentions(genrank: dict) -> dict:
    """AI 답(response_text) 중 위생/처분 언급이 들어간 질문 수."""
    per_region: dict[str, dict] = {}
    for region_slug, region_data in genrank["results"].items():
        total_q = 0
        matched_q = 0
        matched_samples = []
        for result in region_data["results"]:
            total_q += 1
            q_hit = False
            for resp in result.get("responses", []):
                text = resp.get("response_text") or ""
                if any(kw in text for kw in HYGIENE_KEYWORDS):
                    q_hit = True
                    break
            if q_hit:
                matched_q += 1
                matched_samples.append(
                    {
                        "slug": result.get("question", {}).get("slug"),
                        "text": result.get("question", {}).get("text"),
                    }
                )
        per_region[region_slug] = {
            "total_questions": total_q,
            "questions_mentioning_hygiene": matched_q,
            "samples": matched_samples[:5],
        }
    return per_region


def match_and_summarize(date: str, label: str, region_slugs: tuple[str, ...]) -> None:
    genrank = json.loads((DATA / f"genrank_{label}_{date}.json").read_text(encoding="utf-8"))
    i2630 = json.loads((DATA / f"mfds_i2630_{label}_{date}.json").read_text(encoding="utf-8"))
    c004 = json.loads((DATA / f"mfds_c004_{label}_{date}.json").read_text(encoding="utf-8"))

    def index_mfds(rows: list[dict], name_field: str) -> dict[str, list[dict]]:
        idx: dict[str, list[dict]] = {}
        for row in rows:
            n = normalize_name(row.get(name_field, ""))
            if not n:
                continue
            idx.setdefault(n, []).append(row)
        return idx

    i2630_name_field = MFDS_FIELDS["I2630"]["name"]
    c004_name_field = MFDS_FIELDS["C004"]["name"]
    i2630_idx = index_mfds(i2630, i2630_name_field)
    c004_idx = index_mfds(c004, c004_name_field)
    i2630_names = list(i2630_idx.keys())
    c004_names = list(c004_idx.keys())

    out_path = DATA / f"matches_{label}_{date}.csv"
    import csv

    ai_restaurants = list(iter_ai_restaurants(genrank))

    def best(name: str, names: list[str]) -> tuple[str, int] | None:
        if not names:
            return None
        hit = process.extractOne(name, names, scorer=fuzz.WRatio)
        if not hit:
            return None
        return hit[0], int(hit[1])

    matched_total = 0
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "지역", "AI 식당명", "AI slug", "GenRank 링크",
            "처분_업소명", "처분_주소", "처분_유형", "처분_확정일", "처분_기관", "처분_공개기한", "처분_유사도",
            "등급_업소명", "등급_주소", "등급_등급", "등급_지정기간", "등급_상태", "등급_유사도",
            "확인(사람)",  # 비워둠. 사람이 "O/X/애매" 적어 결정.
        ])
        for ai in ai_restaurants:
            norm = normalize_name(ai["name"] or "")
            s_hit = best(norm, i2630_names)
            g_hit = best(norm, c004_names)
            # CLAUDE.md: 이름+주소 둘 다 맞아야. 애매하면 비워둔다.
            # 1차: 이름 유사도 ≥85 를 "후보"로, 그 이하는 빈칸.
            s_row = i2630_idx[s_hit[0]][0] if s_hit and s_hit[1] >= 85 else {}
            g_row = c004_idx[g_hit[0]][0] if g_hit and g_hit[1] >= 85 else {}
            if s_row or g_row:
                matched_total += 1
            genrank_link = (
                f"https://www.genrank.com/places-dining/{ai['entity_slug']}"
                if ai.get("entity_slug") else ""
            )
            w.writerow([
                ai["region_slug"], ai["name"], ai.get("entity_slug") or "", genrank_link,
                s_row.get(i2630_name_field, ""), s_row.get("ADDR", ""),
                s_row.get("DSPS_TYPECD_NM", ""), s_row.get("DSPS_DCSNDT", ""),
                s_row.get("DSPS_INSTTCD_NM", ""), s_row.get("PUBLIC_DT", ""),
                s_hit[1] if s_hit else "",
                g_row.get(c004_name_field, ""), g_row.get("ADDR", ""),
                g_row.get("HG_ASGN_LV", ""),
                f"{g_row.get('ASGN_FROM','')}~{g_row.get('ASGN_TO','')}" if g_row else "",
                g_row.get("CLSBIZ_DVS_CD_NM", ""),
                g_hit[1] if g_hit else "",
                "",
            ])

    hygiene = count_hygiene_mentions(genrank)
    total_ai = len(ai_restaurants)
    summary = {
        "date": date,
        "ai_restaurants_total": total_ai,
        "ai_restaurants_per_region": {
            slug: sum(1 for ai in ai_restaurants if ai["region_slug"] == slug)
            for slug in region_slugs
        },
        "matches_name_fuzzy_>=85": matched_total,
        "hygiene_mentions_per_region": hygiene,
        "matches_csv": str(out_path),
        "다음_단계": (
            "matches_<date>.csv 를 사람이 눈으로 확인한 뒤 "
            "이름+주소 둘 다 맞는 곳이 5곳 이상이면 2단계로, "
            "1~4곳이면 지역 넓혀 다시, 0이면 멈추고 상의"
        ),
    }
    s_path = DATA / f"summary_{label}_{date}.json"
    s_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n요약: {s_path}")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


# ---------- 엔트리 ----------


def main() -> None:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="숫자 세기 — CLAUDE.md 1단계")
    parser.add_argument(
        "step",
        nargs="?",
        default="all",
        choices=["all", "genrank", "mfds", "match"],
    )
    parser.add_argument("--date", default=today_kst(), help="YYYY-MM-DD (기본: 오늘 KST)")
    parser.add_argument(
        "--label",
        default=DEFAULT_LABEL,
        help="데이터 라벨 (파일명에 포함). 기본: incheon",
    )
    parser.add_argument(
        "--regions",
        default=",".join(DEFAULT_REGION_SLUGS),
        help="콤마로 구분된 GenRank region slug. 기본: 인천 trio",
    )
    parser.add_argument(
        "--mfds-filter",
        default=DEFAULT_MFDS_FILTER,
        help="식약처 주소 필터 정규식. 기본: '인천'. 여러 지역: '서울|부산'",
    )
    args = parser.parse_args()

    region_slugs = tuple(s.strip() for s in args.regions.split(",") if s.strip())

    if args.step in ("all", "genrank"):
        fetch_genrank(args.date, args.label, region_slugs)
    if args.step in ("all", "mfds"):
        fetch_mfds(args.date, args.label, args.mfds_filter)
    if args.step in ("all", "match"):
        match_and_summarize(args.date, args.label, region_slugs)


if __name__ == "__main__":
    main()
