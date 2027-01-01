"""매칭 규칙 회귀 테스트 — fuzzy 오매칭이 다시 들어오지 않도록.

실행:
  uv run --project backend python -m pytest backend/tests/ -v
  혹은 uv run --project backend python -m unittest backend.tests.test_matching
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "scripts"))

from matching import addr_key, find_exact, name_key  # noqa: E402


class NameKeyTest(unittest.TestCase):
    def test_equal_after_normalization(self):
        self.assertEqual(name_key("본가 돼지국밥"), name_key("본가돼지국밥"))
        self.assertEqual(name_key("(주)스타벅스"), name_key("스타벅스"))
        self.assertEqual(name_key("STARBUCKS"), name_key("starbucks"))

    def test_different_names_differ(self):
        # 핵심 회귀: '몽' ≠ '몽슈슈'
        self.assertNotEqual(name_key("몽"), name_key("몽슈슈"))
        # 핵심 회귀: '정희 해리단길점' ≠ '해리단길'
        self.assertNotEqual(name_key("정희 해리단길점"), name_key("해리단길"))


class AddrKeyTest(unittest.TestCase):
    def test_extract_road_plus_number(self):
        self.assertEqual(
            addr_key("서울특별시 강남구 영동대로 513, 코엑스 지하1층"),
            "영동대로 513",
        )
        self.assertEqual(
            addr_key("부산광역시 해운대구 중동1로 43-5 1층"),
            "중동1로 43-5",
        )

    def test_missing_road_returns_empty(self):
        self.assertEqual(addr_key("서울특별시 강남구"), "")
        self.assertEqual(addr_key(""), "")
        self.assertEqual(addr_key(None), "")


class FindExactTest(unittest.TestCase):
    def setUp(self):
        self.rows = [
            {"NAME": "해리단길", "ADDR": "부산광역시 해운대구 좌동로 12"},
            {"NAME": "정희 해리단길점", "ADDR": "부산광역시 해운대구 중동1로 43-5"},
            {"NAME": "몽", "ADDR": "서울특별시 강남구 테헤란로 427"},
            {"NAME": "몽슈슈", "ADDR": "서울특별시 강남구 강남대로 328"},
            {"NAME": "강남교자", "ADDR": "서울특별시 강남구 강남대로 396"},
            {"NAME": "강남교자", "ADDR": "서울특별시 강남구 영동대로 513"},
        ]

    def test_jeonghee_not_linked_to_haridan(self):
        # "정희 해리단길점"은 "해리단길" 기록과 연결되지 않는다.
        hits = find_exact("해리단길", self.rows, "NAME", "ADDR", ["부산광역시 해운대구"])
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["NAME"], "해리단길")
        # 반대 방향도 동일
        hits2 = find_exact("정희 해리단길점", self.rows, "NAME", "ADDR", ["부산광역시 해운대구"])
        self.assertEqual(len(hits2), 1)
        self.assertEqual(hits2[0]["NAME"], "정희 해리단길점")

    def test_mong_not_linked_to_mongshushu(self):
        # "몽"(1자)은 규칙상 후보 반환 없음 → "몽슈슈"에 오매칭될 수 없다.
        hits = find_exact("몽", self.rows, "NAME", "ADDR", ["서울특별시 강남구"])
        self.assertEqual(hits, [], "1자 이름은 후보 반환 금지 (몽슈슈 오매칭 방지)")
        # 반대로 "몽슈슈" 검색 시 "몽" 쪽에 잘못 붙지 않아야 한다.
        hits2 = find_exact("몽슈슈", self.rows, "NAME", "ADDR", ["서울특별시 강남구"])
        self.assertEqual(len(hits2), 1)
        self.assertEqual(hits2[0]["NAME"], "몽슈슈")

    def test_gangnam_gyoja_multiple_branches_not_flagged_closed(self):
        # 강남교자는 강남구에 여러 지점이 있다 → find_exact 2건+ 반환 → '확인 불가'가 되어 폐업 표시 안 됨.
        hits = find_exact("강남교자", self.rows, "NAME", "ADDR", ["서울특별시 강남구"])
        self.assertEqual(len(hits), 2, "강남교자 여러 지점은 단정 금지")

    def test_seoul_address_not_attached_to_songdo(self):
        # 송도 식당(인천)에 서울 주소 후보가 붙지 않는다.
        hits = find_exact("강남교자", self.rows, "NAME", "ADDR", ["인천광역시 연수구"])
        self.assertEqual(hits, [])

    def test_short_name_returns_nothing(self):
        # 1자 이름은 후보 반환 안 함
        self.assertEqual(find_exact("ㅇ", self.rows, "NAME", "ADDR", ["서울"]), [])

    def test_empty_prefixes_returns_nothing(self):
        self.assertEqual(find_exact("강남교자", self.rows, "NAME", "ADDR", []), [])


if __name__ == "__main__":
    unittest.main()
