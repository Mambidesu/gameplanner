# Agent 설계

> 대표 요청(R1~R8), 의도 분류, 조건 분류는 [1-1_도메인과_대표요청.md](1-1_도메인과_대표요청.md) 3절을, Tool 입출력과 실패 코드는 [3_Tool정의서.md](3_Tool정의서.md)를 따른다.
> 이 문서는 메인 Agent의 실행 단계·상태·판단·재계획·Memory와, 실행 이벤트·로깅 Agent를 정한다. API 경로와 저장 구조는 [4_API명세서.md](4_API명세서.md)에 있다.

---

## 1. 구성 요소

| 구성 요소 | 책임 | LLM 사용 |
|---|---|---|
| 메인 Agent | 의도 분석 → 계획 수립 → Tool 호출 → 결과 통합·판단(재계획) → 최종 응답. LangGraph 그래프 | 의도 분석, 첫 계획, 응답 요약에서만 |
| 로깅 서브 Agent | 실행 이벤트를 구독해 세션 단위 실행 로그로 저장 | 사용하지 않음 (F3013) |
| Tool 레지스트리 | Tool 명세(이름·설명·입력 스키마) 등록, 실행, 공통 응답 형식 보장 | – |
| 이벤트 버스 | 발행·구독 중계. 발행자는 구독자를 모름 | – |
| 저장소 | 계획(`app.db`), 세션 Memory(`app.db`), 실행 로그(`logs.db`) | – |
| 백엔드 API | FastAPI. 대화, 계획 관리, 실행 로그 조회 | – |
| 프론트엔드 | 대화 화면, 계획 관리 화면, 실행 로그 화면 | – |

```
[프론트엔드] ──POST /api/chat──> [API 계층] ──> [메인 Agent 그래프] ──> [Tool 레지스트리] ──> IGDB / Steam Store / CheapShark
                                    │                  │
                                    │               publish
                                    │                  ▼
                                    │            [이벤트 버스] ──> [로깅 Agent] ──> logs.db
                                    └── 요청별 추적 수집기(구독자) <──┘   (응답의 trace로 반환)
```

코드 배치 (NF3006: Agent와 Tool 코드를 파일로 분리)

```
backend/app/
  config.py                 실행 설정(.env)
  container.py              구성 요소 조립 (API·스크립트·테스트 공용)
  tools/                    base.py(공통 응답·실패 코드) registry.py http.py genres.py igdb.py steam_store.py cheapshark.py
  agent/                    state.py graph.py(그래프·실행기) analyze.py plan.py execute.py judge.py respond.py prompts.py llm.py cache.py
  events/                   bus.py(버스·발행자·추적 수집기) schema.py(이벤트 형식·화면용 한 줄 요약)
  logging_agent/            agent.py
  data/                     db.py plans_repo.py logs_repo.py sessions_repo.py
  services/                 plans.py (계획 저장: 대화와 화면 공용)
  api/                      main.py routes.py schemas.py
backend/tests/              Tool·Agent·API 테스트 (가짜 LLM·가짜 Tool 사용)
frontend/                   index.html app.js style.css config.js
```

---

## 2. 메인 Agent 실행 흐름

```mermaid
flowchart LR
  S((시작)) --> A[analyze<br/>의도 분석]
  A -->|plan_create, fact_query| P[plan<br/>계획 수립]
  A -->|chitchat, 되묻기, 범위 밖, plan_confirm| R[respond<br/>최종 응답]
  P --> X[execute<br/>Tool 호출]
  X --> J[judge<br/>결과 통합·판단]
  J -->|통과 후보 0개, 재계획 가능| P
  J -->|통과 후보 있음, 보조 정보 단계 남음| X
  J -->|그 외| R
  R --> E((종료))
```

| 노드 | 읽는 상태 | 처리 | 쓰는 상태 | LLM | 주요 이벤트 |
|---|---|---|---|---|---|
| `analyze` | `user_message`, `memory` | 의도 분류와 조건 추출(LLM) → 규칙 검증(4.3절) → 후속 요청 병합 → 되묻기·범위 밖 판단 | `intent`, `intent_reason`, `conditions`, `clarify`, `route` | 1회 | `llm_decision(intent)`, `conditions_extracted`, `clarification_requested` |
| `plan` | `intent`, `conditions`, `replan` | 첫 회: LLM이 Tool 명세를 보고 계획 전체(호출할 Tool과 순서)를 구조화 출력으로 냄 → 규칙으로 검증·보완 → 인자는 조건으로 채움. 재계획: 규칙으로 인자만 바꿈 | `plan` | 첫 회만 1회 | `llm_decision(plan)`, `plan_created`, `plan_validation_failed`, `replan_started` |
| `execute` | `plan`, `phase`, `tool_results`, 세션 캐시 | 현재 단계(`collect` 또는 `enrich`)의 Tool을 순서대로 호출. 앞 Tool 출력으로 입력을 채움. 캐시에 있으면 호출하지 않음 | `tool_results`, `errors`, `fatal` | 0 | `tool_called`, `tool_returned`, `tool_cache_hit`, `tool_skipped` |
| `judge` | `tool_results`, `conditions` | 후보별 제약 판단(7절) → 다음 경로 결정(재계획/보조 정보/응답) | `evaluation`, `decision`, `replan` | 0 | `judgement_made`, `replan_limit_reached` |
| `respond` | 전체 | 응답 구조 생성(9절), 요약 문장 생성(LLM), `plan_confirm`이면 계획 저장, Memory 갱신 | `reply`, `memory` | 0~1회 | `llm_decision(summary)`, `plan_saved`, `run_finished` |

- 그래프는 LangGraph `StateGraph`로 만들고, 분기는 조건부 엣지(`route`, `decision`)로 정한다.
- 인사·사용법 질문처럼 부를 Tool이 없는 요청은 `plan`을 건너뛴다 (F3006).
- 요청당 LLM 호출은 많아야 3회(의도 분석, 첫 계획, 응답 요약)다. 재계획 회차에서는 LLM을 부르지 않는다.

---

## 3. 단계 사이에 전달하는 상태 (`AgentState`)

| 필드 | 타입 | 쓰는 노드 | 설명 | Memory 보관 |
|---|---|---|---|---|
| `session_id`, `run_id` | str | API | 세션(대화)과 실행(요청 1건) 식별자. 모든 이벤트에 들어감 | – |
| `user_message` | str | API | 이번 요청 원문 | 최근 대화로 요약 보관 |
| `memory` | `SessionMemory` | API → `respond` | 10절 | O |
| `intent`, `intent_reason` | str | `analyze` | 의도와 LLM이 밝힌 이유 | 의도만 |
| `conditions` | `Conditions` | `analyze` | 병합까지 끝난 조건 (4.2절) | O |
| `clarify` | `{missing[], question}` \| null | `analyze` | 되묻기 내용 | – |
| `route` | str | `analyze` | `plan` 또는 `respond` | – |
| `plan` | `{round, source, steps[]}` | `plan` | 5.2절 계획 단계 목록 | – |
| `phase` | `"collect"` \| `"enrich"` | `plan`, `judge` | 실행할 계획 단계 묶음 | – |
| `tool_results` | `{tool_name: [호출 기록]}` | `execute` | 호출 기록 = `{step_id, round, args, ok, data 요약, error, elapsed_ms, cached}` | – (요약만 응답·Memory에) |
| `errors` | list | `execute` | Tool 실패 사유 `{tool, code, message}` | – |
| `fatal` | `{code, tool}` \| null | `execute` | `MISSING_API_KEY`, `AUTH_FAILED` | – |
| `evaluation` | `{passed[], excluded[], reverse_criteria[]}` | `judge` | 7절 | 추천 요약만 |
| `decision` | str | `judge` | `replan`, `enrich`, `respond` | – |
| `replan` | `{count, history[], seen_igdb_ids[], offset, game_mode, genres}` | `judge`, `plan` | 8절 | – |
| `reply` | `Reply` | `respond` | 9절 응답 구조 | 텍스트 요약만 |
| `stats` | `{llm_calls, tool_calls, started_at}` | 전체 | 실행 통계 (`run_finished` 이벤트에 실음) | – |

---

## 4. 의도 분석 (F3005)

### 4.1 처리 순서

1. LLM에 이번 요청, 오늘 날짜와 요일(KST), 직전 조건(Memory)을 주고 구조화 출력으로 의도와 조건을 받는다.
2. 규칙으로 결과를 다시 확인한다 (4.3절). LLM이 요청에 없는 값을 채웠으면 버린다.
3. 후속 요청이면 직전 조건에 바뀐 값만 덮어쓴다 (4.5절).
4. 되묻기와 범위 밖 여부를 규칙으로 판단한다 (4.4절).
5. 의도와 이유는 `llm_decision` 이벤트로, 최종 조건과 버린 값은 `conditions_extracted` 이벤트로 남긴다 (F3012).

### 4.2 추출 스키마 (`AnalysisResult`)

조건마다 값과 함께 **근거 문구**(`*_text`)를 받는다. 근거 문구는 요청 원문에 그대로 있어야 한다.

| 필드 | 타입 | 예 ("나 포함 3명이서 오늘 저녁 8시부터 2시간 … 총예산 10만 원 … 협동 위주로") | 근거 필드 |
|---|---|---|---|
| `intent` | `plan_create` \| `fact_query` \| `plan_confirm` \| `calendar_register` \| `chitchat` | `plan_create` | `intent_reason` |
| `is_followup` | bool | false ("같은 조건에서 …"이면 true) | `intent_reason` |
| `play_date` | date | 2026-11-18 | `date_text`="오늘" |
| `start_time` / `duration_minutes` / `end_time` | "HH:MM" / int / "HH:MM" | 20:00 / 120 / – | `time_text`="저녁 8시부터 2시간" |
| `party_size`, `party_basis` | int, `total` \| `friends_only` \| `ambiguous` | 3, `total` | `party_text`="나 포함 3명이서" |
| `budget_krw`, `budget_basis` | int, `total` \| `per_person` | 100000, `total` | `budget_text`="총예산 10만 원" |
| `game_mode` | `coop` \| `multiplayer` | `coop` | `mode_text`="협동 위주로" |
| `mode_strict` | bool ("협동만"처럼 다른 유형을 원하지 않음) | false | `mode_strict_text` (한정 표현 포함) |
| `genres` | 장르 키 목록 (아래 표의 값만 허용) | [] | `genre_text` |
| `genre_strict` | bool ("MOBA 게임만"처럼 다른 장르를 원하지 않음) | – | `genre_strict_text` (한정 표현 포함) |
| `platform` | `pc` \| `console` \| `mobile` | `pc` | `platform_text`="PC로" |
| `game_name` | str (공식 영어 제목으로 정규화) | – | `game_name_text` |
| `exclude_previous` | bool ("다른 게임으로", "이거 말고") | – | `exclude_text` |
| `selection_rank` | int (`plan_confirm`의 "2번") | – | `selection_text` |
| `memo` | str | – | – |

**장르 키** (LLM 출력은 이 값으로 제한하고, `search_games`가 IGDB id로 바꾼다. id는 2026-11-19 IGDB `genres`·`themes` 응답으로 확인)

| 장르 키 | IGDB 조건 | 장르 키 | IGDB 조건 |
|---|---|---|---|
| 슈팅 | genre 5 | 레이싱 | genre 10 |
| RPG | genre 12 | 스포츠 | genre 14 |
| 전략 | genre 11, 15, 16 | 격투 | genre 4 |
| 어드벤처 | genre 31 | 인디 | genre 32 |
| 시뮬레이션 | genre 13 | 액션 | theme 1 |
| 퍼즐 | genre 9 | 생존 | theme 21 |
| 플랫포머 | genre 8 | 공포 | theme 19 |
| 카드·보드 | genre 35 | 샌드박스 | theme 33 |
| MOBA | genre 36 | 오픈월드 | theme 38 |
| 파티 | theme 40 | | |

여러 장르를 말하면 하나라도 맞는 게임을 찾는다(OR). 목록에 없는 장르는 장르 조건 없이 진행하고 응답에 "지원하지 않는 장르라 장르 조건을 적용하지 않았다"고 밝힌다.

### 4.3 규칙 검증 (LLM 결과를 그대로 믿지 않음)

| 규칙 | 내용 |
|---|---|
| 근거 확인 | `*_text`가 요청 원문에 없으면 그 조건을 버리고 `dropped_fields`에 기록한다 (요청에 없던 조건을 임의로 채우지 않음, 4.2 검증 항목) |
| 인원 | 본인 포함 여부는 `party_text`에 규칙을 먼저 적용한다: "포함" → 그대로, "친구 N명이랑/과/하고" → +1, "친구 N명이서" → 되묻기, "N명이서/N명이" → 그대로. 규칙으로 정할 수 없을 때만 LLM의 `party_basis`를 쓴다 (기획 3.3절 인원 해석 규칙). 설계 시험에서 LLM이 "12명이서"를 모호로 판단한 것을 바로잡기 위함 |
| 직전 추천 제외 | LLM이 `exclude_previous`를 근거 문구("다른", "말고", "빼고", "제외" 포함)와 함께 냈거나, 원문에 "다른 게임/거", "말고", "빼고"가 있으면 직전에 보여 준 게임의 igdb_id를 `exclude_igdb_ids`로 둔다. 직전 추천이 있을 때만 적용하고, 후속 요청으로 보고 직전 조건을 이어받는다. LLM이 "이거 말고 또 다른 거 있어?"를 제외 요청으로 표시하지 않은 사례가 있어 규칙을 함께 쓴다 |
| 추천 순번 | `selection_rank`는 근거 문구 대신 원문에 "N번", "N위", "첫/두/세 번째"가 있는지 규칙으로 확인한다. 대표 시나리오 검증에서 LLM이 근거 문구를 옮기지 않아 순번이 버려진 사례를 바로잡기 위함 |
| 고정 여부 | `mode_strict`, `genre_strict`는 LLM이 true라고 했고, 근거 문구가 원문에 있으며, 그 문구에 한정 표현('만'(금액 '만 원' 제외), 'only', '말고는', '외에는')이 있을 때만 true. 설계 시험에서 LLM이 "협동 게임 할 건데"를 고정으로 판단한 것을 바로잡기 위함 |
| 예산 | `per_person` → `budget_krw × party_size`로 총예산 환산. 인원이 없으면 환산을 미루고 되묻기 |
| 시간 | `end_time`이 없고 `duration_minutes`가 있으면 `end_time = start_time + duration`. 자정을 넘기면 다음 날로 넘어가는 계획으로 본다 |
| 기본값 | 게임 유형이 없으면 `coop`(완화 가능), 플랫폼이 없으면 `pc`. 적용한 기본값은 `defaults_applied`로 기록하고 응답 판단 기준에 표시 |
| 범위 | 인원 1~64, 예산 0~1,000,000원. 범위를 벗어나면 그 조건을 버리고 되묻기 |

### 4.4 되묻기와 범위 밖 판단 (Tool 호출 전, 규칙)

| 의도 | 조건 | 처리 |
|---|---|---|
| `plan_create` | 인원 없음 또는 `ambiguous` | 되묻기: "본인 포함 몇 명이서 하실 건가요?" (R6) |
| `plan_create` | 플랫폼이 `console`, `mobile` | 범위 밖 안내: "PC(Steam) 게임만 추천할 수 있어요" |
| `plan_create` | 날짜·시각 없음 | 되묻지 않고 추천 진행. 저장할 때 묻는다 |
| `fact_query` | 게임명 없음 | 되묻기: "어떤 게임이 궁금하신가요?" |
| `plan_confirm` | Memory에 직전 추천이 없음 | 안내: "먼저 추천을 받아 주세요" |
| `plan_confirm` | 순번 없음, 추천이 2개 이상 | 되묻기: "몇 번 게임으로 저장할까요?" |
| `plan_confirm` | 날짜 또는 시작·종료 시각 없음 | 되묻기: "날짜와 시작 시각, 플레이 시간을 알려 주세요" |
| `calendar_register` | 심화 미구현 상태 | 안내: "캘린더 등록은 아직 지원하지 않아요" |

### 4.5 후속 요청 병합 (F3010)

- `is_followup = true`이면 `conditions = memory.conditions`에서 시작해, 이번에 추출된(근거가 확인된) 필드만 덮어쓴다.
- 바뀐 필드는 `changed_fields`로 이벤트에 남긴다. 예: R7 "같은 조건에서 예산만 6만 원으로" → `changed_fields = ["budget_krw"]`.
- 조건은 그대로 두고 후보만 다시 구성하는 요청(R9 "같은 조건에서 다른 게임으로")은 `exclude_igdb_ids`만 바뀐다. 검색·가격은 캐시를 쓰고, 판단 단계에서 직전 추천을 제외한다. 제외 목록은 이어받지 않으므로, 그다음 "예산만 바꿔" 같은 요청에서는 다시 모든 후보를 판단한다.
- `is_followup = false`이면 직전 조건을 쓰지 않는다. 단, `plan_confirm`은 직전 추천과 조건(날짜·시각)을 참조한다.

---

## 5. 계획 수립 (F3006)

### 5.1 첫 계획: LLM이 Tool 명세를 보고 계획 전체를 냄

1. 레지스트리의 Tool 명세(이름·설명·입력 스키마)를 프롬프트에 넣고, 의도·조건·요청 원문을 주어 "필요한 Tool을 실행 순서대로 모두 고르라. 앞 Tool 출력이 다음 Tool 입력이 되는 경우도 포함하라. 필요 없는 Tool은 고르지 마라"고 지시한다.
2. 구조화 출력 `PlanDraft{steps: [{tool, reason}]}`로 받는다. `tool` 값은 레지스트리에 등록된 이름으로 제한한다. 이 선택과 이유는 `llm_decision(plan)` 이벤트로 남긴다.
3. 규칙으로 검증하고 보완한다. 보완한 내용은 `plan_created.repairs`에 남긴다.
   - 의도에 허용되지 않은 Tool은 뺀다 (`plan_create`: 세 Tool, `fact_query`: `search_games` + `get_game_details`)
   - 의도별 필수 Tool이 빠졌으면 더한다 (`plan_create`의 `get_deal_info`, 모든 의도의 `search_games`)
   - 의존 순서(`search_games` → `get_game_details` → `get_deal_info`)로 다시 정렬한다
4. LLM 호출이 실패하거나 결과를 쓸 수 없으면 5.3절 의도별 기본 계획을 쓰고, `plan_validation_failed` 이벤트에 사유를 남긴다.
5. **인자는 LLM이 아니라 조건과 앞 Tool 출력으로 채운다.** 앞 Tool 결과가 필요한 인자(`steam_appids`)는 실행할 때 채운다. 모델이 식별자를 지어내지 못하게 하기 위함이다.

> 설계 시험에서 `bind_tools`로 Tool을 넘기면 LLM은 지금 부를 수 있는 Tool(`search_games`) 하나만 골랐다. 계획을 먼저 세우는 구조에 맞지 않아 구조화 출력으로 바꿨다. 구조화 출력은 인원 질문(R8)과 가격 질문(X2)을 구분해 `get_game_details` 포함 여부를 맞게 정했지만, 추천 요청에서 `get_deal_info`는 빠뜨려 3번의 보완 규칙을 두었다. 자세한 결과는 [1-2_기획검증결과.md](1-2_기획검증결과.md) 6.2절.

### 5.2 계획 단계 구조

```json
{
  "round": 0,
  "source": "llm",
  "steps": [
    { "step_id": "s1", "tool": "search_games", "phase": "collect",
      "args": { "min_players": 3, "game_mode": "coop", "platform": "pc", "genres": [], "limit": 10, "offset": 0, "exclude_ids": [] },
      "fixed_args": ["min_players", "platform"], "input_from": null, "reason": "후보 게임이 정해지지 않음" },
    { "step_id": "s2", "tool": "get_game_details", "phase": "collect",
      "args": {}, "input_from": "s1.items[status=OK & max_players>=party_size].steam_appid", "reason": "예산 비교에 원화 가격 필요" },
    { "step_id": "s3", "tool": "get_deal_info", "phase": "enrich",
      "args": {}, "input_from": "judge.passed[:3].steam_appid", "reason": "추천 게임의 할인 정보 제시" }
  ]
}
```

- `source`: `llm`(첫 계획), `template`(검증 실패 시 기본 계획), `replan_rule`(재계획).
- `fixed_args`: 사용자 조건으로 정한 인자. 재계획 규칙이 바꿀 수 있는 인자와 구분한다 (`mode_strict`이면 `game_mode`도 고정). 심화 F3021의 고정 인자로 그대로 쓴다.
- 계획은 상태(`plan`)와 `plan_created` 이벤트에 남아 이후 단계와 로그에서 참조한다.

### 5.3 의도별 기본 계획 (검증 기준이자 대체 계획)

| 의도 | 계획 |
|---|---|
| `plan_create` | `search_games`(조건 검색) → `get_game_details` → [판단] → `get_deal_info`(통과 후보 상위 3개) |
| `fact_query` (인원·모드 질문) | `search_games`(이름 검색) |
| `fact_query` (가격 질문 포함) | `search_games`(이름 검색) → `get_game_details` |
| `chitchat`, `plan_confirm`, 되묻기 | 계획 없음 (계획 단계 건너뜀) |

---

## 6. Tool 호출과 결과 통합 (F3007)

| 규칙 | 내용 |
|---|---|
| 실행 순서 | 현재 `phase`의 단계를 계획 순서대로 실행한다. `collect`가 끝나면 `judge`, 통과 후보가 있으면 `enrich` |
| 입력 채우기 | `input_from` 규칙으로 앞 Tool 출력에서 값을 꺼낸다 (아래 표). 채울 값이 없으면 호출하지 않고 `tool_skipped` |
| 결과 보관 | `tool_results[tool_name]`에 호출 기록을 쌓는다. 응답과 로그에는 항목 수, 상태별 개수 같은 요약만 남긴다 |
| 캐시 | `get_game_details`와 `get_deal_info`는 AppID별, `search_games`는 인자 묶음별로 세션 캐시(30분)를 먼저 확인한다. 적중하면 호출하지 않고 `tool_cache_hit` |
| 재시도 | `TIMEOUT`, `RATE_LIMITED`는 Tool의 HTTP 계층이 규칙으로 1회 재시도한다. Agent는 같은 호출을 반복하지 않는다 |
| 실패 | 실패 사유를 `errors`에 남기고 다음 단계로 진행한다. 한 게임의 조회 실패는 그 항목만 제외한다 |
| 치명적 실패 | `MISSING_API_KEY`, `AUTH_FAILED`는 `fatal`에 기록하고 남은 단계를 건너뛴다 (재시도해도 결과가 같음) |

| 입력 | 채우는 값 |
|---|---|
| `get_game_details.steam_appids` | `search_games.items` 중 `status = OK`이고 `max_players ≥ party_size`인 항목의 `steam_appid` (인원 미달 게임은 가격을 조회하지 않음) |
| `get_game_details.steam_appids` (대체 AppID) | 첫 AppID가 `NO_PRICE`이고 `alt_steam_appids`가 있는 항목의 다음 AppID. 같은 회차에서 1회만 |
| `get_game_details.steam_appids` (`fact_query`) | 이름 검색 결과 1건의 `steam_appid` |
| `get_deal_info.steam_appids` | 판단 통과 후보 상위 3개의 `steam_appid` |

---

## 7. 제약 판단 (F3008)

### 7.1 후보별 판단 순서

후보 하나는 아래 순서대로 확인하고, 처음 걸린 사유 하나로 제외한다.

| 순서 | 확인 | 계산식 | 근거 Tool | 제외 사유 코드 |
|---|---|---|---|---|
| 0 | 직전에 추천한 게임인가 (R9) | igdb_id가 `exclude_igdb_ids`에 없음 | 세션 Memory | `ALREADY_RECOMMENDED` |
| 1 | 인원 정보가 있는가 | `max_players`가 null이 아님 | `search_games` | `NO_PLAYER_INFO` |
| 2 | Steam 게임인가 | `steam_appid`가 있음 | `search_games` | `NO_STEAM_ID` |
| 3 | 인원 적합 | `max_players ≥ party_size`. `max_players`는 `coop` → `onlinecoopmax`, `multiplayer` → `onlinemax`. PC(6) 항목 우선, 없으면 플랫폼 미지정 항목(추정 표시), 콘솔 값은 쓰지 않음 | `search_games` | `NOT_ENOUGH_PLAYERS` |
| 4 | 가격을 확인했는가 | 항목 `status = OK` | `get_game_details` | `NO_PRICE`, `DETAILS_FAILED`(일시 오류) |
| 5 | 예산 적합 | `price_krw = is_free ? 0 : final_krw`, `total = price_krw × party_size`, `total ≤ budget_krw` (예산 없으면 생략) | `get_game_details` | `OVER_BUDGET` |

- 통과 후보는 IGDB 평점 수 순서(인기순)를 유지하고 상위 3개를 추천한다.
- 플레이 시간("2시간")은 판단에 쓰지 않는다. 한 판 길이를 주는 외부 API가 없으므로 값을 지어내지 않고, 계획의 시작·종료 시각으로만 쓴다.

### 7.2 역산 기준 (확인한 값에서 거꾸로 계산)

| 기준 | 계산 | 제시 문구 |
|---|---|---|
| 필요한 예산 | 인원 적합이고 가격을 아는 후보 중 `min(total)` | "예산을 ○원으로 올리면 ○○ 가능" |
| 1인 가격 상한 | `budget_krw ÷ party_size` (내림) | "1인 ○원 이하 게임이면 가능" |
| 가능한 인원 | 가격을 아는 후보마다 `n = min(max_players, ⌊budget ÷ price⌋)` (무료면 `max_players`), 그중 최대 `n` | "인원이 ○명 이하면 ○○ 가능" |

역산 기준은 통과 후보가 0개일 때 반드시 제시하고, 통과 후보가 있어도 제외 사유 요약과 함께 보여 줄 수 있다.

---

## 8. 재계획 (F3009, NF3004)

| 항목 | 내용 |
|---|---|
| 재계획 조건 | `collect` 단계가 끝났는데 통과 후보가 **0개**이고, 후보 Tool이 성공했거나 `NO_RESULT`로 실패했을 때 |
| 재계획하지 않는 경우 | 치명적 실패(`MISSING_API_KEY`, `AUTH_FAILED`) → 바로 안내 / 일시 오류(`TIMEOUT`, `UPSTREAM_ERROR`)로 후보를 못 받음 → 실패 안내 / `fact_query` / 되묻기 대상 |
| 상한 | `REPLAN_LIMIT = 3` (실행 설정). 회차마다 아래 변경을 하나만 적용 |
| 결과 재사용 | 이미 본 IGDB id는 `exclude_ids`로 제외하고, 가격은 AppID 캐시에서 꺼낸다. 판단은 새 후보와 이전 후보를 합쳐 다시 한다 |
| 계획 생성 | 재계획 회차의 계획은 LLM 없이 규칙으로 만든다 (`source = replan_rule`) |

| 회차 | 변경 | 적용 조건 | 적용할 수 없을 때 |
|---|---|---|---|
| 1차 | 다음 페이지 탐색 (`offset += limit`) | 항상 | – |
| 2차 | 게임 유형 완화 `coop` → `multiplayer` (인원 기준 `onlinemax`), `offset = 0` | `mode_strict = false` | 다음 페이지 탐색 |
| 3차 | 장르 조건 제거, `offset = 0` | 장르를 지정했고 `genre_strict = false` | 다음 페이지 탐색 |
| 상한 도달 | 멈추고 사유, 역산 기준, 조건 조정 제안으로 응답 | – | – |

- 각 회차는 `replan_started {round, change, reason}` 이벤트로 남겨 화면과 로그에서 재계획 지점을 구분한다 (F3019).
- 완화·제거로 사용자 조건과 다른 기준이 적용되면 응답의 판단 기준에 "협동 → 멀티플레이로 완화" 같이 밝힌다.

---

## 9. 최종 응답 (F3011)

### 9.1 응답 구조 (`Reply`)

| 필드 | 내용 |
|---|---|
| `kind` | `recommendation`, `fact`, `clarify`, `plan_saved`, `chitchat`, `notice`(범위 밖, 실패 안내) |
| `text` | 사용자에게 보여 줄 문장 |
| `recommendations[]` | 순위, 게임명, 이미지, 장르, 이용 연령, 최대 인원(기준·추정 여부), 1인 가격, 할인율, 총비용, 예산 대비, 할인 정보(최저가 스토어, 역대 최저가, 링크) 또는 "할인 정보 없음/조회 실패", 상점 링크 |
| `excluded[]` | 제외한 후보와 사유 코드·문구 (예: "최대 2명 < 참여 3명", "가격 정보 없음") |
| `criteria` | 판단 기준: 인원, 예산, 게임 유형(완화 여부), 장르, 날짜·시각, 적용한 기본값, 계산식 |
| `reverse_criteria[]` | 7.2절 역산 기준 |
| `evidence[]` | 근거 Tool 결과: Tool 이름, 출처, 조회 시각, 호출 수 |
| `notices[]` | 추정 표시, 재계획 이력, 가격 조회 시각, "USD는 참고용", Tool 실패 안내 |
| `fact` | 사실 조회 결과: 게임명, 출시 연도, 게임 모드, 협동·온라인 최대 인원, 인원 값을 얻은 플랫폼, 가격(가격 질문일 때) |
| `candidates[]` | 이름이 여러 게임과 맞을 때(`AMBIGUOUS`) 되묻기용 후보 이름 |
| `saved_plan`, `overlaps[]` | `plan_confirm` 저장 결과와 시간이 겹치는 계획 |

### 9.2 문장 생성

- `recommendation`, `fact`, `chitchat`은 LLM이 문장을 만든다. 입력은 위 응답 구조(JSON)에서 빈 값을 뺀 것뿐이고, "구조에 없는 수치·게임·사실을 쓰지 말고, 질문하지 않은 정보는 덧붙이지 마라"고 지시한다.
- **숫자 검사**: LLM 문장에 나온 숫자(10 초과, "27만", "9만 6천" 같은 단위 포함)가 응답 구조에 없으면 그 문장을 버리고 템플릿 문장을 쓴다. LLM 호출이 실패해도 템플릿 문장을 쓴다. 어느 쪽인지는 `llm_decision(summary)`의 `fallback`과 `reason`에 남긴다.
- `clarify`, `notice`, `plan_saved`는 템플릿 문장을 쓴다 (규칙으로 정할 수 있으므로 LLM을 부르지 않음).
- 이 도메인은 건강·금융처럼 판단이 위험한 도메인이 아니므로 면책 안내를 두지 않는다. 대신 가격은 조회 시점 기준이라는 안내를 항상 붙인다.

---

## 10. 대화 맥락 (Memory, F3010)

| 보관하는 것 | 내용 | 보관하지 않는 것 |
|---|---|---|
| 직전 조건 | 병합이 끝난 `conditions` | Tool 원본 응답 |
| 직전 추천 요약 | 순위, 게임명, igdb_id, steam_appid, 최대 인원, 1인 가격, 총비용, 조회 시각 (최대 3개) | 제외 후보 전체 목록 |
| 보여 준 게임 | 직전 추천과, "다른 게임으로"로 이미 제외한 게임의 igdb_id (`shown_igdb_ids`) | 게임 상세 정보 |
| 최근 대화 | 최근 6개 발화, 발화마다 300자까지 | API 키, 오류 상세 |
| 마지막 저장 계획 | `plan_id` | LLM 원문 응답 |

- `respond` 노드가 응답을 확정한 뒤 갱신하고, 세션 단위로 `app.db`의 `session_memory`에 저장한다.
- **세션 캐시는 Memory와 별개다.** AppID별 가격 요약, 인자별 검색 결과 요약을 30분 동안 메모리에 두고 재계획과 후속 요청에서 다시 쓴다. 대화 맥락에는 들어가지 않는다.

---

## 11. 실행 이벤트 (F3012)

### 11.1 공통 필드

```json
{
  "event_id": "uuid",
  "session_id": "s_6f1c...",
  "run_id": "r_91ab...",
  "seq": 7,
  "ts": "2026-11-19T14:05:00.123+09:00",
  "type": "tool_returned",
  "node": "execute",
  "payload": { }
}
```

- `seq`는 실행(run) 안에서 1부터 증가해 발생 순서를 보장한다.
- 발행자(메인 Agent)는 버스에 `publish`만 하고 누가 구독하는지 모른다. 구독자가 없어도 그대로 동작한다.

### 11.2 이벤트 종류

| type | 발행 노드 | payload |
|---|---|---|
| `run_started` | API | `user_message`(500자까지) |
| `node_entered` / `node_exited` | 각 노드 | `round`, (exited) `elapsed_ms`, `summary` |
| `llm_decision` | analyze, plan, respond | `kind`(`intent`, `plan`, `summary`), `decision`, `reason`, `model`, `elapsed_ms`, `fallback` |
| `conditions_extracted` | analyze | `conditions`, `dropped_fields`, `defaults_applied`, `changed_fields` |
| `clarification_requested` | analyze | `missing`, `question` |
| `plan_created` | plan | `round`, `source`, `steps`, `repairs` |
| `plan_validation_failed` | plan | `issues`, `llm_plan` |
| `tool_called` | execute | `step_id`, `tool`, `args`, `round`, `phase` |
| `tool_returned` | execute | `step_id`, `tool`, `ok`, `error_code`, `item_status_counts`, `estimated`, `elapsed_ms` |
| `tool_cache_hit` | execute | `step_id`, `tool`, `keys` |
| `tool_skipped` | execute | `step_id`, `tool`, `reason` |
| `judgement_made` | judge | `round`, `candidates`, `passed`, `excluded_by_reason`, `reverse_criteria`, `decision` |
| `replan_started` | judge | `round`, `change`, `reason`, `limit` |
| `replan_limit_reached` | judge | `rounds`, `reason` |
| `plan_saved` | respond | `plan_id`, `overlaps` |
| `run_finished` | API | `status`, `reply_kind`, `elapsed_ms`, `llm_calls`, `tool_calls`, `replan_count` |
| `error` | 어디서나 | `where`, `code`, `message`(정제된 문구) |
| `inspection_referenced` | plan | `run_id`(직전 실행), `verdict`, `warning_codes`, `action` (심화 F3020, 16.4절) |

- 의도 분석 단계의 `llm_decision`에는 분류한 의도와 그 이유를 함께 싣는다 (F3012).
- 이벤트에는 API 키, HTTP 헤더, 원본 응답을 넣지 않는다 (NF3001, NF3002).

---

## 12. 로깅 서브 Agent (F3013, F3014)

| 항목 | 내용 |
|---|---|
| 수집 | 서버 시작 시 이벤트 버스에 구독자로 등록한다. 이벤트를 받는 즉시 처리한다 (별도 비동기 처리 없음) |
| 저장 | `logs.db`의 `log_events`에 발생 순서대로 덧붙인다. 세션은 `session_id`로 구분한다. 저장 구조는 [4_API명세서.md](4_API명세서.md) 6절 |
| LLM | 사용하지 않는다. 원본 이벤트를 가공·요약하지 않고 그대로 남긴다 |
| 실패 격리 | 저장 예외는 로깅 Agent 안에서 잡고 서버 로그에만 남긴다. 버스도 구독자 예외를 잡으므로 대화는 정상 동작한다 |
| 분리 확인 | `LOGGING_AGENT_ENABLED=false`로 실행해도 메인 Agent가 정상 응답해야 한다 |
| 조회·삭제 | 세션 목록, 세션 상세(실행 순서), 세션 삭제만 제공한다. 수정 기능은 두지 않는다 |
| 화면 추적 | 대화 응답의 `trace`는 API 계층이 요청마다 붙이는 별도 구독자(추적 수집기)가 모은다. 로깅 Agent가 꺼져 있어도 화면 추적은 보인다 |
| 이상 징후 판단 (심화) | `run_finished`를 받으면 그 실행의 로그를 규칙으로 판정하고, 이상일 때만 LLM으로 진단한다 (16절) |

---

## 13. 실패 처리 요약 (NF3003)

| 상황 | 메인 Agent 동작 | 사용자 안내 |
|---|---|---|
| `MISSING_API_KEY` | 남은 단계 건너뜀, 재계획 안 함 | "IGDB 키가 설정되지 않았어요. .env를 확인해 주세요" (키 이름만 표시) |
| `AUTH_FAILED` | 위와 같음 | "외부 API 인증에 실패했어요" |
| `TIMEOUT`, `RATE_LIMITED`, `UPSTREAM_ERROR` (후보 Tool) | 재계획 안 함, 응답으로 이동 | "게임 목록을 가져오지 못했어요. 잠시 후 다시 시도해 주세요" |
| 같은 실패 (상세·보조 Tool) | 해당 항목만 제외하거나 보조 정보만 생략 | 항목별 "가격 조회 실패", "할인 정보 조회 실패" |
| `NO_RESULT` (후보 Tool) | 재계획 | 상한 도달 시 역산 기준 제시 |
| `AMBIGUOUS` (이름 검색) | 되묻기 | 후보 이름 목록 제시 |
| LLM 호출 실패 (분석) | 응답으로 이동 | "요청을 분석하지 못했어요" + 설정 안내 |
| LLM 호출 실패 (계획, 요약) | 기본 계획 / 템플릿 문장으로 대체 | 없음 (이벤트에 `fallback: true`) |
| 예상하지 못한 예외 | 노드 안에서 잡아 `error` 이벤트 발행 후 응답으로 이동 | 일반 오류 문구 (상세는 서버 로그에만, NF3002) |

---

## 14. 실행 설정 (`.env`)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `OPENAI_API_KEY`, `OPENAI_BASE_URL` | – | OpenAI 호환 API 키와 접속 주소 |
| `LLM_MODEL` | `gpt-4.1-mini` | LLM API에서 구조화 출력·Tool 호출 확인한 모델 (2026-11-19) |
| `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET` | – | Twitch 개발자 앱 |
| `CHEAPSHARK_USER_AGENT` | `GamePlayPlanner/0.1 (student project)` | CheapShark 필수 헤더 |
| `REPLAN_LIMIT` | 3 | 재계획 상한 |
| `WORKER_RETRY_LIMIT` | 1 | 심화 F3021 Worker 재시도 상한 |
| `TOOL_TIMEOUT_SEC` | 10 | 외부 API 요청 제한 시간 |
| `CACHE_TTL_SEC` | 1800 | 세션 캐시 유지 시간 |
| `LOGGING_AGENT_ENABLED` | true | 로깅 Agent 구독 여부 |
| `DATA_DIR` | `backend/data` | SQLite 파일 위치 |
| `CORS_ORIGINS` | `http://localhost:5500,http://127.0.0.1:5500` | 프론트엔드 주소 |
| `PLANNER_ENV_FILE` | 저장소 루트의 `.env` | 다른 설정 파일 지정 (키 누락 상태를 재현하는 검증에 사용) |
| `ANOMALY_REPLAN_THRESHOLD` | `REPLAN_LIMIT` 값 | 과도한 재계획으로 판정할 재계획 횟수 (심화 F3020) |
| `DIAGNOSIS_ASYNC` | true | 이상 실행의 LLM 진단을 백그라운드에서 처리 (심화 F3020) |

- 셸에 같은 이름의 환경변수가 있어도 `.env` 값을 우선한다 (`load_dotenv(override=True)`). 실제로 셸의 다른 `OPENAI_API_KEY` 때문에 API 키가 무시된 사례를 확인했다 (2026-11-19).

---

## 15. 심화 확장 지점

| 심화 | 이 설계에서 미리 준비한 것 |
|---|---|
| F3020 이상 징후 판단 | **구현함 (16절).** `plan_created.steps`와 `tool_called.step_id` 대조, `tool_called.args` 비교, `replan_started` 수로 판정한다 |
| F3021 Planner·Worker | 계획 단계 구조(`fixed_args`, `input_from`)를 Planner→Worker 작업 목록으로 그대로 쓴다. Worker의 LLM 판단 대상 실패 코드는 `NO_RESULT`, `INVALID_INPUT` |
| F3022 RAG | 로컬 서버 API 툴 `search_documents`를 레지스트리에 추가하면 계획 단계의 Tool 선택에 자동으로 포함된다 |
| F3023 캘린더 | `register_schedule(plan_id)`는 저장소에서 제목·시각을 읽는다. `get_schedule` 결과는 7.1절 판단에 "기존 일정과 겹침" 단계로 추가한다 |

---

## 16. 이상 징후 판단 (심화 F3020)

로깅 Agent가 실행 로그를 근거로 이상 징후를 판정하고, 이상으로 판정한 실행에만 LLM으로 원인을 진단한다.
코드: `backend/app/logging_agent/inspector.py`(판정), `diagnosis.py`(진단), `agent.py`(흐름), `data/inspections_repo.py`(저장).

### 16.1 흐름

```
메인 Agent ──run_finished──> 이벤트 버스 ──> 로깅 Agent
                                              ├─ 1) 이벤트 저장 (log_events)
                                              ├─ 2) 그 실행의 로그를 읽어 규칙 판정 → run_inspections   (LLM 없음, 응답 전에 끝남)
                                              └─ 3) 판정이 anomaly일 때만 LLM 진단 → run_diagnoses        (백그라운드 스레드)
다음 요청 ──> 메인 Agent(계획 수립)가 같은 세션의 직전 판정을 읽어 참조 ──> inspection_referenced 이벤트
```

### 16.2 판정 규칙 (LLM 없이 이벤트 대조와 횟수 세기)

| 규칙 | 경고 조건 | 근거 이벤트 | 판정 불가 조건 |
|---|---|---|---|
| `REPEATED_CALL` 같은 입력 반복 호출 | 같은 Tool이 같은 인자(정렬한 JSON)로 2회 이상 `tool_called` | `tool_called` | 실행 시작·종료(`run_started`, `run_finished`) 이벤트가 없어 호출 전체를 확인할 수 없을 때 |
| `EXCESSIVE_REPLAN` 과도한 재계획 | `replan_started`가 기준 횟수(`ANOMALY_REPLAN_THRESHOLD`, 기본값은 재계획 상한 3) 이상 | `replan_started` | 계획 단계에 들어갔는데 `plan_created`나 판단 단계 이벤트가 없을 때. 계획 단계가 없는 실행(인사, 되묻기)은 해당 없음(정상) |
| `UNPLANNED_TOOL` 계획에 없던 Tool 호출 | `tool_called`의 (단계 id, Tool)이 그 실행의 `plan_created.steps`에 없음 | `tool_called`, `plan_created` | Tool 호출은 있는데 `plan_created`가 없을 때 |

- 규칙마다 `ok` / `warning` / `indeterminate`와 설명, 근거 이벤트 번호(`evidence`)를 남긴다.
- 실행 판정: 경고가 하나라도 있으면 `anomaly`, 경고 없이 판정 불가가 있으면 `indeterminate`, 모두 `ok`면 `normal`. 근거가 없을 때 '이상 없음'으로 처리하지 않는다.
- 재계획 상한까지 간 실행(R2, R3)은 설계대로 멈췄더라도 `EXCESSIVE_REPLAN`으로 표시해 원인을 진단받는다. 조건이 데이터상 충족하기 어려운지, 재계획 규칙을 바꿔야 하는지 확인하기 위함이다.

### 16.3 원인 진단 (LLM)

| 항목 | 내용 |
|---|---|
| 호출 조건 | 판정이 `anomaly`인 실행만. `normal`, `indeterminate`에는 LLM을 부르지 않는다 |
| 입력 | 판정의 경고(규칙, 설명, 근거 이벤트 번호)와 실행 로그 요약(이벤트 한 줄 설명) |
| 출력 | 3문장 이내: ① 어느 쪽 문제인지(메인 Agent의 의도 분석·계획·Tool 호출·판단, Tool·외부 API, 사용자 조건) ② 근거 ③ 무엇을 고치면 되는지. 넘치면 3문장으로 자른다 |
| 저장 | `run_diagnoses`에 판정과 따로 저장한다. 진단은 판정과 경고 수를 바꾸지 않는다 |
| 실패 | LLM이 없거나 호출이 실패하면 `status = failed`와 사유를 남긴다. 판정과 실행 로그는 그대로 남는다 |
| 응답 지연 | 진단은 백그라운드 스레드(`DIAGNOSIS_ASYNC=true`)에서 처리해 대화 응답을 늦추지 않는다. 화면에서는 "진단 중"으로 보이다가 새로고침하면 나타난다 |

### 16.4 메인 Agent의 판정 참조

- 판정 결과는 `run_inspections`에 실행 단위로 저장되고, 메인 Agent는 `latest_for_session(session_id)`로 같은 세션의 직전 판정(판정, 경고 코드)을 읽는다.
- 계획 수립 단계는 직전 판정이 `normal`이 아니면 `inspection_referenced` 이벤트로 참조 사실을 남긴다.
- 직전 실행에 `REPEATED_CALL`이나 `UNPLANNED_TOOL` 경고가 있었다면, 이번 첫 계획은 LLM 대신 규칙 기본 계획으로 만든다 (`source = template(inspection)`). 실행이 계획과 어긋났던 세션에서 같은 일이 반복되지 않게 하기 위함이다.
- 대화 API 응답의 `inspection`에도 이번 실행의 판정을 담아 화면에 표시한다.

### 16.5 Agent별 LLM 호출 조건

| Agent | LLM을 호출하는 경우 | 호출하지 않는 경우 |
|---|---|---|
| 메인 Agent | 의도 분석, 첫 계획(직전 판정에 계획 불일치·반복 호출이 없을 때), 응답 문장 | 재계획 회차, 되묻기·범위 밖·계획 저장 문장, 판정 참조로 규칙 계획을 쓸 때 |
| 로깅 Agent | 이상으로 판정한 실행의 원인 진단 | 이벤트 수집·저장, 규칙 판정, 정상·판정 불가 실행 |

### 16.6 이 기능이 찾아낸 결함

대표 시나리오 R3를 판정하다가 과도한 재계획과 함께 같은 입력 반복 호출 경고가 나왔다. 확인해 보니 다음 페이지 탐색이 결과 0건으로 끝나면 다음 오프셋이 갱신되지 않아, 2·3차 재계획이 같은 입력으로 IGDB를 다시 부르고 있었다. 결과가 없어도 다음 오프셋을 한 페이지만큼 넘기도록 고쳤고(`execute.py`), 같은 입력을 다시 부르지 않는지 확인하는 테스트를 추가했다.
