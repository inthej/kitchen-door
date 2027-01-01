# 주방문 (jubangmoon)

> **AI가 추천한 식당, 공공데이터로 X-레이 찍어 드려요.**

🌐 **데모**: https://kitchen-door.vercel.app

ChatGPT·Claude·Gemini가 추천한 식당 한 곳을 고르면,
**위생등급·행정처분·영업상태** 등 공공데이터로 **투명 리포트**를 생성합니다.
AI가 모르는 **이미 폐업한 유령 식당**도 탐지합니다.

GenRank.com 개발·영상 공모전 2027 개발 트랙 출품용.
자세한 배경·규칙은 [CLAUDE.md](CLAUDE.md) (로컬 전용).

## 왜 이 앱이 필요한가

- ChatGPT가 추천한 맛집, 알고 보니 **이미 폐업**했던 경험?
- "AI가 추천한 리스트"를 그대로 믿기엔 **검증 레이어**가 부족.
- 주방문은 공공데이터(위생등급·행정처분·영업 신고)와 **이름을 대조**해서
  무엇이 확인됐고 무엇은 아직 대조 전인지 **투명하게** 보여줍니다.

_확인하지 못하는 것_: AI가 쓰는 식당 이름과 공공기록의 공식 상호가 다르면
매칭이 어렵습니다. 매칭이 불확실한 건은 '확인 불가'로 표시하고,
'깨끗하다/유령이다' 같은 단정을 임의로 붙이지 않습니다.

## 쓰는 공공데이터

| 소스 | 뭘 체크하나 |
|---|---|
| **GenRank.com API** | 어느 AI가 몇 번·어느 질문에서 이 집을 추천했나 |
| **식약처 C004** 위생등급 | "매우우수/우수/좋음" 등급 보유 + 유효기간 |
| **식약처 I2630** 행정처분 | 영업정지·과태료·시정명령 이력 (공개 기한 내만) |
| **행안부 LOCALDATA** 일반음식점 | 현재 영업상태 · 폐업일 · 인허가 정보 |

## 핵심 UX

1. 지역 선택 (전국 229+ 시군구)
2. GenRank에서 AI 추천 식당 목록 자동 노출
3. 각 가게에 **"주방 문 열어 봐"** 버튼
4. 문 열림 애니메이션 → **X-레이 리포트**: 공공기록 확인 건수 + 4섹션 상태
5. 공유 카드 자동 생성 → PNG 저장 / 공유 시트

## 폴더 구조

```
kitchen-door/
├── CLAUDE.md                       # 프로젝트 배경·규칙 (로컬)
├── README.md
├── vercel.json                     # Vercel 정적 배포 설정
├── .github/workflows/
│   └── daily-update.yml            # 매일 KST 자정 자동 갱신 (cron)
├── backend/
│   ├── pyproject.toml, uv.lock, .python-version
│   └── scripts/count.py            # GenRank + 식약처 + LOCALDATA 수집·점수 계산
├── frontend/                       # 배포 대상 (Vercel Root Directory)
│   ├── index.html                  # 주방문 X-레이 앱
│   ├── legacy-v1.html              # (구) kitchen-door v1 데모
│   └── data/
│       ├── index.json
│       └── report_<region>.json    # 지역별 리포트 (workflow 가 매일 갱신)
└── data/                           # 로컬 수집 원본 (gitignored)
```

## 🎮 지금 바로 플레이 (로컬)

```powershell
cd D:\git\kitchen-door\frontend
python -m http.server 8000
# 브라우저: http://localhost:8000
```

## 🚀 배포 (Vercel, 무료)

1. https://vercel.com/new
2. GitHub 저장소 `inthej/kitchen-door` 선택
3. **Framework Preset**: `Other`
4. **Root Directory**: `frontend`
5. **Build Command / Output Directory**: 비움 (정적 호스팅)
6. Deploy 클릭 → 30초 내 URL 받음

GitHub main 브랜치에 푸시되면 자동 재배포.
`.github/workflows/daily-update.yml` 이 매일 KST 자정에 `frontend/data/*.json` 갱신 → Vercel 자동 배포.

## 🔄 수집 스크립트 (수동 실행)

필요: [uv](https://docs.astral.sh/uv/), Python 3.12.
`.env`:
```
GENRANK_API_KEY=grk_...
FOODSAFETY_API_KEY=...
DATA_GO_KR_API_KEY=%2B...
```

```powershell
uv sync --project backend
# 전체 파이프라인 (수집 + 매칭 + 점수 계산 + frontend/data export)
uv run --project backend backend/scripts/count.py all `
  --label wider `
  --regions seoul-gangnam,seoul-mapo,busan-seomyeon,incheon-songdo `
  --mfds-filter "서울|부산|인천"
```

## 공모전

- 주관: [GenRank.com](https://www.genrank.com)
- 트랙: 개발
- 마감: 2027-01-11 23:59 (KST)
- 결과 발표: 2027-01-19
