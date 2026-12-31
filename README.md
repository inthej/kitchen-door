# kitchen-door

주방 문 열어 봐 — AI가 추천한 맛집의 위생 기록을 예약 전에 확인하는 웹앱.
GenRank.com 개발·영상 공모전 2027 개발 트랙 출품용. 자세한 배경·규칙은 [CLAUDE.md](CLAUDE.md).

## 폴더 구조

```
kitchen-door/
├── CLAUDE.md          # 프로젝트 배경·API·규칙·할 일
├── backend/           # 수집 스크립트와 (예정) FastAPI 서버
│   ├── pyproject.toml, uv.lock, .python-version
│   └── scripts/count.py   # 1단계 숫자 세기 스크립트
├── frontend/          # 화면 (HTML/JS)
│   └── index.html
├── data/              # 수집된 로컬 캐시 (.gitignored)
└── demo/              # 참조 캡처·PDF
```

## 돌리는 법

필요: [uv](https://docs.astral.sh/uv/), Python 3.12.

```powershell
# backend/ 에서 의존성 설치 (최초 1회)
uv sync --project backend

# 1단계 숫자 세기 — 기본 (인천 trio)
uv run --project backend backend/scripts/count.py

# 지역 넓혀 재조사
uv run --project backend backend/scripts/count.py genrank `
  --label wider --regions seoul-gangnam,seoul-mapo,busan-seomyeon
uv run --project backend backend/scripts/count.py mfds `
  --label wider --mfds-filter "서울|부산"
uv run --project backend backend/scripts/count.py match `
  --label wider --regions seoul-gangnam,seoul-mapo,busan-seomyeon
```

키는 `.env` 에만:
```
GENRANK_API_KEY=grk_...
FOODSAFETY_API_KEY=...
```
