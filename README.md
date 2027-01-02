<div align="center">

# 🚪 주방문 (kitchen-door)

### **AI가 추천한 맛집, 공공데이터로 X-레이 찍어 드려요.**

ChatGPT·Claude·Gemini 가 추천한 식당이 진짜 믿을만한지 —
식약처 위생등급, 행정처분, 영업 신고 공공기록을 한 화면에 대조해 보여주는 웹앱.

[![Live Demo](https://img.shields.io/badge/🌐_Live_Demo-kitchen--door.vercel.app-E85A4F?style=for-the-badge)](https://kitchen-door.vercel.app)
[![Video](https://img.shields.io/badge/📹_시연_영상-YouTube-FF0000?style=for-the-badge&logo=youtube&logoColor=white)](https://youtu.be/oDnwfs5zfIw)
[![GenRank Contest](https://img.shields.io/badge/GenRank_2027-개발_트랙_출품작-FFC266?style=for-the-badge)](https://www.genrank.com)

![홈 화면](docs/images/home.png)

</div>

---

## 💡 풀려는 문제

AI 에게 맛집을 물어보면 화려한 추천을 받죠. **하지만 AI 는 그 식당의 위생이나 처분 기록은 말해주지 않습니다.**

> 실측: GenRank 2026-12-26 측정 기준, AI 답 **1,644편 중 위생을 언급한 건 단 12편 (0.7%)**.  
> 그나마도 대부분 '위생적'·'위생등급 우수' 같은 **긍정 문맥**. 실제 행정처분·폐업 같은 부정 신호는 거의 없음.

AI 는 "추천"은 해도 **"검증"은 하지 않습니다**. 주방문은 그 빈자리를 공공데이터로 채웁니다.

---

## ✨ 주요 기능

### 🎯 3단계로 끝

1. 내 동네를 고르고
2. **"AI 추천 맛집 검색"** 누르고
3. 궁금한 식당에서 **"문 열어 봐"** 누르면 끝

똑, 똑, 똑 노크 후 문이 열리면 공공기록 네 가지가 나옵니다.

| ![AI 추천 리스트](docs/images/ai-list.png) | ![식당 리포트](docs/images/report.png) |
|:---:|:---:|
| AI 추천 맛집 리스트 — GenRank 링크 포함 | 식당 리포트 (해목 논현점 · 위생등급 '적합') |

### 🤖 AI 별 언급 비교 차트

리포트의 AI 섹션을 펼치면 **각 AI (Claude·GPT·Gemini·네이버·Google·Perplexity) 가 이 식당을 몇 번 추천했는지** 수평 바 차트로 한눈에 비교. GenRank 측정 결과를 그대로 그래프화.

### 💬 AI 답 원문 스니펫

차트 바로 아래 **ChatGPT·Claude·Gemini 가 이 식당을 실제로 어떻게 말했는지** 200자 인용문 최대 3개. "AI 는 이렇게 칭찬했는데 공공기록은?" 맥락을 유저가 직접 대조 가능.

### 📌 최근 본 식당

리포트 열면 **로컬 브라우저에 자동 저장** (최대 5곳). 홈 상단에 카드 형태로 노출돼 재방문 시 바로 접근. 서버 없이 `localStorage` 만 사용.

### 🔄 반대 방향도 돼요

AI 는 모르지만 위생등급은 인증받은 식당부터 시작할 수도 있어요.  
그 중 **AI 도 추천한 곳만** 골라보면 두 신뢰 지표가 겹친 식당이 남습니다.

![위생등급 식당 검색 + AI 도 추천 필터](docs/images/hygiene-search.png)

### 📤 공유 카드 — 식당별 고유 컬러

카톡·인스타로 보낼 수 있는 PNG 카드. 식당명, 공공기록 확인 건수, 주소, AI 통계, 측정일 포함.  
**같은 공공기록 상태라도 식당 이름 해시로 배경 그라데이션이 달라집니다** (8개 팔레트 × 미세 회전).

<div align="center">
  <img src="docs/images/share-card.png" width="600"/>
</div>

### 🔗 딥링크 공유

`/r/seoul-gangnam/s/해목-논현점` 같은 **실제 경로 URL** — 식당마다 따로 열리는 주소.  
Vercel rewrites + history API 로 진짜 URL, 딥링크 공유 자연스러움.  
모바일 Web Share API · 클립보드 · prompt 3단 fallback.

---

## 📊 쓰는 공공데이터

| 데이터 | 출처 | 뭘 보나 |
|---|---|---|
| **AI 추천** | [GenRank.com API v2](https://www.genrank.com/data/api) | 어느 AI 가 몇 번·어느 질문에서 이 집을 추천했나 |
| **위생등급** | [식약처 공공 API `C004`](https://www.foodsafetykorea.go.kr/api/openApiInfo.do?svc_no=C004) | '매우우수·우수·좋음' 등급 + 유효기간 |
| **행정처분** | [식약처 공공 API `I2630`](https://www.foodsafetykorea.go.kr/api/openApiInfo.do?svc_no=I2630) | 영업정지·과태료·시정명령 이력 (공개 기한 내만) |
| **영업 신고** | [행정안전부 LOCALDATA](https://www.data.go.kr/data/15154916/openapi.do) | 현재 영업상태·폐업일·도로명 주소 |

---

## 🏗 어떻게 만들었나

### 아키텍처 — 정적 JSON + 자동 파이프라인

```
GenRank API   ┐
식약처 C004   ├─► Python 수집 파이프라인 ──► frontend/data/*.json ──► Vercel 정적 배포
식약처 I2630   │        (매칭·집계·요약)              (리포트·검색 인덱스)
행안부 LOCAL  ┘
                                                              ▼
                                                    사용자 브라우저에서 fetch()
                                                    → 인터랙티브 SPA
```

**왜 정적 JSON?** 서버 없이 Vercel 무료 플랜으로 배포. 데이터는 파이프라인이 주기적으로 갱신해 올려놓으면 프론트가 그대로 읽음. 공모전 기간엔 수동 실행, 이후엔 cron 자동화.

### 매칭 규칙 — 오매칭을 조심하게

공공데이터와 AI 추천을 **이름 기준** 매칭. 단 **같은 지역 주소 범위 내**로 좁힌 후 fuzzy (WRatio + token_set_ratio 결합, 임계값 82+).

- **유령 식당(폐업) 낙인은 엄격** — 매칭 점수 95+ AND 정규화 이름 4자↑ 만 인정. 짧은 AI 이름이 빌딩 내 여러 폐업 가게에 오매칭되는 것 방지
- **위생등급은 중간** — 매칭되면 표시, 동명 여러 곳이면 '확인 불가'
- **매칭 실패** — "공개 중 처분 기록 없음" 같은 단정은 하지 않음. "대조 전" 또는 "확인 불가"로 남김

### 데이터 파이프라인 단계

```bash
backend/scripts/count.py genrank   # GenRank API 로 지역별 AI 추천 식당 수집
backend/scripts/count.py mfds      # 식약처 위생등급·행정처분 전국 수집
backend/scripts/count.py localdata # 행안부 영업 신고 정보 수집 (식당 이름별)
backend/scripts/count.py match     # 수집 결과 매칭 리포트 CSV
backend/scripts/count.py report    # frontend/data/report_*.json 생성
backend/scripts/count.py search    # 위생등급 식당 검색 인덱스 생성
```

### 호출한 GenRank.com API 경로 (인증 헤더: `Authorization: Bearer $GENRANK_API_KEY`)

| Endpoint | 어디에 쓰나 | 호출 시점 |
|---|---|---|
| `GET /api/v2/regions?language=ko` | 지역 메타데이터 (name_ko, flag) | `genrank` 스텝 초기 |
| `GET /api/v2/categories/places-dining/questions?language=ko&region_id={id}` | 지역별 "맛집" 질문 목록 (slug, text) | `genrank` 스텝, 지역마다 1회 |
| `GET /api/v2/questions/results?slugs={q1,q2,...}&region_id={id}` | 질문별 AI 답·언급 엔티티·측정일 | `genrank` 스텝, 질문 묶음마다 1회 |

**응답을 어디서 어떻게 쓰나:**
- `responses[].measured_at` → 식당별 `measured_week` (YYYY-MM-DD) 로 저장, 리스트·리포트에 "측정 주" 태그로 노출
- `responses[].entities[]` → 엔티티 단위로 집계. 식당 이름·slug·모델별 언급 횟수·평균 순위를 `report_*.json` 에 저장
- `responses[].response_text` → 위생·처분 키워드 포함 여부 검사해 `ai_answers_mentioning_hygiene` 수치 산출
- 엔티티 `slug` → `https://www.genrank.com/ko-kr/e/{slug}` 링크로 모든 식당 카드·리포트 AI 섹션에 노출

**한도 관리:**
- 공모전 개발 트랙 키: 분당 30, 하루 1,000, 월 10,000회 (일요일엔 일반 키 수준으로 자동 감쇠 — `_gen_limits()` 로 요일 확인 후 대기)
- `questions/results` 는 반환된 질문 수만큼 크레딧 차감 — 호출 전에 `len(slugs)` 로 남은 쿼터 검증

### 🧪 시연 영상 자동화 파이프라인 (추가 크레딧)

수동 촬영 없이 **코드로 시연 영상 생성** — `demo/` 폴더:

```
demo/script.py            # 씬별 나레이션 + 브라우저 액션
demo/make_narration.py    # Edge TTS (ko-KR) 로 씬별 mp3 생성
demo/record_demo.py       # Playwright 로 브라우저 자동 조작 + 화면 녹화
demo/assemble.py          # FFmpeg 로 인트로 + 본 + 아웃트로 합성
demo/capture_screenshots.py  # 블로그·README 용 스크린샷 자동 캡쳐
```

한 번에 실행: `python demo/record_demo.py && python demo/assemble.py`

---

## 🛠 기술 스택

- **Frontend**: Vanilla HTML/CSS/JS (Pretendard web font, html2canvas)
  - Path 기반 라우팅 · 동적 og 메타 · JSON-LD 구조화 데이터
  - 반응형 (모바일·PC) · 토스트 알림 · 노크 애니메이션
  - `localStorage` 최근 본 식당 · `requestIdleCallback` 인기 지역 prefetch
- **Backend (수집)**: Python 3.12, uv, httpx, rapidfuzz (fuzzy 매칭), Pillow
- **Demo 파이프라인**: Playwright, edge-tts, imageio-ffmpeg, mutagen
- **Deploy**: Vercel (정적 호스팅, 무료 플랜)
- **APIs**: GenRank API v2, 식약처 openapi, 행정안전부 data.go.kr
- **CI/CD**: GitHub Actions (cron 수집 workflow — 공모전 기간 수동)

---

## 🚀 로컬 실행

### 프론트만 돌려보기

```powershell
cd frontend
python -m http.server 8000
# 브라우저: http://localhost:8000
```

`frontend/data/*.json` 이 이미 저장소에 포함돼 있어 API 키 없이도 바로 탐색 가능.

### 데이터 수집까지 돌려보기

[uv](https://docs.astral.sh/uv/) + Python 3.12. `.env`:

```env
GENRANK_API_KEY=grk_...
FOODSAFETY_API_KEY=...
DATA_GO_KR_API_KEY=%2B...
```

```powershell
uv sync --project backend

# 단계별 실행
uv run --project backend backend/scripts/count.py genrank --label live `
  --regions seoul-gangnam,seoul-mapo,busan-seomyeon
uv run --project backend backend/scripts/count.py mfds     --label live --mfds-filter "서울|부산"
uv run --project backend backend/scripts/count.py localdata --label live --regions seoul-gangnam,seoul-mapo,busan-seomyeon
uv run --project backend backend/scripts/count.py report   --label live --regions seoul-gangnam,seoul-mapo,busan-seomyeon
uv run --project backend backend/scripts/count.py search   --label live --regions seoul-gangnam,seoul-mapo,busan-seomyeon
```

---

## 📁 폴더 구조

```
kitchen-door/
├── README.md                      # (이 파일)
├── vercel.json                    # Vercel 정적 배포 설정
├── .github/workflows/
│   └── daily-update.yml           # 데이터 갱신 workflow (수동 실행)
├── backend/
│   ├── pyproject.toml, uv.lock
│   └── scripts/
│       ├── count.py               # 데이터 수집·매칭·리포트 생성 파이프라인
│       ├── calc_hero_numbers.py   # 히어로 수치 계산
│       └── build_sitemap.py       # SEO sitemap 생성
├── frontend/                      # Vercel Root Directory
│   ├── index.html                 # 주방문 SPA (HTML + CSS + JS 한 파일)
│   ├── sitemap.xml, robots.txt    # SEO
│   ├── og-image.png               # Open Graph 공유 이미지
│   └── data/
│       ├── index.json             # 전체 지역 인덱스 + totals
│       ├── report_<region>.json   # 지역별 AI 추천 X-레이 리포트
│       └── search_<region>.json   # 지역별 위생등급 검색 인덱스
├── demo/                          # 시연 영상 자동화 파이프라인 (gitignored)
│   ├── script.py, make_narration.py, record_demo.py, assemble.py
│   └── output/demo.mp4
└── docs/images/                   # README 스크린샷
```

---

## ⚠ 한계와 원칙 (정직하게)

AI 서비스들은 자신 있게 말하지만 공공데이터는 정직해야 합니다. 그래서:

1. **이름으로 매칭** — 같은 이름 다른 가게일 수 있음. 반드시 주소도 같이 확인하세요
2. **매칭 실패 ≠ "깨끗하다"** — 공개된 처분 기록이 없을 뿐 실제로 없다는 뜻 아님
3. **공개 기한 지난 처분은 자동 제외** — 식약처 제공 공개 기한 내 기록만 표시
4. **식당 순위를 매기지 않음** — 고른 식당의 공공기록만 보여줌. '나쁜 가게 랭킹' 만들지 않음
5. **GenRank 원문 그대로** — AI 추천 수·순위를 가중치 바꾸지 않고 그대로 표시 (GenRank 약관 제3조)

---

## 🏆 공모전

- **주관**: [GenRank.com](https://www.genrank.com) 개발·영상 공모전 2027
- **트랙**: 개발 트랙
- **마감**: 2027-01-11 23:59 (KST)
- **결과 발표**: 2027-01-19

### 심사 항목 × 주방문이 어떻게 충족하는가 (8개 × 10점)

| 항목 | 주방문이 어떻게 |
|---|---|
| **독창성** | 앱 이름 → 노크 인터랙션 서사. AI 추천 × 공공기록 교차 검증 컨셉 독자 · 유령 식당 탐지 |
| **데이터의 새 쓰임** | GenRank AI 언급 데이터 × 공공데이터 3종(식약처 2종 + 행안부) 매칭. AI 별 언급 비교 바 차트로 시각화 |
| **사용자와 문제** | 홈 히어로 아래 '왜 주방문?' 3카드로 문제·솔루션·신뢰 한번에. 실측 수치 노출 |
| **핵심 기능** | 홈에 '3단계 작동 원리' 카드. 양방향(AI→공공, 공공→AI) 탐색. 딥링크·공유 카드 |
| **디자인과 만듦새** | 반응형 · 노크 애니메이션 · sticky 공유 카드 · 식당별 고유 그라데이션 팔레트 |
| **검색 노출** | JSON-LD (WebApplication + BreadcrumbList) · 동적 og 메타 · sitemap.xml · robots.txt |
| **GenRank 연결** | 홈 'Powered by GenRank' 배지 · 식당 카드·리포트·공유 링크 3군데 GenRank 엔티티 링크 · 측정 주차 표시 |
| **안정성** | 로딩 스피너 · 에러 토스트 · 매칭 실패 시 '확인 불가' 명시 · 딥링크 fallback 3단 |

---

## 📹 영상·블로그

- **시연 영상**: https://youtu.be/oDnwfs5zfIw
- **소개 블로그**: (준비 중)

---

<div align="center">

**예약 전에, 주방 문부터 두드려 보세요.**

🌐 https://kitchen-door.vercel.app

⭐ 유용하셨다면 Star 부탁드려요!

데이터 출처: GenRank.com · 식품안전나라 · 행정안전부 공공데이터

</div>
