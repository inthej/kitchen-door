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

# GenRank 호출 한도 — 공모전 개발 트랙(분당 30 / 하루 1,000) vs 일반 키(분당 10 / 하루 100).
# 일요일엔 공모전 트랙도 일반 키 수준으로 낮아짐 → KST 요일 기준 자동 판정.
GENRANK_LIMITS_WEEKDAY = {"daily": 1000, "min_interval_s": 2.1}   # 공모전 트랙 월~토
GENRANK_LIMITS_SUNDAY  = {"daily":  100, "min_interval_s": 6.1}   # 일요일 (공모전·일반 동일)
GENRANK_LIMITS_GENERAL = {"daily":  100, "min_interval_s": 6.1}   # 일반 키 (공모전 트랙 미신청)

def _gen_limits() -> dict:
    """오늘 KST 요일 + 환경변수(GENRANK_TRACK=general) 보고 한도 결정."""
    if os.environ.get("GENRANK_TRACK", "contest").lower() == "general":
        return GENRANK_LIMITS_GENERAL
    # 일요일 = weekday() 6
    kst_now = dt.datetime.now(dt.UTC) + dt.timedelta(hours=9)
    return GENRANK_LIMITS_SUNDAY if kst_now.weekday() == 6 else GENRANK_LIMITS_WEEKDAY

# 초기 값 — fetch_genrank 내부에서 _gen_limits() 로 다시 읽음
GENRANK_DAILY_LIMIT = GENRANK_LIMITS_WEEKDAY["daily"]
GENRANK_MIN_INTERVAL_S = GENRANK_LIMITS_WEEKDAY["min_interval_s"]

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
    limits = _gen_limits()
    print(
        f"[젠랭크] 오늘 쿼터: 분당 {int(60 / limits['min_interval_s'])}회 · "
        f"하루 {limits['daily']}회 (KST {'일요일' if (dt.datetime.now(dt.UTC) + dt.timedelta(hours=9)).weekday() == 6 else '평일'})"
    )
    budget = RateBudget(limits["min_interval_s"], limits["daily"])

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
            # 식약처 서버는 해외 IP 에서 간헐 타임아웃 → 최대 5번 재시도
            r = None
            last_exc = None
            for attempt in range(5):
                try:
                    r = client.get(url, timeout=120.0)
                    break
                except (httpx.ReadTimeout, httpx.ConnectTimeout, httpx.RemoteProtocolError, httpx.ReadError) as e:
                    last_exc = e
                    wait = min(30, 2 ** attempt)
                    print(
                        f"[식약처 {service}] 타임아웃/연결오류 page={page} "
                        f"(시도 {attempt+1}/5) — {wait}s 대기"
                    )
                    time.sleep(wait)
                except httpx.HTTPError as e:
                    # 다른 종류 에러는 즉시 실패
                    print(f"[식약처 {service}] 요청 오류 ({type(e).__name__})")
                    raise
            if r is None:
                print(f"[식약처 {service}] 5회 재시도 실패 — 해외 IP 차단 가능성")
                raise last_exc or RuntimeError("식약처 API 응답 없음")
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


# ---------- 파트 C: 행정안전부 LOCALDATA (일반음식점 영업상태) ----------
# data.go.kr > 식품_일반음식점 조회서비스 (매일 갱신, 2일 전 기준)
# https://www.data.go.kr/data/15154916/openapi.do

LOCALDATA_URL = "https://apis.data.go.kr/1741000/general_restaurants_v2/info_v2"
LOCALDATA_MAX_PER_PAGE = 100  # 문서 기준 최대
LOCALDATA_DAILY_LIMIT = 3000   # 일일 트래픽 한도

# GenRank region slug → LOCALDATA 개방자치단체코드(OPN_ATMY_GRP_CD)
# 2027-01-01 탐색 결과 (코드는 LOCALDATA 자체 체계)
LOCALDATA_REGION_CODES: dict[str, int] = {
    # 서울 25구 (전체 매핑 완료, 2027-01-01)
    "seoul-jongno":         3000000,
    "seoul-jung":           3010000,
    "seoul-yongsan":        3020000,
    "seoul-seongdong":      3030000,
    "seoul-gwangjin":       3040000,
    "seoul-dongdaemun":     3050000,
    "seoul-jungnang":       3060000,
    "seoul-seongbuk":       3070000,
    "seoul-gangbuk":        3080000,
    "seoul-dobong":         3090000,
    "seoul-nowon":          3100000,
    "seoul-eunpyeong":      3110000,
    "seoul-seodaemun":      3120000,
    "seoul-mapo":           3130000,
    "seoul-yangcheon":      3140000,
    "seoul-gangseo":        3150000,
    "seoul-guro":           3160000,
    "seoul-geumcheon":      3170000,
    "seoul-yeongdeungpo":   3180000,
    "seoul-dongjak":        3190000,
    "seoul-gwanak":         3200000,
    "seoul-seocho":         3210000,
    "seoul-gangnam":        3220000,
    "seoul-songpa":         3230000,
    "seoul-gangdong":       3240000,

    # 부산
    "busan-jung":           3250000,
    "busan-seo":            3260000,
    "busan-dong":           3270000,
    "busan-yeongdo":        3280000,
    "busan-seomyeon":       3290000,   # 부산진구 (서면)
    "busan-dongnae":        3300000,
    "busan-nam":            3310000,
    "busan-buk":            3320000,
    "busan-haeundae":       3330000,
    # 3340000 은 샘플에서 주소 없어 추정만 (saha?)
    "busan-gangseo":        3360000,
    "busan-yeonje":         3370000,
    "busan-suyeong":        3380000,
    "busan-sasang":         3390000,

    # 대구
    "daegu-dong":           3420000,
    "daegu-seo":            3430000,
    "daegu-buk":            3450000,
    "daegu-suseong":        3460000,
    "daegu-dalseo":         3470000,
    "daegu-dalseong":       3480000,

    # 인천
    "incheon-songdo":       3520000,  # 연수구 (송도)
    "incheon-namdong":      3530000,
    "incheon-bupyeong":     3540000,
    "incheon-gyeyang":      3550000,
    "incheon-ganghwa":      3570000,
    "incheon-ongjin":       3580000,

    # 대전
    "daejeon-dong":         3640000,
    "daejeon-jung":         3650000,
    "daejeon-seo":          3660000,
    "daejeon-yuseong":      3670000,
    "daejeon-daedeok":      3680000,

    # 울산
    "ulsan-jung":           3690000,
    "ulsan-nam":            3700000,
    "ulsan-dong":           3710000,
    "ulsan-buk":            3720000,
    "ulsan-ulju":           3730000,

    # 경기 (GenRank gg-* 기반, 2027-01-01 탐색)
    "gg-suwon":             3740000,  # 수원시
    "gg-bundang":           3780000,  # 성남시 분당구 (성남 전체 코드)
    "gg-uijeongbu":         3820000,  # 의정부시
    "gg-anyang":            3830000,  # 안양시
    "gg-bucheon":           3860000,  # 부천시
    "gg-gwangmyeong":       3900000,  # 광명시
    "gg-pyeongtaek":        3910000,  # 평택시
    "gg-ansan":             3930000,  # 안산시
    "gg-ilsan":             3940000,  # 고양시
    "gg-guri":              3980000,  # 구리시
    "gg-namyangju":         3990000,  # 남양주시
    "gg-siheung":           4010000,  # 시흥시
    "gg-gunpo":             4020000,  # 군포시
    "gg-hanam":             4040000,  # 하남시
    "gg-yongin":            4050000,  # 용인시
    "gg-paju":              4060000,  # 파주시
    "gg-gimpo":             4090000,  # 김포시
    "gg-dongtan":           5530000,  # 화성시 (동탄 포함)

    # 광역시 sido-level 은 시군구별 코드 합집합이라 단일 매핑 없음 — LOCALDATA 없이 리포트
    # (아래 시들은 LOCALDATA 단일 코드)
    "sejong":               5690000,  # 세종특별자치시
    "jeju":                 6510000,  # 제주시 (서귀포 6520000 은 별도)

    # 지방 단일 시 (GenRank 리스트 기반)
    "asan":                 4520000,  # 아산시 (충남)
    "cheonan":              4490000,  # 천안시 (충남)
    "cheongju":             5710000,  # 청주시 (충북)
    "pohang":               5020000,  # 포항시 (경북)
    "changwon":             5670000,  # 창원시 (경남, 진해 위주)
    "gimhae":               5350000,  # 김해시 (경남)
    "yangsan":              5380000,  # 양산시 (경남)
    "mokpo":                5780000,  # 목포시 (전남)
    "suncheon":             5790000,  # 순천시 (전남)
}


def _localdata_get(client: httpx.Client, decoded_key: str, params: dict, retries: int = 3) -> dict | None:
    """LOCALDATA 한 번 호출. 타임아웃 재시도. 실패 시 None."""
    p = {"serviceKey": decoded_key, "returnType": "json", **params}
    for attempt in range(retries):
        try:
            r = client.get(LOCALDATA_URL, params=p, timeout=30.0)
            if r.status_code == 200:
                return r.json().get("response", {}).get("body", {})
            return None
        except (httpx.ReadTimeout, httpx.ConnectTimeout, httpx.RemoteProtocolError):
            time.sleep(1 + attempt)
    return None


def localdata_lookup_by_name(
    client: httpx.Client, name: str, region_code: int, decoded_key: str
) -> list[dict]:
    """이름 LIKE + 자치단체코드 조합으로 매칭 식당 검색. 보통 0~3건."""
    params = {
        "pageNo": "1",
        "numOfRows": "10",
        "cond[OPN_ATMY_GRP_CD::EQ]": str(region_code),
        "cond[BPLC_NM::LIKE]": name,
    }
    body = _localdata_get(client, decoded_key, params)
    if not body:
        return []
    return body.get("items", {}).get("item") or []


def fetch_localdata(date: str, label: str, region_slugs: tuple[str, ...]) -> list[dict]:
    """전지역 다운 대신 AI 추천된 식당 이름만 개별 검색 (LIKE).
    200곳 × 1초 = ~3분. 전지역 다운(2시간+) 포기.
    """
    import urllib.parse

    raw = os.environ.get("DATA_GO_KR_API_KEY")
    if not raw:
        sys.exit(".env 에 DATA_GO_KR_API_KEY 가 없음")
    decoded = urllib.parse.unquote(raw)

    # 1) 저장된 GenRank 결과에서 AI 추천 식당 이름 + 지역 뽑기
    gr_path = DATA / f"genrank_{label}_{date}.json"
    if not gr_path.exists():
        sys.exit(
            f"{gr_path} 없음. 먼저 'genrank' 스텝을 돌리거나 label/date 를 맞추세요."
        )
    genrank = json.loads(gr_path.read_text(encoding="utf-8"))

    # region_slug → 자치단체코드 매핑 확인
    missing_codes = [s for s in region_slugs if not LOCALDATA_REGION_CODES.get(s)]
    if missing_codes:
        print(f"[LOCALDATA] 자치단체코드 없는 지역 건너뜀: {missing_codes}")

    # 지역별 AI 식당 리스트 (중복 제거)
    region_to_names: dict[str, set[str]] = {}
    for region_slug in region_slugs:
        if not LOCALDATA_REGION_CODES.get(region_slug):
            continue
        names: set[str] = set()
        rdata = genrank.get("results", {}).get(region_slug, {})
        for result in rdata.get("results", []):
            for resp in result.get("responses", []):
                for ent in resp.get("entities", []) or []:
                    nm = (ent.get("name") or "").strip()
                    if nm:
                        names.add(nm)
        region_to_names[region_slug] = names
        print(f"[LOCALDATA] {region_slug}: AI 식당 {len(names)}개 조회 예정")

    total_lookups = sum(len(s) for s in region_to_names.values())
    print(f"[LOCALDATA] 총 {total_lookups} 회 호출 예정 (일일 한도 {LOCALDATA_DAILY_LIMIT})")
    if total_lookups > LOCALDATA_DAILY_LIMIT:
        print(
            f"[LOCALDATA] ⚠️  한도 초과 예상 — 오늘 한도만큼만 수집하고 중단 "
            f"(나머지는 내일 KST 자정 리셋 후 재실행). 매칭 안 된 지역은 LOCALDATA 없이 리포트 생성됨."
        )

    # ThreadPoolExecutor 로 병렬 호출 (10 concurrent)
    from concurrent.futures import ThreadPoolExecutor, as_completed

    jobs = []
    for region_slug, names in region_to_names.items():
        code = LOCALDATA_REGION_CODES[region_slug]
        for name in sorted(names):
            jobs.append((region_slug, code, name))

    # 한도 초과 예상 시 오늘 쿼터 내에서만 처리. jobs 자르기.
    # 단, 기존 localdata 파일이 있으면 그 파일의 식당들은 skip (이미 수집됨)
    already_seen = set()
    old_ld_path = DATA / f"localdata_{label}_{date}.json"
    if old_ld_path.exists():
        try:
            old_ld = json.loads(old_ld_path.read_text(encoding="utf-8"))
            for row in old_ld:
                ai_nm = row.get("_ai_name")
                rg = row.get("_region_slug")
                if ai_nm and rg:
                    already_seen.add((rg, ai_nm))
            print(f"[LOCALDATA] 기존 파일에 {len(already_seen)} 항목 수집됨 — 재조회 skip")
        except Exception:
            pass

    jobs = [j for j in jobs if (j[0], j[2]) not in already_seen]
    if len(jobs) > LOCALDATA_DAILY_LIMIT:
        # 오늘 쿼터만큼만
        jobs = jobs[:LOCALDATA_DAILY_LIMIT]
        print(f"[LOCALDATA] 실제 호출 {len(jobs)} 회 (한도 내 컷)")

    all_rows: list[dict] = []
    # 기존 파일 내용도 합쳐서 보존
    if old_ld_path.exists():
        try:
            all_rows = json.loads(old_ld_path.read_text(encoding="utf-8"))
        except Exception:
            all_rows = []

    call_count = 0
    t0 = time.time()
    with httpx.Client() as client:
        def worker(job):
            region_slug, code, name = job
            hits = localdata_lookup_by_name(client, name, code, decoded)
            for h in hits:
                h["_ai_name"] = name
                h["_region_slug"] = region_slug
            return hits

        with ThreadPoolExecutor(max_workers=10) as pool:
            futures = [pool.submit(worker, j) for j in jobs]
            for i, fut in enumerate(as_completed(futures), 1):
                try:
                    hits = fut.result()
                    all_rows.extend(hits)
                except Exception as e:
                    print(f"  worker 오류: {e}")
                call_count += 1
                if i % 30 == 0 or i == len(futures):
                    elapsed = time.time() - t0
                    print(
                        f"  진행 {i}/{len(futures)}  매칭 누적 {len(all_rows)}  "
                        f"({elapsed:.0f}s, 평균 {elapsed/i:.2f}s/호출)"
                    )

    path = DATA / f"localdata_{label}_{date}.json"
    path.write_text(json.dumps(all_rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"\n저장: {path}  (총 {len(all_rows)}건 매칭, API 호출 {call_count}, 소요 {time.time()-t0:.0f}s)"
    )
    return all_rows


# ---------- 매칭 + 요약 ----------

_NORMALIZE_RE = re.compile(r"[\s\(\)\[\]（）【】·_\-]+")


def normalize_name(name: str) -> str:
    if not name:
        return ""
    name = name.strip()
    # 괄호 내용 제거 (분점 표기 등)
    name = re.sub(r"\([^)]*\)", "", name)
    name = re.sub(r"\[[^\]]*\]", "", name)
    # 흔한 꼬리 제거 (순서 중요 — 긴 것부터)
    for tail in (
        "전문점", "레스토랑", "음식점", "프랜차이즈",
        "코리아", "카페", "하우스", "가든", "식당", "빵집",
        "본점", "분점", "지점", "점",
    ):
        if name.endswith(tail):
            name = name[: -len(tail)]
            break  # 한 번만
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
    # LOCALDATA 는 있을 수도 없을 수도. 있으면 영업상태/폐업 체크에 쓴다.
    localdata_path = DATA / f"localdata_{label}_{date}.json"
    localdata = json.loads(localdata_path.read_text(encoding="utf-8")) if localdata_path.exists() else []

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

    # LOCALDATA 색인 (업소명 BPLC_NM)
    ld_idx = index_mfds(localdata, "BPLC_NM")
    ld_names = list(ld_idx.keys())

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
            "LD_업소명", "LD_주소", "LD_영업상태", "LD_폐업일", "LD_업종", "LD_유사도",
            "확인(사람)",  # 비워둠. 사람이 "O/X/애매" 적어 결정.
        ])
        for ai in ai_restaurants:
            norm = normalize_name(ai["name"] or "")
            s_hit = best(norm, i2630_names)
            g_hit = best(norm, c004_names)
            l_hit = best(norm, ld_names)
            # CLAUDE.md: 이름+주소 둘 다 맞아야. 애매하면 비워둔다.
            # 1차: 이름 유사도 ≥85 를 "후보"로, 그 이하는 빈칸.
            s_row = i2630_idx[s_hit[0]][0] if s_hit and s_hit[1] >= 85 else {}
            g_row = c004_idx[g_hit[0]][0] if g_hit and g_hit[1] >= 85 else {}
            l_row = ld_idx[l_hit[0]][0] if l_hit and l_hit[1] >= 85 else {}
            if s_row or g_row or l_row:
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
                l_row.get("BPLC_NM", ""),
                l_row.get("ROAD_NM_ADDR", "") or l_row.get("LOTNO_ADDR", ""),
                l_row.get("SALS_STTS_NM", ""),
                l_row.get("CLSBIZ_YMD", ""),
                l_row.get("BZSTAT_SE_NM", ""),
                l_hit[1] if l_hit else "",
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
        "sources_count": {
            "mfds_i2630 (처분)": len(i2630),
            "mfds_c004 (위생등급)": len(c004),
            "localdata (일반음식점 영업상태)": len(localdata),
        },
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


# ---------- 파트 D: X-레이 점수 계산 + 프론트용 리포트 내보내기 ----------
# frontend/data/report_<region>.json 으로 내보내서 프론트가 fetch 로 바로 읽음.

FRONTEND_DATA = ROOT / "frontend" / "data"

# 섹션별 상태 → 종합점수 가감치 (기준점 60 + 합산, 0~100 클램프)
SCORE_WEIGHTS = {
    "hygiene": {"ok_high": 25, "ok_mid": 20, "ok_low": 15, "bad": -15, "unknown": 0},
    "sanction": {"ok": 5, "warn": -10, "bad": -20, "unknown": 0},
    "status": {"ok": 20, "warn": -15, "bad": -35, "unknown": -10},
}


def _ld_status_kind(ld_row: dict) -> tuple[str, str]:
    """LOCALDATA 영업상태 → (status_key, detail 문구)"""
    s = (ld_row.get("SALS_STTS_NM") or "").strip()
    if "폐업" in s:
        return "bad", f"{s} · 폐업일 {ld_row.get('CLSBIZ_YMD','')}"
    if "정지" in s or "휴업" in s:
        return "warn", s
    if "정상" in s or "영업" in s:
        return "ok", s
    return "unknown", "영업상태 확인 불가"


def _hygiene_kind(c_row: dict) -> tuple[str, str]:
    """C004 위생등급 → (status_key, detail)"""
    lv = (c_row.get("HG_ASGN_LV") or "").strip()
    state = (c_row.get("CLSBIZ_DVS_CD_NM") or "").strip()
    if "매우우수" in lv:
        return "ok_high", f"위생등급 '매우우수' ({state})"
    if "우수" in lv:
        return "ok_mid", f"위생등급 '우수' ({state})"
    if "좋음" in lv or "적합" in lv:
        return "ok_low", f"위생등급 '{lv}' ({state})"
    if "취소" in state:
        return "bad", f"등급 지정 취소 ({state})"
    return "unknown", "위생등급 미지정"


def _sanction_kind(i_row: dict) -> tuple[str, str]:
    """I2630 처분 → (status_key, detail)"""
    typ = (i_row.get("DSPS_TYPECD_NM") or "").strip()
    start = (i_row.get("DSPS_BGNDT") or "").strip()
    if not typ:
        return "ok", "공개 중인 처분 기록 없음"
    if "폐쇄" in typ or "취소" in typ:
        return "bad", f"{typ} ({start})"
    if "정지" in typ:
        return "warn", f"{typ} ({start})"
    return "warn", f"{typ} ({start})"


def _compute_score(sections: dict) -> tuple[int, str]:
    """기준점 60 + 섹션 가중치 합산 → (점수 0-100, 등급)"""
    score = 60
    for sec_key, info in sections.items():
        if sec_key == "ai":
            continue
        w = SCORE_WEIGHTS.get(sec_key, {})
        score += w.get(info["status"], 0)
    score = max(0, min(100, score))
    if score >= 85:
        grade = "GREEN"
    elif score >= 60:
        grade = "YELLOW"
    elif score >= 40:
        grade = "ORANGE"
    else:
        grade = "RED"
    return score, grade


def export_reports(date: str, label: str, region_slugs: tuple[str, ...]) -> None:
    """지역별 frontend/data/report_<region>_<label>.json 생성.
    match 단계가 이미 돌았다고 가정 (지수·LOCALDATA·MFDS 파일 존재).
    """
    FRONTEND_DATA.mkdir(parents=True, exist_ok=True)
    genrank = json.loads((DATA / f"genrank_{label}_{date}.json").read_text(encoding="utf-8"))
    i2630 = json.loads((DATA / f"mfds_i2630_{label}_{date}.json").read_text(encoding="utf-8"))
    c004 = json.loads((DATA / f"mfds_c004_{label}_{date}.json").read_text(encoding="utf-8"))
    ld_path = DATA / f"localdata_{label}_{date}.json"
    localdata = json.loads(ld_path.read_text(encoding="utf-8")) if ld_path.exists() else []

    # name 정규화 인덱스
    def index_by_name(rows, name_field):
        idx: dict[str, list[dict]] = {}
        for row in rows:
            n = normalize_name(row.get(name_field, ""))
            if n:
                idx.setdefault(n, []).append(row)
        return idx

    # 전국 인덱스 (지역 매핑 없는 경우 fallback)
    i2630_idx_all = index_by_name(i2630, MFDS_FIELDS["I2630"]["name"])
    c004_idx_all = index_by_name(c004, MFDS_FIELDS["C004"]["name"])
    ld_idx_all = index_by_name(localdata, "BPLC_NM")

    def best_with_score(norm: str, names: list[str], threshold: int = 82) -> tuple[str, int] | None:
        """WRatio + token_set_ratio 결합 — 둘 중 더 높은 점수 기준."""
        if not names:
            return None
        hit_w = process.extractOne(norm, names, scorer=fuzz.WRatio)
        hit_t = process.extractOne(norm, names, scorer=fuzz.token_set_ratio)
        candidates = [h for h in (hit_w, hit_t) if h and h[1] >= threshold]
        if not candidates:
            return None
        win = max(candidates, key=lambda h: h[1])
        return (win[0], win[1])

    def best(norm: str, names: list[str], threshold: int = 82) -> str | None:
        hit = best_with_score(norm, names, threshold)
        return hit[0] if hit else None

    def region_scoped_idx(rows: list[dict], name_field: str, addr_field: str, keywords: list[str]) -> dict[str, list[dict]]:
        """현재 지역 주소(prefix)에 해당하는 식당만 이름 인덱스로 구성."""
        if not keywords:
            return index_by_name(rows, name_field)
        filtered = [r for r in rows if any((r.get(addr_field) or "").startswith(k) for k in keywords)]
        return index_by_name(filtered, name_field)

    # 지역별 엔티티 수집 및 점수 계산
    now_iso = dt.datetime.now(dt.UTC).astimezone(dt.timezone(dt.timedelta(hours=9))).isoformat(timespec="seconds")
    for region_slug in region_slugs:
        region_meta = genrank["regions"].get(region_slug, {})
        results = genrank["results"].get(region_slug, {}).get("results", [])

        # GenRank 측정 시점 — 응답들의 measured_at 중 최빈 날짜
        measured_dates: dict[str, int] = {}
        for result in results:
            for resp in result.get("responses", []):
                ma = resp.get("measured_at") or ""
                if ma:
                    d = ma[:10]  # YYYY-MM-DD
                    measured_dates[d] = measured_dates.get(d, 0) + 1
        measured_week = max(measured_dates.items(), key=lambda kv: kv[1])[0] if measured_dates else None

        # 지역 주소 범위 내로 위생등급·처분 인덱스 좁힘 — 타 지역 동명 가게 오매칭 방지
        region_keywords = REGION_ADDR_KEYWORDS.get(region_slug, [])
        if region_keywords:
            c004_idx = region_scoped_idx(c004, MFDS_FIELDS["C004"]["name"], MFDS_FIELDS["C004"]["addr"], region_keywords)
            i2630_idx = region_scoped_idx(i2630, MFDS_FIELDS["I2630"]["name"], MFDS_FIELDS["I2630"]["addr"], region_keywords)
        else:
            c004_idx = c004_idx_all
            i2630_idx = i2630_idx_all

        # LOCALDATA 는 _region_slug 메타로 현재 지역만 — 타 지역 폐업 가게에 유령 낙인 방지
        ld_region_rows = [r for r in localdata if r.get("_region_slug") == region_slug]
        ld_idx = index_by_name(ld_region_rows, "BPLC_NM") if ld_region_rows else ld_idx_all

        # 엔티티별로 어떤 질문·모델·추천 횟수 집계
        entities: dict[str, dict] = {}
        for result in results:
            q_text = result.get("question", {}).get("text", "")
            for resp in result.get("responses", []):
                model_name = resp.get("model_id", "")
                for ent in resp.get("entities", []) or []:
                    key = ent.get("id") or ent.get("slug") or ent.get("name")
                    if not key:
                        continue
                    if key not in entities:
                        entities[key] = {
                            "name": ent.get("name"),
                            "slug": ent.get("slug"),
                            "rank_sum": 0,
                            "count": 0,
                            "models": set(),
                            "models_count": {},
                            "questions": set(),
                            "quotes": [],  # AI 답 원문 스니펫 (식당 이름 주변 200자)
                        }
                    entities[key]["count"] += 1
                    entities[key]["rank_sum"] += ent.get("rank") or 0
                    if model_name:
                        entities[key]["models"].add(model_name)
                        entities[key]["models_count"][model_name] = (
                            entities[key]["models_count"].get(model_name, 0) + 1
                        )
                    if q_text:
                        entities[key]["questions"].add(q_text)
                    # AI 답 원문 스니펫 — 식당 이름 주변 200자 (심사 '놀라운 사실' 항목 강화)
                    if len(entities[key]["quotes"]) < 3:
                        resp_text = resp.get("response_text") or ""
                        ent_name = ent.get("name") or ""
                        if ent_name and resp_text:
                            idx = resp_text.find(ent_name)
                            if idx >= 0:
                                start = max(0, idx - 80)
                                end = min(len(resp_text), idx + len(ent_name) + 140)
                                snippet = resp_text[start:end].replace("\n", " ").strip()
                                if len(snippet) > 20:
                                    entities[key]["quotes"].append({
                                        "model": model_name,
                                        "question": q_text[:60],
                                        "text": snippet,
                                    })

        restaurants = []
        for ent in entities.values():
            norm = normalize_name(ent["name"] or "")
            sections: dict[str, dict] = {}

            # AI 섹션 (정보 표시용, 점수 반영 X)
            sections["ai"] = {
                "status": "info",
                "detail": f"{len(ent['models'])}개 AI 모델 · {ent['count']}번 언급",
                "models": sorted(ent["models"]),
                "models_count": dict(sorted(ent["models_count"].items(), key=lambda kv: -kv[1])),
                "question_count": len(ent["questions"]),
                "quotes": ent.get("quotes", [])[:3],
            }

            # 위생등급
            c_row = None
            c_name = best(norm, list(c004_idx.keys()))
            if c_name:
                c_row = c004_idx[c_name][0]
                kind, detail = _hygiene_kind(c_row)
                sections["hygiene"] = {"status": kind, "detail": detail, "source": "식약처 C004", "address": c_row.get("ADDR")}
            else:
                sections["hygiene"] = {"status": "unknown", "detail": "위생등급 미지정", "source": "식약처 C004"}

            # 처분
            i_row = None
            i_name = best(norm, list(i2630_idx.keys()))
            if i_name:
                i_row = i2630_idx[i_name][0]
                kind, detail = _sanction_kind(i_row)
                sections["sanction"] = {"status": kind, "detail": detail, "source": "식약처 I2630", "address": i_row.get("ADDR")}
            else:
                sections["sanction"] = {"status": "ok", "detail": "공개 중인 처분 기록 없음", "source": "식약처 I2630"}

            # 영업상태 / 폐업
            # - 주소 fallback 용으론 느슨한 매칭 허용 (82)
            # - '유령 식당(bad)' 낙인은 강한 주장이니 오매칭 방지 위해 엄격 (점수≥95 AND 정규화 이름 4자↑)
            l_row = None
            l_hit = best_with_score(norm, list(ld_idx.keys()), threshold=82)
            if l_hit:
                l_name, l_score = l_hit
                l_row = ld_idx[l_name][0]
                kind, detail = _ld_status_kind(l_row)
                # 유령 판정은 높은 신뢰도 필요 — 아니면 unknown 으로 강등 (주소·업종만 유지)
                if kind == "bad" and (l_score < 95 or len(norm) < 4):
                    kind = "unknown"
                    detail = "폐업 기록 후보 있으나 이름 매칭 불확실 — 수동 확인 필요"
                sections["status"] = {
                    "status": kind,
                    "detail": detail,
                    "source": "행정안전부 공공데이터",
                    "address": l_row.get("ROAD_NM_ADDR") or l_row.get("LOTNO_ADDR"),
                    "business_type": l_row.get("BZSTAT_SE_NM"),
                }
            else:
                sections["status"] = {"status": "unknown", "detail": "공식 영업 정보를 찾지 못했어요", "source": "행정안전부 공공데이터"}

            # 식당 대표 주소 — LOCALDATA(도로명) > C004 > I2630 순
            best_addr = (
                sections["status"].get("address")
                or (c_row.get("ADDR") if c_row else None)
                or (i_row.get("ADDR") if i_row else None)
            )

            score, grade = _compute_score(sections)
            restaurants.append({
                "name": ent["name"],
                "slug": ent["slug"],
                "addr": best_addr,
                "ai_models": sorted(ent["models"]),
                "ai_count": ent["count"],
                "mean_rank": round(ent["rank_sum"] / ent["count"], 2) if ent["count"] else None,
                "score": score,
                "grade": grade,
                "sections": sections,
            })

        restaurants.sort(key=lambda r: (-r["ai_count"], r.get("mean_rank") or 999))

        out = {
            "region_slug": region_slug,
            "region_name_ko": region_meta.get("name_ko", region_slug),
            "updated_at": now_iso,
            "measured_week": measured_week,  # GenRank 응답의 measured_at 최빈 날짜 (YYYY-MM-DD)
            "label": label,
            "count": len(restaurants),
            "source_counts": {
                "mfds_i2630": len(i2630),
                "mfds_c004": len(c004),
                "localdata": len(localdata),
            },
            "restaurants": restaurants,
        }
        out_path = FRONTEND_DATA / f"report_{region_slug}.json"
        out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        ghost = sum(1 for r in restaurants if r["sections"].get("status", {}).get("status") == "bad")
        verified = sum(1 for r in restaurants if r["sections"].get("hygiene", {}).get("status", "").startswith("ok"))
        print(
            f"  [{region_slug}] {len(restaurants)}곳 | 평균점수 "
            f"{round(sum(r['score'] for r in restaurants)/len(restaurants), 1) if restaurants else 0} "
            f"| 유령 {ghost} | 위생등급 {verified}  →  {out_path.name}"
        )

    # 전체 합산 통계 (히어로 배너용)
    grand_total = 0
    grand_ghost = 0
    grand_verified = 0
    grand_sanction = 0
    per_region_stats = {}
    for slug in region_slugs:
        p = FRONTEND_DATA / f"report_{slug}.json"
        if not p.exists():
            continue
        r = json.loads(p.read_text(encoding="utf-8"))
        rs = r.get("restaurants", [])
        g = sum(1 for x in rs if x.get("sections", {}).get("status", {}).get("status") == "bad")
        v = sum(1 for x in rs if (x.get("sections", {}).get("hygiene", {}).get("status", "") or "").startswith("ok"))
        sa = sum(1 for x in rs if (x.get("sections", {}).get("sanction", {}).get("status", "") or "") in ("bad", "warn"))
        grand_total += len(rs)
        grand_ghost += g
        grand_verified += v
        grand_sanction += sa
        per_region_stats[slug] = {"total": len(rs), "ghost": g, "verified": v, "sanction": sa}

    # 가상 '전체' 합산 리포트 — 현재 비활성 (구 리스트 만으로 충분, 혼동 방지)
    # 나중에 필요하면 seoul-all / gg-all 다시 활성화.
    virtual_sido_groups = {}
    virtual_slugs = []
    for vslug, meta in virtual_sido_groups.items():
        child_slugs = [s for s in region_slugs if meta["match"](s)]
        if not child_slugs:
            continue
        # 중복 제거 (이름 기준) + ai_count 합산
        merged: dict[str, dict] = {}
        for cs in child_slugs:
            cp = FRONTEND_DATA / f"report_{cs}.json"
            if not cp.exists():
                continue
            cr = json.loads(cp.read_text(encoding="utf-8"))
            for x in cr.get("restaurants", []):
                key = (x.get("name") or "").strip()
                if not key:
                    continue
                if key in merged:
                    # 여러 구에서 언급된 체인 — ai_count 합산
                    merged[key]["ai_count"] = merged[key].get("ai_count", 0) + x.get("ai_count", 0)
                    merged[key]["ai_models"] = sorted(set(merged[key].get("ai_models", [])) | set(x.get("ai_models", [])))
                else:
                    merged[key] = dict(x)
        all_list = list(merged.values())
        all_list.sort(key=lambda r: (-(r.get("ai_count") or 0), r.get("mean_rank") or 999))
        vg = sum(1 for x in all_list if x.get("sections", {}).get("status", {}).get("status") == "bad")
        vv = sum(1 for x in all_list if (x.get("sections", {}).get("hygiene", {}).get("status", "") or "").startswith("ok"))
        vout = {
            "region_slug": vslug,
            "region_name_ko": meta["name_ko"],
            "updated_at": now_iso,
            "label": label,
            "count": len(all_list),
            "source_counts": {
                "mfds_i2630": len(i2630),
                "mfds_c004": len(c004),
                "localdata": len(localdata),
            },
            "restaurants": all_list,
            "virtual_sido": True,
            "child_regions": child_slugs,
        }
        (FRONTEND_DATA / f"report_{vslug}.json").write_text(
            json.dumps(vout, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        per_region_stats[vslug] = {"total": len(all_list), "ghost": vg, "verified": vv}
        virtual_slugs.append((vslug, meta["name_ko"]))
        print(f"  [가상] {vslug} ({meta['name_ko']}): {len(all_list)}곳 합산 | 유령 {vg} | 위생등급 {vv}")

    # 원래 region_slugs 앞에 virtual_slugs 를 해당 시도 그룹 앞에 삽입 — 프론트가 alphabet 정렬 하니 그냥 concat
    region_slugs_for_index = tuple(list(region_slugs) + [s for s, _ in virtual_slugs])

    # 전체 인덱스 (프론트 '지역 선택' 화면용)
    region_entries = [
        {
            "slug": slug,
            "name_ko": genrank["regions"].get(slug, {}).get("name_ko", slug),
            "report_file": f"report_{slug}.json",
            "search_file": f"search_{slug}.json" if (FRONTEND_DATA / f"search_{slug}.json").exists() else None,
            "stats": per_region_stats.get(slug, {}),
        }
        for slug in region_slugs
    ]
    # 위생등급 검색만 가능한 시군구 (GenRank 측정 없지만 REGION_ADDR_KEYWORDS 매핑 있음)
    search_only_slugs = sorted(set(REGION_ADDR_KEYWORDS.keys()) - set(region_slugs))
    for slug in search_only_slugs:
        search_path = FRONTEND_DATA / f"search_{slug}.json"
        if not search_path.exists():
            continue  # search 파일 없으면 skip
        # name_ko 는 search 파일 안에서 추출 시도 (또는 slug 그대로)
        try:
            s = json.loads(search_path.read_text(encoding="utf-8"))
            name_ko = s.get("region_name_ko") or slug
            count = s.get("count", 0)
        except Exception:
            name_ko, count = slug, 0
        region_entries.append({
            "slug": slug,
            "name_ko": name_ko,
            "report_file": None,  # AI 추천 없음
            "search_file": f"search_{slug}.json",
            "stats": {"total": count, "ghost": 0, "verified": count},
            "search_only": True,
        })
    # 가상 sido (seoul-all, gg-all) — 검색 인덱스도 합산해서 만듦
    for vslug, vname in virtual_slugs:
        region_entries.append({
            "slug": vslug,
            "name_ko": vname,
            "report_file": f"report_{vslug}.json",
            "search_file": f"search_{vslug}.json",
            "stats": per_region_stats.get(vslug, {}),
            "virtual_sido": True,
        })

    # AI 답 원문 단위 위생/처분 언급 집계 — 첫 화면 히어로 문구용
    ai_answers_total = 0
    ai_answers_mentioning_hygiene = 0
    for _region_slug, region_data in genrank.get("results", {}).items():
        for result in region_data.get("results", []):
            for resp in result.get("responses", []):
                ai_answers_total += 1
                text = resp.get("response_text") or ""
                if any(kw in text for kw in HYGIENE_KEYWORDS):
                    ai_answers_mentioning_hygiene += 1

    index_out = {
        "updated_at": now_iso,
        "totals": {
            "regions": len(region_slugs),
            "ai_restaurants": grand_total,
            "ghost_restaurants": grand_ghost,
            "verified_hygiene": grand_verified,
            "ai_answers_total": ai_answers_total,
            "ai_answers_mentioning_hygiene": ai_answers_mentioning_hygiene,
            "restaurants_with_sanction": grand_sanction,
        },
        "regions": region_entries,
    }
    (FRONTEND_DATA / "index.json").write_text(
        json.dumps(index_out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"  index → {FRONTEND_DATA / 'index.json'}")


# 자치단체명 → 주소 prefix 매핑 (search_index 용)
# GenRank region slug → 식약처 주소 매칭 키워드 (복수 가능)
REGION_ADDR_KEYWORDS: dict[str, list[str]] = {
    "seoul-jongno":        ["서울특별시 종로구"],
    "seoul-jung":          ["서울특별시 중구"],
    "seoul-yongsan":       ["서울특별시 용산구"],
    "seoul-seongdong":     ["서울특별시 성동구"],
    "seoul-gwangjin":      ["서울특별시 광진구"],
    "seoul-dongdaemun":    ["서울특별시 동대문구"],
    "seoul-jungnang":      ["서울특별시 중랑구"],
    "seoul-seongbuk":      ["서울특별시 성북구"],
    "seoul-gangbuk":       ["서울특별시 강북구"],
    "seoul-dobong":        ["서울특별시 도봉구"],
    "seoul-nowon":         ["서울특별시 노원구"],
    "seoul-eunpyeong":     ["서울특별시 은평구"],
    "seoul-seodaemun":     ["서울특별시 서대문구"],
    "seoul-mapo":          ["서울특별시 마포구"],
    "seoul-yangcheon":     ["서울특별시 양천구"],
    "seoul-gangseo":       ["서울특별시 강서구"],
    "seoul-guro":          ["서울특별시 구로구"],
    "seoul-geumcheon":     ["서울특별시 금천구"],
    "seoul-yeongdeungpo":  ["서울특별시 영등포구"],
    "seoul-dongjak":       ["서울특별시 동작구"],
    "seoul-gwanak":        ["서울특별시 관악구"],
    "seoul-seocho":        ["서울특별시 서초구"],
    "seoul-gangnam":       ["서울특별시 강남구"],
    "seoul-songpa":        ["서울특별시 송파구"],
    "seoul-gangdong":      ["서울특별시 강동구"],
    "busan-seomyeon":      ["부산광역시 부산진구"],
    "busan-haeundae":      ["부산광역시 해운대구"],
    "incheon-songdo":      ["인천광역시 연수구"],
    "incheon-bupyeong":    ["인천광역시 부평구"],
    "daegu-suseong":       ["대구광역시 수성구"],

    # 경기
    "gg-suwon":            ["경기도 수원시"],
    "gg-bundang":          ["경기도 성남시"],
    "gg-uijeongbu":        ["경기도 의정부시"],
    "gg-anyang":           ["경기도 안양시"],
    "gg-bucheon":          ["경기도 부천시"],
    "gg-gwangmyeong":      ["경기도 광명시"],
    "gg-pyeongtaek":       ["경기도 평택시"],
    "gg-ansan":            ["경기도 안산시"],
    "gg-ilsan":            ["경기도 고양시"],
    "gg-guri":             ["경기도 구리시"],
    "gg-namyangju":        ["경기도 남양주시"],
    "gg-siheung":          ["경기도 시흥시"],
    "gg-gunpo":            ["경기도 군포시"],
    "gg-hanam":            ["경기도 하남시"],
    "gg-yongin":           ["경기도 용인시"],
    "gg-paju":             ["경기도 파주시"],
    "gg-gimpo":            ["경기도 김포시"],
    "gg-dongtan":          ["경기도 화성시"],

    # 광역시 sido-level
    "busan":               ["부산광역시"],
    "daegu":               ["대구광역시"],
    "incheon":             ["인천광역시"],
    "gwangju":             ["광주광역시", "전남광주통합특별시"],
    "gwangju-sangmu":      ["광주광역시 서구", "전남광주통합특별시 서구"],
    "daejeon":             ["대전광역시"],
    "daejeon-dunsan":      ["대전광역시 서구"],
    "ulsan":               ["울산광역시"],
    "sejong":              ["세종특별자치시"],
    "jeju":                ["제주특별자치도"],

    # 지방 단일 시
    "asan":                ["충청남도 아산시"],
    "cheonan":             ["충청남도 천안시"],
    "cheongju":            ["충청북도 청주시"],
    "chuncheon":           ["강원특별자치도 춘천시", "강원도 춘천시"],
    "gangneung":           ["강원특별자치도 강릉시", "강원도 강릉시"],
    "wonju":               ["강원특별자치도 원주시", "강원도 원주시"],
    "pohang":              ["경상북도 포항시"],
    "gumi":                ["경상북도 구미시"],
    "changwon":            ["경상남도 창원시"],
    "gimhae":              ["경상남도 김해시"],
    "yangsan":             ["경상남도 양산시"],
    "jinju":               ["경상남도 진주시"],
    "mokpo":               ["전남광주통합특별시 목포시", "전라남도 목포시"],
    "suncheon":            ["전남광주통합특별시 순천시", "전라남도 순천시"],
    "yeosu":               ["전남광주통합특별시 여수시", "전라남도 여수시"],
    "jeonju":              ["전북특별자치도 전주시", "전라북도 전주시"],
    "iksan":               ["전북특별자치도 익산시", "전라북도 익산시"],
}


REGION_NAME_KO: dict[str, str] = {}  # slug → 시군구 이름 (search-only 엔트리용)


def _auto_extend_region_addr_keywords() -> None:
    """frontend/index.html 의 fixed 시군구 리스트 regex 파싱 →
    시도 prefix 조합해서 REGION_ADDR_KEYWORDS 자동 확장.
    수동 매핑과 충돌 시 수동 매핑 우선. REGION_NAME_KO 도 같이 채움.
    """
    html_path = ROOT / "frontend" / "index.html"
    if not html_path.exists():
        return
    html = html_path.read_text(encoding="utf-8")
    # 시도 prefix 규칙: JS 배열명 → (한글 prefix 여러 개)
    sido_map = {
        "SEOUL_GU":     ["서울특별시"],
        "BUSAN_GU":     ["부산광역시"],
        "DAEGU_GU":     ["대구광역시"],
        "INCHEON_GU":   ["인천광역시"],
        "GWANGJU_GU":   ["광주광역시", "전남광주통합특별시"],
        "DAEJEON_GU":   ["대전광역시"],
        "ULSAN_GU":     ["울산광역시"],
        "JEJU_GU":      ["제주특별자치도"],
        "GG_SI":        ["경기도"],
        "GANGWON_SI":   ["강원특별자치도", "강원도"],
        "CHUNGBUK_SI":  ["충청북도"],
        "CHUNGNAM_SI":  ["충청남도"],
        "JEONBUK_SI":   ["전북특별자치도", "전라북도"],
        "JEONNAM_SI":   ["전남광주통합특별시", "전라남도"],
        "GYEONGBUK_SI": ["경상북도"],
        "GYEONGNAM_SI": ["경상남도"],
    }
    import re
    added = 0
    for arr_name, sido_prefixes in sido_map.items():
        m = re.search(rf"const {arr_name} = \[(.*?)\];", html, re.S)
        if not m:
            continue
        # 엔트리: ["slug","name_ko", ...] 형태
        entries = re.findall(r'\["([^"]+)","([^"]+)"', m.group(1))
        for slug, name in entries:
            REGION_NAME_KO[slug] = name
            if slug in REGION_ADDR_KEYWORDS:
                continue  # 이미 수동 매핑 있음
            # name 에 "시"/"구"/"군" 이 포함됨 ("수원시", "강남구" 등)
            REGION_ADDR_KEYWORDS[slug] = [f"{sp} {name}" for sp in sido_prefixes]
            added += 1
    if added:
        print(f"[REGION_ADDR_KEYWORDS] 자동 확장: +{added} 시군구 (총 {len(REGION_ADDR_KEYWORDS)})")


_auto_extend_region_addr_keywords()


def _build_virtual_search(vslug: str, vname: str, child_slugs: list[str], now_iso: str) -> None:
    """virtual sido search 파일 — 자식 지역 search_*.json 합치기 (이름 중복 제거, ai_count 합산)."""
    merged: dict[str, dict] = {}
    for cs in child_slugs:
        cp = FRONTEND_DATA / f"search_{cs}.json"
        if not cp.exists():
            continue
        cr = json.loads(cp.read_text(encoding="utf-8"))
        for x in cr.get("restaurants", []):
            key = (x.get("name") or "").strip()
            if not key:
                continue
            if key in merged:
                merged[key]["ai_count"] = merged[key].get("ai_count", 0) + x.get("ai_count", 0)
                if x.get("has_sanction"):
                    merged[key]["has_sanction"] = True
                    merged[key]["sanction"] = x.get("sanction") or merged[key].get("sanction")
            else:
                merged[key] = dict(x)
    all_list = list(merged.values())
    all_list.sort(key=lambda r: (-r.get("ai_count", 0), r.get("name", "")))
    out = {
        "region_slug": vslug,
        "region_name_ko": vname,
        "updated_at": now_iso,
        "count": len(all_list),
        "source": f"{vname} — 자식 시군구 위생등급 식당 합산",
        "restaurants": all_list,
    }
    (FRONTEND_DATA / f"search_{vslug}.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    ai_n = sum(1 for r in all_list if r.get("ai_count", 0) > 0)
    san_n = sum(1 for r in all_list if r.get("has_sanction"))
    print(f"  [가상 검색] {vslug} ({vname}): {len(all_list)}곳 합산 | AI 포함 {ai_n} | 처분 {san_n}")


def export_search_indexes(date: str, label: str, region_slugs: tuple[str, ...]) -> None:
    """지역별 search_<region>.json 생성 — '동네 검색' 탭용.
    C004 위생등급 보유 식당을 주소 prefix 로 지역별 분리 + AI 추천·처분 매칭 정보 첨부.
    """
    FRONTEND_DATA.mkdir(parents=True, exist_ok=True)
    c004 = json.loads((DATA / f"mfds_c004_{label}_{date}.json").read_text(encoding="utf-8"))
    i2630 = json.loads((DATA / f"mfds_i2630_{label}_{date}.json").read_text(encoding="utf-8"))
    genrank = json.loads((DATA / f"genrank_{label}_{date}.json").read_text(encoding="utf-8"))

    # I2630 처분 인덱스 (이름 정규화 → 원본)
    sanction_idx: dict[str, dict] = {}
    for row in i2630:
        n = normalize_name(row.get("PRCSCITYPOINT_BSSHNM", ""))
        if n:
            sanction_idx[n] = row  # 같은 이름 여러 건이면 최신 것이 덮어씀

    now_iso = dt.datetime.now(dt.UTC).astimezone(dt.timezone(dt.timedelta(hours=9))).isoformat(timespec="seconds")

    # REGION_ADDR_KEYWORDS 에 있는 모든 시군구에 대해 search 인덱스 생성
    all_slugs = list({*region_slugs, *REGION_ADDR_KEYWORDS.keys()})
    for region_slug in all_slugs:
        keywords = REGION_ADDR_KEYWORDS.get(region_slug)
        if not keywords:
            continue
        # search-only 지역 (GenRank 측정 없음) 의 region_name_ko
        fallback_name = REGION_NAME_KO.get(region_slug, region_slug)

        # AI 추천 엔티티 (있으면 배지 표시)
        ai_names: set[str] = set()
        ai_count_by_name: dict[str, int] = {}
        for result in genrank["results"].get(region_slug, {}).get("results", []):
            for resp in result.get("responses", []):
                for ent in resp.get("entities", []) or []:
                    nm = ent.get("name")
                    if nm:
                        norm = normalize_name(nm)
                        ai_names.add(norm)
                        ai_count_by_name[norm] = ai_count_by_name.get(norm, 0) + 1

        # C004 위생등급 식당 중 이 지역 주소 시작하는 것만
        restaurants = []
        seen_norm: set[str] = set()
        for row in c004:
            addr = row.get("ADDR", "") or ""
            if not any(addr.startswith(k) for k in keywords):
                continue
            name = row.get("BSSH_NM", "") or ""
            norm = normalize_name(name)
            if not norm or norm in seen_norm:
                continue
            seen_norm.add(norm)

            # 처분 매칭
            sanction_hit = sanction_idx.get(norm)
            sanction_detail = None
            if sanction_hit:
                sanction_detail = {
                    "type": sanction_hit.get("DSPS_TYPECD_NM"),
                    "date": sanction_hit.get("DSPS_BGNDT"),
                    "org": sanction_hit.get("DSPS_INSTTCD_NM"),
                }

            restaurants.append({
                "name": name,
                "addr": addr,
                "hygiene_lv": row.get("HG_ASGN_LV"),
                "hygiene_from": row.get("ASGN_FROM"),
                "hygiene_to": row.get("ASGN_TO"),
                "hygiene_state": row.get("CLSBIZ_DVS_CD_NM"),
                "ai_count": ai_count_by_name.get(norm, 0),
                "has_sanction": bool(sanction_hit),
                "sanction": sanction_detail,
            })

        # AI 추천 언급 많은 순 → 이름 오름차순
        restaurants.sort(key=lambda r: (-r["ai_count"], r["name"]))

        out = {
            "region_slug": region_slug,
            "region_name_ko": genrank["regions"].get(region_slug, {}).get("name_ko") or fallback_name,
            "updated_at": now_iso,
            "count": len(restaurants),
            "source": "식약처 C004 위생등급 보유 식당 (AI 추천·행정처분 매칭 포함)",
            "restaurants": restaurants,
        }
        out_path = FRONTEND_DATA / f"search_{region_slug}.json"
        out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        ai_in_search = sum(1 for r in restaurants if r["ai_count"] > 0)
        sanction_in_search = sum(1 for r in restaurants if r["has_sanction"])
        print(
            f"  [검색 {region_slug}] {len(restaurants)}곳 | AI 추천 포함 {ai_in_search} | 처분 있음 {sanction_in_search}  →  {out_path.name}"
        )

    # 가상 '전체' 합산 검색 — 현재 비활성 (구 리스트 만으로 충분)


# ---------- 엔트리 ----------


def main() -> None:
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="숫자 세기 — CLAUDE.md 1단계")
    parser.add_argument(
        "step",
        nargs="?",
        default="all",
        choices=["all", "genrank", "mfds", "localdata", "match", "report", "search"],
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
    if args.step in ("all", "localdata"):
        fetch_localdata(args.date, args.label, region_slugs)
    if args.step in ("all", "match"):
        match_and_summarize(args.date, args.label, region_slugs)
    if args.step in ("all", "report"):
        export_reports(args.date, args.label, region_slugs)
    if args.step in ("all", "search"):
        export_search_indexes(args.date, args.label, region_slugs)


if __name__ == "__main__":
    main()
