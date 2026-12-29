# 🗺️ 조희대 대법원장 탄핵소추 관련 대학별 현황판 v1

2026년 12월 국회의 조희대 대법원장 탄핵소추안 가결 이후 전국 대학가에서 진행된
**학생총회 표결 · 의견취합(설문) · 시국선언 · 연서명**을 학교·지역·날짜별로 정리한
**중립·출처 표기형 정적 대시보드**입니다.

- 외부 CDN·외부 스크립트 없이 **단일 HTML**(`dist/index.html`)로 동작하며, GitHub Pages / Cloudflare Pages / 티스토리 iframe 어디에나 그대로 올릴 수 있습니다.
- 기준일: **2026-12-28** (R.I.P Korea 학생총회 표결 집계 08:44 KST · 대학시국선언지도 08:25 KST · 시국선언문 아카이브 09:56 KST 확인)
- 확인하지 못한 값은 지어내지 않고 `null` → 화면에 **—(미확인)** 으로 표시합니다.
- **특정 입장을 지지하지 않습니다.** 모든 표결 수치는 어느 안건에 대한 찬성인지(`stance_label`, `votes.agenda`)를 함께 표기합니다.

---

## 1. 빠르게 보기

```bash
cd impeachment-dashboard

python3 scripts/validate_data.py     # 데이터 검증 (표준 라이브러리만, exit 0 = 통과)
python3 scripts/build_site.py        # → dist/index.html · dist/tistory_embed.html · dist/tistory_post.md
python3 scripts/fetch_updates.py     # 공개 집계 페이지 확인 → data/latest_diff.json → 재빌드
python3 scripts/fetch_updates.py --dry-run   # 네트워크 없이 상태만 확인
python3 scripts/fetch_updates.py --self-test # 저장된 HTML 픽스처로 파서 점검

python3 -m http.server 8000 --directory dist  # 로컬 미리보기 → http://localhost:8000/
```

> 배포 주소를 바꾸려면 빌드할 때 넘깁니다:
> `python3 scripts/build_site.py --dashboard-url https://내아이디.github.io/impeachment-dashboard/`
> (이 주소는 `dist/tistory_post.md` 와 `dist/tistory_embed.html` 의 링크·iframe 에 들어갑니다.)

### 현재 검증 결과 (2026-12-28)

```
검사 파일: data/universities.json, data/external_muse.json
레코드 수: universities.json=71, external_muse.json=28 / 합계=99
고유 id 수: 99
단계별: 의견취합=31, 총회의결=29, 연서명=25, 미진행=7, 시국선언=7
지역별: 서울=34, 부산=11, 대구=5, 인천=6, 광주=4, 대전=4, 울산=0, 세종=1, 경기=13, 강원=0, 충북=4, 충남=5, 전북=4, 전남=3, 경북=4, 경남=0, 제주=1
경고(WARNING) 0건
오류(ERROR) 0건
검증 통과: 치명적 오류 없음 (exit 0)
```

- 병합 후 레코드 **99건**(고유 id 99개) · 총회의결 **29개 대학** · 예정 총회 **86곳** · 기준일 범위 **2026-12-14 ~ 2027-01-04**
- 찬성·촉구 기록 **12건** · 총회의결과 병존하는 대학 **8곳**(건국대·동아대·부산대·서울대·연세대·이화여대·전남대·한국외국어대)

---

## 2. 폴더 구조

```
impeachment-dashboard/
├── data/
│   ├── universities.json        # 기본 데이터: 기록 71건 + 예정 일정 86곳 + 설문 + 외부 집계 + 17개 시도 좌표
│   ├── external_muse.json       # 외부(Muse) 보강 기록 28건 — 빌드가 자동 병합
│   ├── external_muse_schema.json# 외부 JSON 작성용 빈 템플릿/스키마
│   ├── latest_diff.json         # fetch_updates.py 가 남기는 '바뀐 행만' 검토 목록
│   └── .fetch_state.json        # fetch_updates.py 상태(해시·스냅샷)
├── scripts/
│   ├── build_site.py            # 정적 사이트 빌더 (index.html · tistory_embed.html · tistory_post.md)
│   ├── validate_data.py         # 표준 라이브러리 전용 데이터 검증기
│   └── fetch_updates.py         # 공개 페이지 자동 수집·해시 비교·구조화 diff → 재빌드
├── tistory/
│   └── post_template.md         # 티스토리 게시글 템플릿 (토큰 + 대학별 행 반복)
├── dist/
│   ├── index.html               # 인터랙티브 대시보드 (단일 파일)
│   ├── tistory_embed.html       # 티스토리 HTML 모드 붙여넣기용 경량 스니펫
│   └── tistory_post.md          # 템플릿을 채운 게시글 초안 (99개 기록 표 + 요약 + SEO)
├── .github/workflows/update.yml # 6시간마다 확인 → 검증 → 빌드 → GitHub Pages 배포 템플릿
├── .gitignore
└── README.md
```

---

## 3. 대시보드 기능

- **핵심 지표 6종**: 총회의결 대학 29 · 의견취합·설문 31 · 시국선언 확인 대학(외부 집계) 179 · 찬성·별도 연서명 12 · 예정 총회 86 · 마지막 확인 시각.
- **대한민국 17개 시도 육각형 카토그램**(인라인 SVG, 외부 라이브러리 없음)
  - 지역 육각형 색 농도 = 선택한 조건에 해당하는 대학 수(0이면 빈 회색).
  - 육각형을 **누르면** 아래 대학 목록이 그 지역으로 필터되고, 같은 육각형을 다시 누르면 해제. 키보드(Enter/Space)로도 동작.
  - 호버·포커스 시 툴팁에 지역별 단계 분포(총회의결·의견취합·시국선언·연서명·미진행·찬성·병존) 표시.
  - 오른쪽에 선택 지역 미니 목록(또는 전국 지역 순위), 접근성용 지역별 집계 표(`<details>`).
- **필터**: `전체` / `총회의결` / `의견취합` / `시국선언` / `연서명` / `찬성·별도 연서명 병존` (각 버튼에 현재 기준 건수 표시)
- **추가 필터**: 지역 드롭다운 · 검색(대학·안건·출처) · **기준일 슬라이더**(그 날짜까지 확인된 기록만 표시) · 초기화
- **정렬**: 최신순 / 오래된순(먼저 된 순) / 투표수순 / 가나다순
- **날짜순 보기(타임라인)**: 기록 날짜 오름차순으로 날짜별 칩 묶음. 총회의결은 `#순서` 배지(12/18 고려대 #1 → 12/28 국립한국교통대 #29). 분홍 칩 = 탄핵 찬성·파면 촉구 등 반대 방향 기록. 칩을 누르면 해당 카드로 이동·강조.
- **대학별 상세 카드**
  - 단계·입장 배지, 날짜, 지역, 정확한 **안건명**(`stance_label`)
  - **표결 누적 막대**(찬성/반대/기권/무효 + 미확인 잔여), 정족수·재석 인원, 별도 안건(`sub_motions`: 위임안·2호 안건 등 안건별 가결/부결)
  - 설문·의견수렴 요약, **병존 움직임** 메모(같은 대학의 반대 방향 연서명·시국선언), 원문 메모, 출처 목록(공식 인스타그램 / 언론·방송 / 설문 / 집계·현황 4종 태그)
- **예정 총회 일정 86곳**(12/28 40곳 ~ 2027-01-04 경남대): 날짜별 목록, 지역·검색·기준일 필터 연동.
- **의견조사·설문**: 전국 대학생 총의조사(응답 13,803 · 94.78% 반대 · 84.6% 입장 표명 필요 · 24개교), 가천대 글로벌 자체 설문(891명 · 89.7% 반대 · 79.5% 총회 필요), 대학별 24개교 설문 표.
- **시국선언 집계·공개 자료**: 대학시국선언지도(2026-12-28 08:25: 179개교·365건, 비판·우려 304 / 지지 45 / 그 밖 16), 노컷뉴스 12/21 보도(145개교·328건, 274/45/9, 주체별 분포), R.I.P Korea 아카이브(178개 대학·420편), 그 밖의 대학가 움직임(인천지역 대학 연대 12/22, 대구·경북 1000인 서명 12/24).
- **반응형**: 데스크톱 2열 카드 / 모바일 1열. 인쇄용 스타일 포함. JS 없이도 전체 타임라인·지역표·총회의결 정적 표 열람 가능.

---

## 4. 데이터 구조

### `data/universities.json`

| 키 | 설명 |
|---|---|
| `meta` | 제목·버전·`last_checked`·면책 문구·중립 고지·한계·주요 출처·`stage_order` |
| `regions[]` | 17개 시도: `name`(짧은 이름, 예: `서울`) · `code` · `full` · 육각형 좌표 `x`,`y` |
| `universities[]` | 기록 71건(총회의결 29 + 진행 현황 40 + 별도 찬성 움직임 2). 아래 레코드 스키마 참고 |
| `scheduled_assemblies[]` | 예정 총회 86곳: `id`(sch-01…), `name`, `campus`, `region`, `date`, `datetime`, `time`, `schedule_label`, `summary`, `sources`, `last_checked` |
| `surveys` | `national`(전국 총의조사), `gachon_global`(가천대 설문), `campus_surveys[24]`(대학별 설문 링크·결과) |
| `aggregates` | `declaration_map`(12/28 08:25), `declaration_map_reported_1220`(노컷뉴스 보도), `ripkorea_archive`(178개교 420편), `other_movements[]` |

**레코드 스키마**

```jsonc
{
  "id": "korea",                      // 고유 id (영문 슬러그)
  "name": "고려대학교",
  "campus": null,                     // 예: "세종캠퍼스"
  "region": "서울",                    // 17개 시도 중 하나
  "stage": "총회의결",                // 총회의결 | 의견취합 | 시국선언 | 연서명 | 미진행
  "stance_label": "대법원장 탄핵소추 규탄 결의안 가결",  // 안건명/상태의 중립적 표기
  "date": "2026-12-18",              // YYYY-MM-DD 또는 YYYY-MM-DD HH:MM (시각 미확인 시 날짜만)
  "order_rank": 1,                   // 총회의결 순서(1=가장 먼저), 그 외 null
  "votes": {                         // 표결이 없으면 null
    "total": 2201, "quorum": null,
    "for": 2166, "against": 9, "abstain": 26, "invalid": null,
    "for_pct": 98.4, "agenda": "대법원장 탄핵소추 규탄 결의안"
  },
  "attendance": null,                // 재석·참석 인원(확인된 경우)
  "sub_motions": [],                 // 별도 안건(위임안 등): agenda/for/against/abstain/invalid/result
  "survey": null,                    // {participants, summary, url}
  "has_counter_movement": false,     // 같은 대학에 반대 방향(찬성·촉구) 움직임 존재 여부
  "counter_note": null,
  "notes": "투표 2,201명 중 …",
  "sources": [                       // 최소 1개. type: instagram | news | survey | aggregator
    {"label": "KUTV 다시보기", "url": "https://…", "type": "news"}
  ],
  "last_checked": "2026-12-28",
  "side": "비판·우려"                // 비판·우려 | 찬성·촉구 | 기타·절차 (빌드가 없으면 stance_label 로 분류)
}
```

- `stage`가 `미진행`인 기록은 개회 무산·소집 기준 미달 등 **절차가 멈춘 사실**을 뜻합니다.
- **예정 총회**(86곳)는 `universities[]`가 아니라 `scheduled_assemblies[]`에 두어, 외부 JSON의 '총회 표결 전' 기록과 통계가 이중 계산되지 않게 했습니다.
- **표결 수치가 일부만 공개된 경우**(예: 경기대·아주대 — 찬성만 보도) 반대·기권은 `null`로 두고, 막대에는 '미확인' 빗금 구간으로 표시합니다.

### `data/external_muse.json` (외부 보강 28건)

Muse가 만든 JSON을 그대로 드롭하는 파일입니다. **빌드할 때 `universities.json`과 id 기준으로 자동 병합**됩니다.

- **id 충돌 규칙**: 이미 `총회의결` 행이 있는 대학의 반대 방향(찬성·파면 촉구) 기록은 서로 다른 id를 씁니다.
  - `yonsei`(총회의결) ↔ `yonsei-petition`
  - `ewha` ↔ `ewha-petition`
  - `hufs` ↔ `hufs-petition`
  - `konkuk` ↔ `konkuk-petition`
  - `snu` ↔ `snu-declaration`
  - `donga` ↔ `donga-petition`
- 두 행 모두 **타임라인·목록·`찬성·별도 연서명 병존` 필터**에 함께 나타나며, 총회의결 카드에는 `양측 움직임 병존` 배지와 `counter_note`가 붙습니다.
- 병합은 **멱등**입니다: `build_site.py`는 JSON 입력 파일을 수정하지 않고, 같은 id가 이미 있으면 새 행을 만들지 않고 비-null 필드만 보강합니다. 몇 번을 돌려도 99건 그대로입니다.
- 같은 이름+날짜+단계+문구가 중복이면 건너뜁니다(`validate_data.py`는 같은 이름+날짜를 경고로 알려 줍니다).

### `data/external_muse_schema.json`

새 외부 보강 JSON을 쓸 때 복사해 쓰는 빈 템플릿(주석·예시 1건·허용값 목록). `external_muse.json`에 이어 붙이면 다음 빌드에 자동 반영됩니다.

---

## 5. 뮤즈 · 제미나이 · GPT 분업 (토큰 절약)

대량 조사·정리는 외부 모델에 맡기고, 이 저장소는 **JSON만 받아 바로 합쳐지도록** 설계했습니다.

| 담당 | 맡기는 일 | 산출물 → 투입 위치 |
|---|---|---|
| **Muse** | 지역·대학 단위 사실 조사, 연서명·시국선언 현황(찬성 측 포함), 언론 보도 링크 수집 | `data/external_muse.json` (배열, id 비충돌) |
| **Gemini** | 주 1회 공공기관 설문·공모전·추가 대학 학생총회 일정 스캔, 지역별 누락 대학 점검 | `data/external_muse.json`에 append 또는 `data/latest_diff.json`의 `review_needed` 검토 메모 |
| **GPT** | 티스토리 게시글 문안(제목·메타·해시태그·FAQ), 요약 브리핑 문장 다듬기 | `tistory/post_template.md` 문안 교체(토큰은 유지) |

- 프롬프트에는 항상 **스키마(`external_muse_schema.json`)와 중립 규칙**을 함께 붙여 주세요: *"찬성은 안건명에 대한 찬성임을 명시, 수치·URL·날짜를 지어내지 말고 모르면 null/미확인, 모든 레코드에 sources 필수."*
- `fetch_updates.py`가 공개 페이지 변경을 **바뀐 행만** `data/latest_diff.json`에 남기므로, AI에게는 `review_needed` 배열만 주면 됩니다(전체 페이지를 다시 읽히지 않아도 됨).

---

## 6. 티스토리 올리기

배포는 사용자 결정 사항입니다. 아래 세 가지 중 편한 방식을 고르면 됩니다.

1. **요약 글 + 링크(가장 간단)**
   - `dist/tistory_post.md` 를 열어 티스토리 글쓰기(HTML 모드 또는 마크다운)에 붙여넣고, 하단 링크를 배포된 대시보드 주소로 바꿉니다.
2. **요약 글 + iframe 임베드**
   - `dist/tistory_embed.html` 을 HTML 모드에 붙여넣습니다(상단 요약·총회의결 29개 표·지역 요약 + 대시보드 iframe 820px). iframe 주소는 `--dashboard-url` 로 빌드하면 자동 반영됩니다.
3. **전체 대시보드를 그대로**
   - `dist/index.html` 자체를 호스팅(GitHub Pages/Cloudflare Pages)하고 티스토리에는 링크 카드만 둡니다. 단일 파일이라 파일 호스팅만 되면 어디든 동작합니다.

> 티스토리 스킨에 따라 `<iframe>`·`<details>`·`<svg>`가 필터링될 수 있습니다. 그럴 땐 방식 1(링크)이나 이미지 캡처 + 링크가 안전합니다. 글 하단의 **정정 요청·중립 고지** 문단은 지우지 마세요.

---

## 7. 자동 배포 (선택 · 사용자 결정)

`.github/workflows/update.yml` 이 준비되어 있습니다.

1. GitHub에 새 저장소를 만들고 이 폴더를 push (기본 브랜치 `main`).
2. 저장소 **Settings → Pages → Build and deployment → Source: GitHub Actions**.
3. workflow가 **6시간마다** `fetch_updates.py` → `validate_data.py` → (변경 시 커밋) → Pages 배포를 실행합니다.
4. 배포 주소가 정해지면 한 번 다시 빌드해 주소를 박아 둡니다:
   `python3 scripts/build_site.py --dashboard-url https://<아이디>.github.io/<저장소>/`

자동 실행을 원하지 않으면 `update.yml`의 `schedule:` 블록을 지우거나 파일을 지우면 됩니다. 로컬에서는 `python3 scripts/fetch_updates.py --loop 6` 로 같은 주기를 흉내 낼 수 있습니다(종료는 Ctrl+C).

### 자동 수집 동작

- 수집원(모두 공개 페이지, 로그인 없음): `ripkorea.com/statements/`(표결 29·예정 86·진행 40), `ripkorea.com/statements/records.json`(420편), `desinger-leejunwon.github.io/campus-declaration-map-2026/`(갱신 시각 2026-12-28 08:25).
- 순차 요청 · 요청 간 2.5초 간격 · `User-Agent` 명시 · 25초 타임아웃 · 실패 시 1회 재시도 · 해시(SHA-256) 비교.
- 구조화 스냅샷(학교별 상태)을 이전 실행과 비교해 **added / changed / removed 행만** `data/latest_diff.json`의 `review_needed`에 적습니다. 수집은 항상 JSON을 자동 수정하지 않으며, 검토 후 `universities.json`에 반영하는 사람/AI 판단을 거칩니다.
- 모든 수집원 실패 시 상태를 바꾸지 않고 exit 1.

---

## 8. 중립성·정확성 원칙

- **안건명 우선 표기**: “찬성 98.4%”는 ‘대법원장 탄핵소추 규탄 결의안’에 대한 찬성표 비율이며 탄핵소추 자체에 대한 찬성이 아닙니다. `중앙운영위원회 입장문 채택`(서울과기대)처럼 규탄 표현이 없는 안건도 구분해 표기했습니다.
- **양쪽 기록 병기**: 총회의결(비판·우려)과 별개로 탄핵 찬성·파면 촉구 연서명·시국선언·공동행동(서울대 12/14, 인천지역 대학 연대 12/22 등)을 함께 싣고 `양측 움직임 병존`으로 표시합니다.
- **개인·단체 선언은 대학 공식 입장이 아님**: 외부 집계(대학시국선언지도)는 “학생 명의 선언이 1건 이상 확인된 대학”을 셉니다. R.I.P Korea도 “작성자 소속을 나타내며 대학 전체의 공식 입장으로 인용하지 말 것”이라고 명시합니다.
- **지어내지 않음**: 출처에 없는 반대·기권·무효 표, 정족수, 시각은 `null` / `—`.

### 미확인(`null`)으로 둔 주요 항목

- 반대·기권·무효 표가 보도되지 않은 대학: 경기대학교(찬성 1,407·총 1,452만 보도), 아주대학교(찬성 1,150·총 1,169만 보도), 경희대 2호 안건(찬성 1,911만 보도), 동아대 위임안(가결만 보도).
- 정족수: 고려대·중앙대 서울·연세대(2,710 확인)·부산대·서강대·성균관대·숭실대·건국대·아주대·단국대·서울시립대·서울과기대·경희대 서울·전남대·제주대·POSTECH·한국교통대·고려대 세종·동아대·한국성서대·한동대·동국대 서울 등은 출처에 정족수 수치가 없어 비워 둠(연세대·한국외대·경기대·중앙대 다빈치·DGIST·이화여대는 확인값 기재).
- 확정 시각이 보도에 없는 총회(건국대·단국대·고려대·중앙대 서울·연세대·부산대·동국대·한동대)는 날짜만 기재.
- 진행 현황 일부(국립군산대·평택대·광주대 등)는 마감일·상태가 원 출처에 날짜 없이 올라와 `last_checked`(2026-12-28) 기준으로 기재.
- Muse 보강 28건 중 `participants: null` 항목은 공표 인원이 확인되지 않은 것.

---

## 9. 주의·한계

- 표결 수치는 해당 학생총회 참여 학생의 의사이며 전체 재학생·전체 대학생 여론이 아닙니다.
- 설문 반대 비율(94.78% 등)은 조사 주최 측(대학생 공동행동·각 총학생회) 공표 수치이며 자발적 응답 결과입니다.
- 외부 집계 숫자는 집계 시점마다 달라집니다(예: 12/21 보도 145개교 328건 → 12/28 08:25 179개교 365건).
- 정당·정치인·대학·학생단체와 무관하며 특정 입장을 지지하지 않습니다.

## 10. 출처

- R.I.P Korea — 조희대 대법원장 탄핵 관련 대학 시국선언문 원문: <https://ripkorea.com/statements/> (학생총회 표결·일정·진행 현황, 시국선언문 420편)
- 대학시국선언지도(이준원): <https://desinger-leejunwon.github.io/campus-declaration-map-2026/> (2026-12-28 08:25 갱신)
- 노컷뉴스 「대자보 넘치는데 집회는 '잠잠'…대학가 '새 민주주의' 실험」(2026-12-21): <https://www.nocutnews.co.kr/news/6624519>
- 연합뉴스 「대학가 '曺탄핵 찬성' 목소리도…견해 달라도 함께 토론·표결」(2026-12-24): <https://www.yna.co.kr/view/AKR20261224060700004>
- 파이낸셜뉴스/뉴스1 「인하대·인천대·경인여대 학생들 '헌재, 조희대 즉각 파면하라'」(2026-12-22): <https://www.fnnews.com/news/202612221411378902>
- 뉴저널리스트투데이 「건국대 구성원 142명 조희대 파면 촉구…대학가 탄핵 찬성 목소리도 잇따라」(2026-12-21): <https://newjournalist.today/detail.php?number=5724>
- 한국일보 「'조희대 탄핵 찬성' 했더니 "빨갱이" 조리돌림…」(2026-12-28 04:30): <https://www.hankookilbo.com/news/article/A2026122712430004385>
- 개별 표결·일정·진행 현황의 인스타그램·언론·집계 링크는 각 카드의 `sources`에 있습니다.
