# API 명세서

> 실행 이벤트와 로깅 Agent는 [2_Agent설계.md](2_Agent설계.md) 11·12절, 계획 필드의 의미는 [1-1_도메인과_대표요청.md](1-1_도메인과_대표요청.md) 3.7절을 따른다.

---

## 1. 공통

| 항목 | 내용 |
|---|---|
| 서버 | FastAPI, 기본 주소 `http://localhost:8000` |
| 경로 접두사 | `/api` |
| 형식 | 요청·응답 모두 JSON (UTF-8). 요청·응답 모델은 Pydantic으로 정의 |
| 시간 | 날짜 `YYYY-MM-DD`, 시각 `HH:MM`, 일시 ISO 8601 (`+09:00`) |
| CORS | 프론트엔드 개발 서버 주소(`http://localhost:5500`)만 허용 |
| API 문서 | `/docs` (FastAPI 자동 문서, 4.5 검증 캡처용) |

**오류 응답** (화면에 키나 내부 오류 상세를 노출하지 않음, NF3002)

```json
{ "error": { "code": "PLAN_NOT_FOUND", "message": "계획을 찾을 수 없습니다." } }
```

| HTTP | code | 상황 |
|---|---|---|
| 400 | `INVALID_REQUEST` | 형식은 맞지만 처리할 수 없는 값 (예: 종료 시각 없이 시작 시각만 수정) |
| 404 | `PLAN_NOT_FOUND`, `SESSION_NOT_FOUND`, `RECOMMENDATION_NOT_FOUND`, `NOT_FOUND`(없는 경로) | 대상 없음 |
| 405 | `METHOD_NOT_ALLOWED` | 실행 로그 수정 시도 (수정 경로가 없음) |
| 422 | `VALIDATION_ERROR` | Pydantic 검증 실패. 필드 이름만 알려 줌 |
| 500 | `INTERNAL_ERROR` | 예상하지 못한 오류. 상세는 서버 로그에만 |

대화 처리 중 Tool이 실패해도 대화 API는 200으로 답하고, 실패 내용은 응답의 `reply.notices`와 `trace`로 알린다 (NF3003).

---

## 2. 대화 API

### `POST /api/chat`

요청

```json
{ "session_id": "s_6f1c2a", "message": "나 포함 3명이서 오늘 저녁 8시부터 2시간 PC로 게임하려고 해. 총예산 10만 원 이내, 협동 위주로." }
```

| 필드 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `session_id` | string | – | 없으면 서버가 새로 만들어 응답에 담는다. 같은 값을 보내면 대화 맥락이 이어진다 |
| `message` | string | O | 1~1000자 |

응답 `200`

```json
{
  "session_id": "s_6f1c2a",
  "run_id": "r_91ab07",
  "status": "ok",
  "reply": {
    "kind": "recommendation",
    "text": "3명이 10만 원 안에서 할 수 있는 협동 게임 3개를 찾았어요. …",
    "recommendations": [
      {
        "rank": 1,
        "igdb_id": 26164,
        "steam_appid": 548430,
        "name": "Deep Rock Galactic",
        "header_image": "https://shared.akamai.steamstatic.com/…/header.jpg",
        "genres": ["액션"],
        "required_age": 0,
        "max_players": 4,
        "player_basis": "onlinecoopmax",
        "player_estimated": false,
        "price_krw": 32000,
        "is_free": false,
        "discount_pct": 0,
        "total_cost_krw": 96000,
        "budget_krw": 100000,
        "deal_status": "OK",
        "deal": { "cheapest_now_usd": 28.49, "cheapest_store": "Gamesplanet", "cheapest_ever_usd": 8.10, "cheapest_ever_date": "2026-10-02", "deal_url": "https://www.cheapshark.com/redirect?dealID=…" },
        "store_url": "https://store.steampowered.com/app/548430"
      }
    ],
    "excluded": [
      { "name": "Grand Theft Auto V", "steam_appid": 271590, "reason_code": "NO_PLAYER_INFO", "reason": "PC 기준 협동 인원 정보가 없어 판단하지 않았어요" }
    ],
    "criteria": {
      "party_size": 3, "budget_krw": 100000, "game_mode": "coop", "game_mode_relaxed": false, "genres": [],
      "play_date": "2026-11-18", "start_time": "20:00", "end_time": "22:00",
      "defaults_applied": ["platform=pc"],
      "formulas": ["최대 인원 ≥ 3명", "총비용 = 1인 가격 × 3명 ≤ 100,000원"]
    },
    "reverse_criteria": [],
    "evidence": [
      { "tool": "search_games", "source": "IGDB", "checked_at": "2026-11-18T19:30:02+09:00", "calls": 1 },
      { "tool": "get_game_details", "source": "Steam Store", "checked_at": "2026-11-18T19:30:03+09:00", "calls": 6 },
      { "tool": "get_deal_info", "source": "CheapShark", "checked_at": "2026-11-18T19:30:04+09:00", "calls": 1 }
    ],
    "notices": ["가격은 2026-11-18 19:30 조회 기준이에요.", "USD 가격은 참고용이며 예산 판단에는 원화 가격만 썼어요."],
    "saved_plan": null,
    "overlaps": []
  },
  "replans": [],
  "trace": [
    { "seq": 1, "ts": "…", "type": "run_started", "node": null, "summary": "요청 수신" },
    { "seq": 3, "ts": "…", "type": "llm_decision", "node": "analyze", "summary": "의도 plan_create: 인원·예산·시간 조건으로 게임 추천을 요청함" },
    { "seq": 9, "ts": "…", "type": "tool_returned", "node": "execute", "summary": "search_games 성공 10건 (OK 6, NO_PLAYER_INFO 3, NO_STEAM_ID 1) 512ms" }
  ]
}
```

| 필드 | 설명 |
|---|---|
| `status` | `ok`, `clarify`(되묻기), `limit_reached`(재계획 상한 도달), `error`(분석 실패 등) |
| `reply` | [2_Agent설계.md](2_Agent설계.md) 9.1절 응답 구조 |
| `replans` | `[{round, change, reason}]` 재계획 이력. 화면에서 재계획 지점을 구분해 표시 (F3019) |
| `trace` | 이번 실행의 이벤트를 발생 순서대로: `seq`, `ts`, `type`, `node`, `round`, `summary`(서버가 만든 한 줄 설명), `payload`(이벤트 원본) |
| `inspection` | 이번 실행의 이상 징후 판정 (심화 F3020): `verdict`(`normal`, `anomaly`, `indeterminate`), `warning_count`, 규칙별 `rules[{code, label, status, detail, evidence}]`. 로깅 Agent가 꺼져 있으면 null |
| `elapsed_ms` | 요청 처리 시간 |
| `reply.fact` | 사실 조회 결과: 게임명, 출시 연도, 협동·온라인 최대 인원, 인원 값을 얻은 플랫폼, 가격(가격 질문일 때) |
| `reply.candidates` | 이름이 여러 게임과 맞을 때(`AMBIGUOUS`) 되묻기용 후보 이름 |

되묻기 응답 예 (R6)

```json
{ "session_id": "s_6f1c2a", "run_id": "r_a01", "status": "clarify",
  "reply": { "kind": "clarify", "text": "본인 포함 몇 명이서 하실 건가요?", "recommendations": [], "excluded": [], "notices": [] },
  "replans": [], "trace": [ ] }
```

---

## 3. 계획 관리 API (F3015, F3016)

### 계획 모델 (`Plan`)

```json
{
  "plan_id": 12,
  "session_id": "s_6f1c2a",
  "game_name": "Deep Rock Galactic",
  "igdb_id": 26164,
  "steam_appid": 548430,
  "play_date": "2026-11-18",
  "start_time": "20:00",
  "end_time": "22:00",
  "participant_count": 3,
  "participants": [{ "name": "민수" }],
  "max_players": 4,
  "player_basis": "onlinecoopmax",
  "price_per_person_krw": 32000,
  "total_cost_krw": 96000,
  "budget_krw": 100000,
  "price_checked_at": "2026-11-18T19:30:03+09:00",
  "store_url": "https://store.steampowered.com/app/548430",
  "memo": null,
  "created_at": "2026-11-18T19:31:10+09:00",
  "updated_at": "2026-11-18T19:31:10+09:00"
}
```

### 경로

| 메서드 | 경로 | 요청 | 응답 | 설명 |
|---|---|---|---|---|
| GET | `/api/plans` | 쿼리 `date`(선택) | `{ "items": [Plan] }` | 날짜·시작 시각 순. 각 계획에 시간이 겹치는 계획 id 목록 `overlap_ids`를 붙인다 |
| GET | `/api/plans/{plan_id}` | – | `Plan` | 없으면 404 |
| POST | `/api/plans` | `PlanCreate` | `201 { "plan": Plan, "overlaps": [Overlap] }` | 화면의 "저장" 버튼. 대화의 `plan_confirm`도 같은 서비스 함수를 쓴다 |
| PATCH | `/api/plans/{plan_id}` | `PlanUpdate` | `{ "plan": Plan, "overlaps": [Overlap] }` | 수정 후 겹침을 다시 확인 |
| DELETE | `/api/plans/{plan_id}` | – | `204` | |

`PlanCreate`: 가격과 게임 정보는 클라이언트가 보내지 않고, 서버가 세션 Memory의 직전 추천에서 읽는다 (조회 값을 지어내지 못하게 함).

```json
{ "session_id": "s_6f1c2a", "recommendation_rank": 1, "play_date": "2026-11-18", "start_time": "20:00", "end_time": "22:00", "participants": [{ "name": "민수" }], "memo": "디스코드 채널 1" }
```

`PlanUpdate`: 아래 필드만 수정할 수 있다. 가격은 조회 값이므로 수정하지 않는다. 인원을 바꾸면 `total_cost_krw`를 다시 계산한다.

```json
{ "play_date": "2026-11-19", "start_time": "21:00", "end_time": "23:00", "participant_count": 4, "participants": [], "memo": "…" }
```

`Overlap`: `{ "plan_id": 9, "game_name": "Stardew Valley", "play_date": "2026-11-18", "start_time": "21:00", "end_time": "23:00" }`

**시간 겹침 판단**: 각 계획을 `[시작 일시, 종료 일시)` 구간으로 본다. 종료 시각이 시작 시각보다 이르거나 같으면 다음 날 종료로 본다. 저장·수정한 계획의 날짜와 앞뒤 하루의 계획 중 `a.시작 < b.종료`이고 `b.시작 < a.종료`인 계획을 `overlaps`로 돌려준다. 겹쳐도 저장은 막지 않는다.

---

## 4. 실행 로그 API (F3014)

| 메서드 | 경로 | 응답 | 설명 |
|---|---|---|---|
| GET | `/api/logs` | `{ "items": [LogSession] }` | 세션 목록, 최근 순 |
| GET | `/api/logs/{session_id}` | `LogDetail` | 실행(run)별로 묶은 이벤트를 발생 순서대로. 쿼리 `run_id`로 한 실행만 조회. 실행마다 `inspection`(판정)과 `diagnosis`(LLM 진단, 이상일 때만)를 붙인다 |
| DELETE | `/api/logs/{session_id}` | `204` | 세션의 실행 로그와 그 판정·진단 삭제 |

수정 경로(PUT, PATCH)는 두지 않는다. 기록을 고칠 수 있으면 관찰의 의미가 사라지기 때문이다.

```json
// LogSession
{ "session_id": "s_6f1c2a", "title": "나 포함 3명이서 오늘 저녁 8시부터…", "started_at": "…", "last_event_at": "…", "run_count": 2, "event_count": 57 }

// LogDetail
{
  "session_id": "s_6f1c2a",
  "runs": [
    {
      "run_id": "r_91ab07", "started_at": "…", "status": "ok", "replan_count": 0,
      "events": [ { "seq": 1, "ts": "…", "type": "run_started", "node": null, "payload": { "user_message": "…" } } ],
      "inspection": { "run_id": "r_91ab07", "session_id": "s_6f1c2a", "verdict": "anomaly", "warning_count": 1, "checked_at": "…",
                      "rules": [ { "code": "EXCESSIVE_REPLAN", "label": "과도한 재계획", "status": "warning", "detail": "재계획 3회 (기준 3회 이상): …", "evidence": [18, 30, 42] } ] },
      "diagnosis": { "status": "done", "text": "문제는 메인 Agent의 계획 수립 및 재계획 과정에 있습니다. …", "reason": null, "model": "gpt-4.1-mini", "created_at": "…" }
    }
  ]
}
```

---

## 5. 상태 API

| 메서드 | 경로 | 응답 | 용도 |
|---|---|---|---|
| GET | `/api/health` | 아래 | 화면 상단의 API 키 누락 안내 (F3019). 키 값은 절대 담지 않고 설정 여부만 담음 |
| GET | `/api/tools` | `[{ name, category, source, requirement, description, input_schema }]` | 등록된 Tool 명세 확인 (4.1 검증) |

```json
{
  "status": "ok",
  "llm": { "ready": true, "model": "gpt-4.1-mini", "missing": [] },
  "tools": {
    "search_games": { "ready": false, "missing": ["IGDB_CLIENT_ID", "IGDB_CLIENT_SECRET"] },
    "get_game_details": { "ready": true, "missing": [] },
    "get_deal_info": { "ready": true, "missing": [] }
  },
  "logging_agent": "on"
}
```

---

## 6. 저장 구조 (SQLite)

계획·Memory와 실행 로그를 다른 파일로 나눈다. 로그 저장이 실패하거나 잠겨도 계획 저장과 대화에 영향이 없게 하기 위함이다.

### `app.db`

```sql
CREATE TABLE plans (
  plan_id              INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id           TEXT    NOT NULL,
  game_name            TEXT    NOT NULL,
  igdb_id              INTEGER,
  steam_appid          INTEGER NOT NULL,
  play_date            TEXT    NOT NULL,          -- YYYY-MM-DD
  start_time           TEXT    NOT NULL,          -- HH:MM
  end_time             TEXT    NOT NULL,          -- HH:MM (시작보다 이르면 다음 날 종료)
  participant_count    INTEGER NOT NULL,
  participants         TEXT    NOT NULL DEFAULT '[]',  -- JSON
  max_players          INTEGER,
  player_basis         TEXT,
  price_per_person_krw INTEGER NOT NULL,
  total_cost_krw       INTEGER NOT NULL,
  budget_krw           INTEGER,
  price_checked_at     TEXT    NOT NULL,
  store_url            TEXT,
  memo                 TEXT,
  created_at           TEXT    NOT NULL,
  updated_at           TEXT    NOT NULL
);
CREATE INDEX idx_plans_date ON plans(play_date, start_time);

CREATE TABLE session_memory (
  session_id  TEXT PRIMARY KEY,
  memory      TEXT NOT NULL,                       -- JSON (Agent설계 10절)
  updated_at  TEXT NOT NULL
);
```

### `logs.db`

```sql
CREATE TABLE log_events (
  event_id    TEXT PRIMARY KEY,
  session_id  TEXT    NOT NULL,
  run_id      TEXT    NOT NULL,
  seq         INTEGER NOT NULL,
  ts          TEXT    NOT NULL,
  type        TEXT    NOT NULL,
  node        TEXT,
  payload     TEXT    NOT NULL                     -- JSON 원본 그대로
);
CREATE INDEX idx_log_events_session ON log_events(session_id, run_id, seq);
```

- 실행 로그는 덧붙이기(INSERT)와 세션 단위 삭제(DELETE)만 한다. UPDATE 문은 쓰지 않는다.
- 심화 F3020의 판정(`run_inspections`)과 진단(`run_diagnoses`)은 같은 `logs.db`의 다른 테이블에 둔다. 진단은 판정을 고치지 않는다.

```sql
CREATE TABLE run_inspections (run_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, verdict TEXT NOT NULL,
                              warning_count INTEGER NOT NULL, rules TEXT NOT NULL, checked_at TEXT NOT NULL);
CREATE TABLE run_diagnoses   (run_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, status TEXT NOT NULL,
                              text TEXT, reason TEXT, model TEXT, created_at TEXT NOT NULL);
```
- 세션 목록은 `log_events`를 `session_id`로 묶어 계산한다. 제목은 그 세션 첫 `run_started`의 `user_message`다.

---

## 7. 화면 구성 (F3018, F3019)

Vue 3(CDN 빌드 `vue@3.5.13`, 별도 빌드 도구 없음) 단일 페이지에 탭 3개를 둔다. 프론트엔드는 `frontend/` 폴더에 두고 백엔드와 다른 포트로 띄운다 (NF3006). 백엔드 주소는 `frontend/config.js`에서 바꾼다.

```
# 백엔드 (포트 8000)
.venv/Scripts/python -m uvicorn app.api.main:app --app-dir backend --port 8000
# 프론트엔드 (포트 5500) → 브라우저에서 http://localhost:5500
.venv/Scripts/python -m http.server 5500 --directory frontend
```

| 화면 | 구성 | 호출 API |
|---|---|---|
| 대화 | 왼쪽: 대화 목록과 입력창, 추천 카드(이미지, 최대 인원, 1인 가격, 총비용, 할인 정보, 상점·할인 링크, 저장 버튼), 제외 후보 접기 목록, 판단 기준과 역산 기준. 오른쪽: 실행 과정 패널(단계 진입·종료, Tool 호출과 소요 시간, LLM 판단과 이유를 순서대로 표시, 재계획 지점은 구분선과 색으로 강조, 실패는 빨간 표시) | `POST /api/chat`, `POST /api/plans`, `GET /api/health` |
| 계획 관리 | 날짜순 목록(날짜, 시간, 게임, 인원, 총비용, 겹침 표시), 상세·수정 양식, 삭제 버튼. 수정·삭제 후 목록을 바로 다시 불러옴 | `GET/PATCH/DELETE /api/plans`, `GET /api/plans/{id}` |
| 실행 로그 | 세션 목록 → 실행별 이벤트 표(순서, 시각, 종류, 노드, 내용), 실행별 이상 징후 판정(규칙별 결과, 근거 이벤트 번호)과 LLM 원인 진단, 세션 삭제 버튼. 수정 기능 없음 | `GET /api/logs`, `GET /api/logs/{id}`, `DELETE /api/logs/{id}` |

| 상태 표시 (F3019) | 방법 |
|---|---|
| 처리 중 | 요청을 보내면 입력창을 잠그고 "분석 중…" 표시와 경과 시간을 보여 줌 |
| Tool 실패 | 실행 과정 패널에 실패 단계를 빨간색으로, 답변에 `notices` 안내를 표시 |
| API 키 누락 | 화면을 열 때 `/api/health`를 불러 준비되지 않은 Tool이 있으면 상단에 "IGDB 키가 설정되지 않았어요(.env의 IGDB_CLIENT_ID)" 같이 표시. 키 값은 표시하지 않음 |
| 서버 오류 | 일반 오류 문구만 표시 (NF3002) |
