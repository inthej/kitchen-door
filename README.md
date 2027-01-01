# 주방문 (jubangmoon)

> **AI가 추천한 식당, 공공데이터 7종으로 X-레이 찍어 드려요.**
>
> AI(ChatGPT·Claude·Gemini·Perplexity)가 추천한 식당 한 곳을 고르면,
> 위생등급·행정처분·HACCP·폐업·영업상태·식중독 통계·상권 등
> **공공데이터 8개 소스**를 동시에 조회해 **투명 리포트**를 생성합니다.

GenRank.com 개발·영상 공모전 2027 개발 트랙 출품용.
자세한 배경·규칙은 [CLAUDE.md](CLAUDE.md) (로컬 전용).

## 왜 이 앱이 필요한가

- ChatGPT가 추천한 맛집, 알고 보니 **이미 폐업**한 적 있죠?
- 리뷰·블로그만 믿고 갔다가 **위생 문제**로 실망한 적은?
- 사람들이 "AI 추천"을 그대로 믿기엔 **검증 레이어**가 부족합니다.
- 주방문은 공공데이터로 그 검증을 자동으로 해드립니다.

## 쓰는 공공데이터 8개 소스

| 소스 | 뭘 체크하나 |
|---|---|
| **GenRank.com** | 어느 AI가 몇 번·어느 질문에서 이 집을 추천했나 |
| **식약처 C004** | 위생등급 (매우우수/우수/좋음) 보유 여부 + 유효기간 |
| **식약처 I2630** | 과거 행정처분 이력 (공개 기한 내만) |
| **식약처 I0580** | HACCP 인증 보유 여부 |
| **식약처 I2820** | 폐업 기록 — AI 추천인데 이미 폐업? |
| **행안부 LOCALDATA** | 현재 영업상태 (정상/휴업/폐업/영업정지) |
| **서울시·인천시·부산시** | 지역·업종별 식중독 발생 통계 |
| **소상공인진흥공단** | 상권등급·개업 기간 |

## 핵심 UX

1. 지역 선택 (강남·마포·송도·서면)
2. GenRank에서 AI 추천 Top 6 자동 노출
3. 각 가게에 **"주방 문 열어 봐"** 버튼
4. 문 열림 애니메이션 → **X-레이 리포트** 공개
   - 종합 점수 (0~100)
   - 7개 섹션: 위생·처분·HACCP·폐업·영업·식중독·상권
   - 각 섹션 상태 (✅ 통과 · ⚠️ 주의 · ❌ 위험 · ❓ 확인불가) + 출처
5. 공유 카드: "임파스토 X-레이 봤어? 82점" 캡처 공유
6. 다른 집 바로 열어보기 (지역 1판 = 가게 6-10개 반복 플레이)

## 폴더 구조

```
kitchen-door/   (추후 repo rename)
├── CLAUDE.md          # 프로젝트 배경·API·규칙·할 일 (로컬)
├── backend/           # FastAPI 서버 (예정) + 데이터 수집 스크립트
│   ├── pyproject.toml, uv.lock, .python-version
│   └── scripts/count.py   # GenRank + 식약처 수집
├── frontend/          # 화면
│   ├── index.html         # (구) kitchen-door v1 데모 — 참조용
│   └── preview.html       # 🎯 주방문 X-레이 프리뷰 (바로 플레이 가능)
├── data/              # 수집 자료 (gitignored)
└── README.md
```

## 🎮 지금 바로 플레이

```powershell
start D:\git\kitchen-door\frontend\preview.html
```

> 샘플 데이터로 동작. 지역 → AI 추천 리스트 → 가게 "문 열어봐" → X-레이 리포트 → 공유 카드까지 전체 흐름 체험 가능.

## 수집 스크립트

필요: [uv](https://docs.astral.sh/uv/), Python 3.12.

```powershell
# backend/ 의존성 설치 (최초 1회)
uv sync --project backend

# 지역별 AI 추천 + 식약처 매칭
uv run --project backend backend/scripts/count.py
```

키는 `.env` 에만:
```
GENRANK_API_KEY=grk_...
FOODSAFETY_API_KEY=...
```

## 공모전

- 주관: [GenRank.com](https://www.genrank.com)
- 트랙: 개발
- 마감: 2027-01-11 23:59 (KST)
- 결과 발표: 2027-01-19
