"""공공데이터 ↔ AI 추천 식당 매칭 규칙 (엄격).

fuzzy 매칭 금지. 정규화한 이름이 정확히 일치하고 같은 지역 주소일 때만 후보로 본다.
"""
from __future__ import annotations

import re
import unicodedata

_NAME_STRIP_ORG = re.compile(r"\(주\)|주식회사|\(유\)|유한회사")
_NAME_KEEP = re.compile(r"[^0-9a-z가-힣]")
_ADDR_ROAD = re.compile(r"([가-힣0-9]+(?:로|길))\s*(\d+(?:-\d+)?)")


def name_key(s: str | None) -> str:
    """상호명 정규화 — NFKC + 소문자 + 법인 표기 제거 + 한글/영숫자 외 제거."""
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = _NAME_STRIP_ORG.sub("", s)
    return _NAME_KEEP.sub("", s)


def addr_key(s: str | None) -> str:
    """주소에서 '도로명 + 번지' 핵심 토큰만 추출. 예: '서울특별시 강남구 영동대로 513, 1층' → '영동대로 513'."""
    m = _ADDR_ROAD.search(s or "")
    return f"{m[1]} {m[2]}" if m else ""


def find_exact(
    name: str,
    rows: list[dict],
    name_field: str,
    addr_field: str,
    prefixes: list[str],
) -> list[dict]:
    """rows 중 name 정규화 완전 일치 + 주소 prefix 매칭 후보만 반환.

    name 정규화가 1자 이하이거나 prefixes 가 비어 있으면 후보 없음.
    """
    k = name_key(name)
    if len(k) < 2 or not prefixes:
        return []
    return [
        r for r in rows
        if name_key(r.get(name_field)) == k
        and any((r.get(addr_field) or "").startswith(p) for p in prefixes)
    ]
