# AI 게임 플레이 플래너 — 기획

---

## 2. 도메인 확정 (2026-11-19 확인)

**도메인**: 친구들과 함께 할 PC 게임을 고르고 플레이 일정을 계획하는 "게임 플레이 플래너".
"몇 명이서, 얼마 안에서, 언제" 같은 제약을 실제 게임 데이터와 원화 가격으로 비교해야 답할 수 있어 Tool 호출과 재계획이 의미를 가진다.

| 도메인 선택 조건 | 충족 근거 |
|---|---|
| ① 서로 다른 정보를 주는 외부 API 3종 이상, 키 발급과 호출 확인 | IGDB(게임 후보, 게임 모드, 최대 협동 인원), Steam Store(한국 원화 가격, 무료 여부, 장르), CheapShark(스토어별 할인가, 역대 최저가, 구매 링크). 세 API 모두 2026-11-19 코드로 호출 성공 → [기획검증_API호출결과.md](기획검증_API호출결과.md) |
| ② 출처와 이용 조건 기록 | 문서 끝 "외부 API 출처와 이용 조건" 표 (NF3007) |
| ③ Tool 결과를 제약과 비교해야 답할 수 있는 요청 3개 이상 | R1(인원·예산 한 번에 충족), R2(예산 초과로 재계획), R3(인원 12명으로 상한 도달). 인원은 IGDB 최대 인원과, 예산은 Steam 원화 가격 × 인원과 비교해야 답할 수 있다 (3.4절) |
| ③-1 재계획이 의미를 가지는가 | 후보가 예산이나 인원 때문에 모두 탈락하면 다음 페이지 탐색, 게임 유형 완화, 장르 제거로 다른 후보를 찾을 수 있다 (3.5절) |
| ④ 저장·조회·수정·삭제할 결과물 | 플레이 계획: 게임, 날짜, 시작·종료 시각, 인원, 1인 가격, 총비용 (3.7절) |
| ⑤ 판단이 위험한 도메인인가 | 아니다. 건강·금융 조언이 아닌 여가 활동 추천이므로 면책 안내는 두지 않는다. 다만 가격은 조회 시점 값이므로 응답과 계획에 조회 시각을 함께 표시한다 |

**LLM만으로 답하면 틀리는 점**: 게임별 최대 협동 인원을 기억에 의존해 틀리고, 오늘의 원화 가격과 할인 여부를 알 수 없다. 대표 요청별 내용은 3.6절 표의 마지막 열에 적었다.

---

## 0. 구현 범위 결정 (기획 검증 단계, 2026-11-19)

구현 범위를 정한 뒤에는 새 기능을 추가하지 않도록, 확장 범위까지 지금 정해 둔다.

| 구분 | 내용 | 이유 |
|---|---|---|
| 필수 범위 | 외부 API 3종(IGDB, Steam Store, CheapShark), 외부 API 툴 3개 | 최소 기준(API 3종 이상, 필수 Tool 3개)을 F3002·F3003·F3004에 하나씩 대응 |
| 확장 범위 | 보유 게임 반영 (`get_owned_games`, Steam Web API) | 필수 기능 F3001~F3019가 모두 동작한 뒤에만 구현. 인터페이스는 [부록 A](#부록-a-확장-범위--보유-게임-반영)에 미리 정의 |
| 제외 | 할인 게임 검색 Tool, IGDB 게임 상세 Tool | 재계획은 후보 Tool의 페이지·조건 변경으로 충분하고, 사실 조회는 후보 Tool의 이름 검색으로 처리 |

| 요구사항 | 외부 API | Tool |
|---|---|---|
| F3002 후보 조회 | IGDB | `search_games` |
| F3003 상세정보 조회 | Steam Store | `get_game_details` |
| F3004 보조 정보 검색 | CheapShark | `get_deal_info` |

---

## 3. 대표 사용자 요청과 제약 조건

### 3.1 서비스 범위 결정

| 항목 | 결정 | 이유 |
|---|---|---|
| 플랫폼 | PC(Steam)만 지원 | 가격 확인이 Steam Store 기준이므로 콘솔 요청은 범위 밖으로 안내 |
| 보유 게임 | 필수 범위에서는 반영하지 않음. 총비용은 "전원 구매 기준"으로 계산 | 확장 범위로 분리 (0절) |
| 통화 | 원화(KRW)로만 예산 판단 | Steam Store `cc=kr` 가격만 판단에 사용. CheapShark의 USD 값은 참고 표시만 함 |
| "2시간" 같은 플레이 시간 | 추천 판단에 쓰지 않고 계획의 시작·종료 시각으로만 사용 | 한 판 길이를 주는 외부 API가 없음. 임의로 판단하지 않음 (F3008) |
| 날짜 해석 | "오늘", "내일"은 요청을 받은 날짜 기준으로 변환 | 아래 예시는 요청일을 2026-11-18로 가정 |

### 3.2 요청 의도 분류

| 의도 | 설명 | 예시 | Tool 호출 |
|---|---|---|---|
| `plan_create` | 조건에 맞는 게임 추천과 플레이 계획 수립 | "나 포함 3명이서 4만 원 이내 협동 게임" | O |
| `fact_query` | 특정 게임의 사실 조회 | "Deep Rock Galactic 몇 명까지 돼?" | O |
| `plan_confirm` | 추천 결과 중 하나를 계획으로 확정·저장 | "2번으로 저녁 8시에 저장해 줘" | X (실행 흐름이 직접 저장) |
| `calendar_register` | 저장한 계획을 캘린더에 등록 (심화 F3023) | "그거 캘린더에 넣어 줘" | O (로컬 서버 API 툴) |
| `chitchat` | 인사, 사용법 질문, 범위 밖 요청 | "안녕", "어떻게 써?" | X |

### 3.3 조건 분류

| 구분 | 조건 | 추출 예 | 추출 실패 시 |
|---|---|---|---|
| 기준 조건 | 날짜 | "오늘" → 2026-11-18 | 추천은 진행하고, **저장 시점에 되묻기** |
| 기준 조건 | 시작 시각 / 플레이 시간 | "저녁 8시", "2시간" → 20:00–22:00 | 추천은 진행하고, **저장 시점에 되묻기** |
| 선호 조건 | 게임 유형 | "협동 위주" → `coop`, 완화 가능 / "협동만" → `coop`, 완화 불가 | 기본값 `coop`, 완화 가능 |
| 선호 조건 | 장르 | "슈팅", "생존" | 비워 둠 (장르 필터 없음) |
| 제약 조건 | 참여 인원 | 아래 인원 해석 규칙 | **Tool 호출 전에 되묻기** (계산의 기준값) |
| 제약 조건 | 총예산 | "총 4만 원" → 40000 / "1인 1만 원" → 10000 × 인원 | 예산 제약 없이 진행하고 가격만 표시 |
| 제약 조건 | 플랫폼 | "PC" | 기본값 PC, 콘솔이면 범위 밖 안내 |

**인원 해석 규칙** (인원은 판단의 기준값이므로 추정하지 않는다)

| 표현 | 해석 | 처리 |
|---|---|---|
| "나 포함 N명", "N명이서", "N명이 같이" | N명 | 그대로 사용 |
| "친구 N명이랑", "친구 N명과 나" | N + 1명 | 본인을 더함 |
| "친구 N명이서" | 본인 포함 여부가 불명확 | **되묻기**: "본인 포함 N명인가요, N+1명인가요?" |
| 인원 표현 없음 | – | **되묻기** (R6) |

### 3.4 제약 판단 계산식

| 판단 | 계산식 | 사용하는 Tool 결과 | 값이 없을 때 |
|---|---|---|---|
| 인원 적합 | `max_players ≥ 참여 인원`. `max_players`는 게임 유형에 따라 고름: `coop` → `onlinecoopmax`, `multiplayer` → `onlinemax` (`player_basis`에 기록). 플랫폼은 PC(6) 항목을 쓰고, PC 항목이 없으면 플랫폼 미지정 항목을 쓰되 추정으로 표시. 다른 플랫폼(콘솔) 값은 쓰지 않음 | `search_games` | `NO_PLAYER_INFO` → 판단하지 않고 제외, 사유 표시 |
| 1인 가격 | `price_krw = is_free ? 0 : price_overview.final / 100` | `get_game_details` | `NO_PRICE` → 판단하지 않고 제외, 사유 표시 |
| 총비용 | `total = price_krw × 참여 인원` (전원 구매 기준) | `get_game_details` | – |
| 예산 적합 | `total ≤ budget` | 위 계산 | 예산 미지정이면 판단 생략 |
| 역산 기준 (F3008) | 인원은 맞지만 예산이 초과된 후보 중 `min(total)` → "예산을 ○원으로 올리면 가능" / `budget ÷ 참여 인원` → "1인 ○원 이하 게임이면 가능" / 예산은 맞지만 인원이 부족한 후보 중 `max(max_players)` → "인원 ○명 이하면 가능" | 판단 단계에서 이미 확보한 값 | – |

### 3.5 재계획 규칙

| 항목 | 내용 |
|---|---|
| 재계획 조건 | 제약을 모두 충족하는 후보가 **0개**일 때만 |
| 재계획하지 않는 경우 | `MISSING_API_KEY`, `AUTH_FAILED`처럼 다시 해도 같은 결과인 실패 → 바로 안내 / 인원 미지정·`AMBIGUOUS` → 되묻기 |
| 상한 | **3회**. 회차마다 아래 표의 순서대로 한 가지 변경만 적용 |
| 결과 재사용 | 이미 본 IGDB 후보는 `exclude_ids`로 제외. 이미 조회한 상세정보(가격)는 AppID 기준 세션 캐시에서 꺼내 쓰고 다시 호출하지 않음 |

**회차별 변경 순서** (적용할 수 없는 단계는 "다음 페이지 탐색"으로 대체하며, 대체해도 재계획 1회로 센다)

| 회차 | 변경 | 적용 조건 | 적용할 수 없을 때 |
|---|---|---|---|
| 1차 | 같은 조건으로 다음 페이지 탐색 (`offset += 10`) | 항상 | – |
| 2차 | 게임 유형 완화 `coop` → `multiplayer` (인원 기준은 `onlinemax`) | 사용자가 "협동만"이라고 하지 않았을 때 | 다음 페이지 탐색 |
| 3차 | 장르 조건 제거 | 사용자가 장르를 지정했을 때 | 다음 페이지 탐색 |
| 상한 도달 | 멈추고 3.4절 역산 기준과 함께 조건 조정을 제안 | – | – |

### 3.6 대표 요청 (4.7 검증 항목 포함)

| ID | 요청 | 추출 조건 | 검증 유형 | Tool 호출 순서 | 기대 동작 | LLM만으로 답하면 틀리는 점 |
|---|---|---|---|---|---|---|
| R1 | "나 포함 3명이서 오늘 저녁 8시부터 2시간 PC로 게임하려고 해. 총예산 10만 원 이내, 협동 위주로." | 인원 3 / 2026-11-18 20:00–22:00 / 예산 100000 / coop(완화 가능) | **한 번에 충족** | search_games → get_game_details → (판단) → get_deal_info(상위 3개) | 추천마다 최대 인원, 1인 가격, 총비용, 할인 정보, 제외 사유 표시 | 2인 전용 게임을 추천하거나, 현재 원화 가격과 할인 여부를 모름 |
| R2 | "4명이서 내일 밤 9시에 협동 게임 할 건데 총 2만 원 안으로." | 인원 4 / 2026-11-19 21:00 / 예산 20000 / coop(완화 가능) | **재계획 발생** | 1회차 후보 전부 예산 초과 → 1차(다음 페이지) → 필요하면 2차(multiplayer 완화) | 재계획 지점이 로그와 화면에 구분되고, 이미 조회한 가격은 다시 부르지 않음 | 지금 할인 중인지, 1인 5천 원 이하인 게임이 무엇인지 알 수 없음 |
| R3 | "12명이서 PC 협동만, 총 1만 원." | 인원 12 / 예산 10000 / coop(완화 불가) | **상한 도달** | 1차(다음 페이지) → 2차(완화 불가 → 다음 페이지) → 3차(장르 없음 → 다음 페이지) → 상한 3회 도달 | 멈춘 뒤 "인원 ○명 이하면 후보 n개, 예산 ○원이면 가능" 제안 | 12인 협동 게임 존재 여부와 가격을 지어냄 |
| R4 | (CheapShark 응답이 실패하는 상태에서) R1과 같은 요청 | R1과 같음 | **Tool 하나 실패** | search_games → get_game_details → (판단) → get_deal_info가 `TIMEOUT` 또는 `UPSTREAM_ERROR` | 추천은 그대로 내고, 할인 정보만 "조회 실패"로 표시. 실패 사유가 로그에 남음 | 할인가와 역대 최저가를 지어내거나, 조회 실패를 숨김 |
| R5 | "안녕! 이거 어떻게 쓰는 거야?" | – | **Tool 불필요** | 없음 (계획 단계 생략) | 사용법 안내 | 해당 없음. Tool이 필요 없는 요청이므로 LLM 단독 응답이 정답 |
| R6 | "친구들이랑 싸게 게임하고 싶어." | 인원 없음 | **되묻기** | 없음 | Tool 호출 전에 인원을 되묻기 | 인원을 임의로 가정해 추천함 |
| R7 | (R1 직후) "같은 조건에서 예산만 6만 원으로." | 예산만 60000으로 갱신 | **Memory** | 가격 캐시 재사용, 판단만 다시 수행 (예산 초과로 후보가 0개면 재계획 규칙 적용) | 나머지 조건 유지, 추가 호출 최소화 | 이전 추천의 가격을 기억에 의존해 다시 계산하므로 실제 가격과 다를 수 있음 |
| R8 | "Deep Rock Galactic 몇 명까지 같이 할 수 있어?" | 게임명 | **사실 조회** | search_games(name) | IGDB 값으로 답하고, 값이 없으면 "확인 불가"라고 답함. 이름이 여러 게임과 맞으면 되묻기 | 인원을 기억에 의존해 틀릴 수 있음 |

> R1의 예산은 실제 가격 확인 결과(Deep Rock Galactic 1인 32,000원, 2026-11-19)에 맞춰 3인 구매가 가능한 10만 원으로 정했다. IGDB 확인 결과 PC 협동 인기작 50개 중 25개는 PC 기준 인원 정보가 없어 제외되므로, 1회차 후보 10개 중 판단 가능한 후보는 절반 정도로 본다. R1에서 3인 이상 후보가 6개(Red Dead Redemption 2, Borderlands 2, Stardew Valley 등) 남는 것을 확인했다. R2·R3의 실제 재계획 횟수는 Tool 구현 후 설계 시험에서 확인하고 값을 맞춘다.

### 3.7 저장할 결과물: 플레이 계획

| 필드 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `plan_id` | int | O | 자동 증가 |
| `session_id` | string | O | 계획을 만든 대화 세션 |
| `game_name` | string | O | 게임 이름 |
| `igdb_id` | int | – | IGDB 식별자 |
| `steam_appid` | int | O | Steam 식별자 (캘린더·스토어 링크용) |
| `play_date` | date | O | 플레이 날짜 |
| `start_time` | time | O | 시작 시각 |
| `end_time` | time | O | 종료 시각 |
| `participant_count` | int | O | 참여 인원 |
| `participants` | JSON | – | `[{name}]` 참여자 이름 (선택 입력) |
| `max_players` | int | – | 판단에 사용한 최대 인원 |
| `player_basis` | string | – | `onlinecoopmax` 또는 `onlinemax` |
| `price_per_person_krw` | int | O | 1인 가격 |
| `total_cost_krw` | int | O | 전원 구매 기준 총비용 |
| `budget_krw` | int | – | 요청 당시 예산 |
| `price_checked_at` | datetime | O | 가격 조회 시점 (가격 변동 대비) |
| `store_url` | string | – | Steam 상점 링크 |
| `memo` | string | – | 사용자 메모 |
| `created_at` / `updated_at` | datetime | O | 생성·수정 일시 |

**시간 중복 처리 (F3015)**: 저장할 때 같은 `play_date`에서 `[start_time, end_time)` 구간이 겹치는 계획을 찾는다. 겹치는 계획이 있어도 저장은 하고, 응답의 `overlaps` 배열로 함께 알린다.

**수정 가능 필드 (F3016)**: `play_date`, `start_time`, `end_time`, `participant_count`, `participants`, `memo`. 가격은 수정하지 않는다(조회 값이므로). 인원을 고치면 `total_cost_krw`를 다시 계산한다.

---

## 4. Tool 정의

### 4.1 Tool 목록

| Tool | 구분 | 출처 API | 요구사항 | 언제 쓰는가 (Agent에게 주는 설명) |
|---|---|---|---|---|
| `search_games` | 외부 API 툴 (필수) | IGDB | F3002 | 사용자가 할 게임을 정하지 않았고 인원·게임 유형 조건으로 후보를 찾아야 할 때. 또는 사용자가 특정 게임 이름을 대며 최대 인원·게임 모드를 물을 때 |
| `get_game_details` | 외부 API 툴 (필수) | Steam Store | F3003 | 후보 게임의 현재 원화 가격, 무료 여부, 할인율, 장르, 이용 연령을 확인해 예산과 비교해야 할 때 |
| `get_deal_info` | 외부 API 툴 (필수) | CheapShark | F3004 | 최종 추천 게임에 다른 스토어 할인가, 역대 최저가, 구매 링크를 함께 보여 줄 때 |
| `search_documents` | 로컬 서버 API 툴 (심화) | Vector DB | F3022 | 외부 API로 확인할 수 없는 게임 정보(공략, 특징 등)를 물었을 때 |
| `get_schedule` | 로컬 서버 API 툴 (심화) | 로컬 저장소 → Google Calendar | F3023 | 계획 시간대에 기존 일정이 있는지 판단해야 할 때 |
| `register_schedule` | 로컬 서버 API 툴 (심화) | 로컬 저장소 → Google Calendar | F3023 | 사용자가 저장된 계획을 캘린더에 등록해 달라고 할 때 |

**Tool로 두지 않는 작업** (모델의 판단이 필요 없으므로 실행 흐름이 직접 수행)
- 계획 저장·수정·삭제, 시간 중복 검사
- 총비용·예산 적합 계산, 역산 기준 계산
- 상세정보 캐시 조회

### 4.2 Tool 간 데이터 흐름

```
search_games ──items[].steam_appid──> get_game_details ──price_krw──┐
     │                                                              ├──> (판단: 인원·총비용·예산) ──상위 3개 steam_appid──> get_deal_info
     └──items[].max_players, player_basis──────────────────────────┘

[재계획] search_games(offset / game_mode / genres 변경, exclude_ids) ──새 steam_appid만──> get_game_details ──> (판단)
```

| 앞 Tool 출력 | 다음 Tool 입력 |
|---|---|
| `search_games.items[].steam_appid` (status가 `OK`인 항목만) | `get_game_details.steam_appids` |
| `search_games.items[].igdb_id` | 재계획 시 `search_games.exclude_ids` |
| 판단 결과 상위 후보 `steam_appid` | `get_deal_info.steam_appids` |

### 4.3 공통 응답 형식

모든 Tool은 예외를 밖으로 던지지 않고 아래 두 형태 중 하나로 반환한다.

```json
// 성공
{
  "ok": true,
  "data": { },
  "meta": {
    "source": "IGDB",
    "elapsed_ms": 412,
    "requested": { },
    "actual": { },
    "estimated": false
  }
}

// 실패
{
  "ok": false,
  "error": {
    "code": "NO_RESULT",
    "message": "조건에 맞는 게임이 없습니다.",
    "retryable": true
  },
  "meta": { "source": "IGDB", "elapsed_ms": 230 }
}
```

- `meta.requested` ≠ `meta.actual`이면 `estimated: true`로 표시한다 (F3002: 요청 기준과 실제 조회 기준이 다르면 밝힘). 예: 재계획으로 `coop`을 `multiplayer`로 완화해 조회한 경우, PC 항목 대신 플랫폼 미지정 항목의 인원 값을 쓴 경우(항목에 `player_platform: "unspecified"`).
- 여러 항목을 다루는 Tool은 Tool 전체가 성공해도 **항목별 상태**(`items[].status`)를 둔다. 일부 항목에 값이 없다고 Tool 전체를 실패로 만들지 않는다.

### 4.4 실패 코드

| 코드 | 수준 | 의미 | 발생 예 | `retryable` | 처리 |
|---|---|---|---|---|---|
| `MISSING_API_KEY` | Tool | 환경변수에 키가 없음 | `.env`에 `IGDB_CLIENT_ID` 없음 | false | 재계획하지 않고 설정 안내 표시 |
| `AUTH_FAILED` | Tool | 키나 토큰이 유효하지 않음 | 401/403, IGDB 토큰 만료 | false | IGDB는 토큰을 내부에서 1회 재발급 후에도 실패하면 안내 |
| `INVALID_INPUT` | Tool | 입력값 형식 오류 | 인원 0, `name`과 `min_players`를 함께 줌 | true | (심화) Worker가 인자 수정 판단 |
| `NO_RESULT` | Tool | 조회 결과 0건 | 조건에 맞는 게임 없음, 게임명 검색 실패 | true | 재계획 또는 (심화) 인자 수정 재시도 |
| `AMBIGUOUS` | Tool | 본편 중 이름이 정확히 같은 게임이 없고 비슷한 게임이 여러 개 | "Deep Rock" → Deep Rock Galactic, Rogue Core, Survivor | false | 후보 이름을 보여 주고 사용자에게 되묻기 (LLM에 넘기지 않음) |
| `RATE_LIMITED` | Tool | 호출 한도 초과 | 429 | true | 규칙으로 1회 대기 후 재시도, 이후 실패 처리 |
| `TIMEOUT` | Tool | 10초 초과 | 네트워크 지연 | true | 규칙으로 1회 재시도, 이후 실패 처리 |
| `UPSTREAM_ERROR` | Tool | 외부 서버 오류 | 5xx, 응답 파싱 실패, CheapShark User-Agent 거절(400) | false | 사유를 기록하고 다음 단계 진행 |
| `NO_PLAYER_INFO` | 항목 | 최대 인원 정보 없음 | `multiplayer_modes`에 PC 항목과 플랫폼 미지정 항목이 모두 없거나 값이 비어 있음 (예: GTA V는 PS3 항목에만 값이 있음) | – | 판단하지 않고 제외, 제외 사유 표시 |
| `NO_STEAM_ID` | 항목 | Steam에 없는 게임 | `external_games`에 `external_game_source = 1`(Steam) 항목 없음 (예: Dark Souls) | – | 가격 확인 불가 → 제외, 사유 표시 |
| `NO_PRICE` | 항목 | 한국 Steam 가격 없음 | `appdetails`가 `success: false`, 또는 `is_free: false`인데 `price_overview` 없음 | – | 판단하지 않고 제외, 사유 표시 |
| `NO_DEAL` | 항목 | CheapShark에 등록되지 않은 게임 | `games?steamAppID=` 결과가 `[]` | – | 보조 정보만 생략 (추천은 유지) |
| `NO_INDEX` | Tool | Vector DB 색인 없음 (심화) | 컬렉션 없음 | false | "아직 자료를 모으지 못했다"고 안내 |

> 세 API의 실패 코드 근거는 2026-11-19 실제 응답으로 확인했다 ([기획검증_API호출결과.md](기획검증_API호출결과.md)).

### 4.5 Tool별 입출력 스키마

#### ① `search_games` (IGDB, F3002)

조건 검색과 이름 검색 두 방식 중 하나로 호출한다. 둘을 함께 주면 `INVALID_INPUT`.

| 입력 | 타입 | 필수 | 기본값 | 설명 |
|---|---|---|---|---|
| `min_players` | int | 조건 검색 시 O | – | 참여 인원 (`max_players ≥ min_players`로 필터) |
| `name` | string | 이름 검색 시 O | – | 게임명 (사실 조회 R8) |
| `game_mode` | `"coop"` \| `"multiplayer"` | – | `"coop"` | IGDB game_modes (3: Co-operative / 2: Multiplayer). 인원 기준도 이에 따라 `onlinecoopmax` / `onlinemax` |
| `platform` | `"pc"` | – | `"pc"` | IGDB platform 6 |
| `genres` | string[] | – | `[]` | 장르 필터 |
| `exclude_ids` | int[] | – | `[]` | 이미 본 후보 제외 (재계획 시 사용) |
| `limit` | int | – | 10 | 최대 20 |
| `offset` | int | – | 0 | 재계획 "다음 페이지 탐색" 시 +10 |

**조회 기준의 기본값 (F3002)**: 이 도메인에서 후보 조회의 기준은 게임 유형과 플랫폼이다. 지정하지 않으면 `game_mode="coop"`, `platform="pc"`를 적용하고 `meta.actual`에 적용한 값을 남긴다.

출력 `data`
```json
{
  "items": [
    {
      "igdb_id": 26164,
      "name": "Deep Rock Galactic",
      "genres": ["Shooter", "Adventure"],
      "game_modes": ["Single player", "Multiplayer", "Co-operative"],
      "max_players": 4,
      "player_basis": "onlinecoopmax",
      "steam_appid": 548430,
      "rating": 87.5,
      "status": "OK"
    },
    {
      "igdb_id": 1234,
      "name": "Example Game",
      "max_players": null,
      "player_basis": "onlinecoopmax",
      "steam_appid": 111111,
      "status": "NO_PLAYER_INFO"
    }
  ],
  "next_offset": 10
}
```
> 위 값은 형식을 보여 주는 예시다. 정렬 기준은 평점 수(`total_rating_count`) 내림차순으로 인기 게임을 우선한다.

**실제 응답 확인으로 정한 내부 처리** (2026-11-19)
- **인원 필터는 서버와 코드에서 두 번 건다.** IGDB의 `multiplayer_modes.onlinecoopmax >= N` 조건은 어느 플랫폼 항목이든 맞으면 통과시킨다. 실제로 상위 10개 중 GTA V, Far Cry 3은 콘솔 항목 값으로 통과했다. 그래서 받은 뒤 3.4절 규칙으로 PC 기준 값을 다시 계산한다. 이렇게 걸러지는 항목이 있으므로 `limit`보다 넉넉히(20개) 받아 거른다.
- **본편만 찾는다.** `game_type = (0, 8, 9, 10)` (본편, 리메이크, 리마스터, 확장판)으로 거른다. 필터가 없으면 이름 검색에서 DLC·시즌 패스가 섞인다.
- **이름 검색**은 `game_type = 0`으로 거른 뒤 대소문자를 무시하고 이름이 정확히 같은 게임이 하나면 그 항목만 반환한다. 정확히 같은 게임이 없고 후보가 여러 개면 `AMBIGUOUS`로 후보 이름을 `error.message`에 담는다.
- **Steam AppID**는 `external_games`에서 `external_game_source = 1`인 항목의 `uid`를 쓴다. 구버전 필드 `category`는 응답에 없다. Steam 항목이 여러 개(예: Borderlands 2의 일반판과 GOTY판)면 첫 번째를 쓰고, 가격 조회가 `NO_PRICE`면 다음 AppID로 한 번 더 조회한다.

#### ② `get_game_details` (Steam Store, F3003)

| 입력 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `steam_appids` | int[] | O | 최대 10개. `cc=kr`, `l=korean`으로 조회 |

> 실제 확인 결과, 여러 AppID를 묶어 조회하려면 `filters=price_overview`가 필요하고 이때 무료 게임은 `data: []`로 와서 미판매와 구분하기 어렵다. 그래서 **AppID마다 단건 상세 조회**를 하고, 실행 흐름의 캐시로 중복 호출을 막는다. 단건 응답에는 `is_free`, `price_overview`, `genres`, `required_age`, `categories`가 모두 들어 있다.

출력 `data`
```json
{
  "items": [
    {
      "steam_appid": 548430,
      "name": "Deep Rock Galactic",
      "is_free": false,
      "currency": "KRW",
      "initial_krw": 32000,
      "final_krw": 32000,
      "discount_pct": 0,
      "genres": ["액션"],
      "required_age": 0,
      "has_online_coop": true,
      "store_url": "https://store.steampowered.com/app/548430",
      "status": "OK"
    },
    { "steam_appid": 730, "name": "Counter-Strike 2", "is_free": true, "final_krw": 0, "status": "OK" },
    { "steam_appid": 1, "status": "NO_PRICE" }
  ],
  "checked_at": "2026-11-19T12:30:50+09:00"
}
```
> `has_online_coop`은 Steam 카테고리 38(온라인 협동) 포함 여부다. 인원 판단에는 쓰지 않고 IGDB 값과 함께 참고 표시만 한다. `genres`는 응답의 한국어 장르명을 그대로 쓴다.

#### ③ `get_deal_info` (CheapShark, F3004)

| 입력 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `steam_appids` | int[] | O | 최종 추천 후보 (최대 3개) |

> 내부 호출 순서: `games?steamAppID=`로 CheapShark `gameID`를 찾고, `games?ids=`로 여러 게임의 할인 목록과 역대 최저가를 한 번에 받는다. 스토어 이름은 `stores` 응답을 서버 시작 시 한 번 받아 둔다. 모든 요청에 서비스 이름을 담은 User-Agent를 보낸다 (일반 User-Agent는 400 거절).

출력 `data`
```json
{
  "items": [
    {
      "steam_appid": 548430,
      "title": "Deep Rock Galactic",
      "cheapest_now_usd": 28.49,
      "cheapest_store": "Gamesplanet",
      "cheapest_ever_usd": 8.10,
      "cheapest_ever_date": "2026-10-02",
      "deal_url": "https://www.cheapshark.com/redirect?dealID=...",
      "status": "OK"
    },
    { "steam_appid": 111111, "status": "NO_DEAL" }
  ]
}
```
> USD 값은 "참고: 역대 최저가 $8.10"처럼 표시만 하고 예산 판단에는 쓰지 않는다. `deal_url`은 사용자가 확인할 링크다 (F3004). 스토어 이름은 `stores` 응답으로 변환한다.

#### ④ `search_documents` (로컬 서버 API, 심화 F3022)

| 입력 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `query` | string | O | 검색 질의 |
| `top_k` | int | – | 기본값 3 |

출력 `data`: `{ "chunks": [{ "text", "source_title", "source_url", "score" }] }` / 색인이 없으면 `NO_INDEX`

> Vector DB가 게임 도메인이 아니면 게임 문서를 새로 색인해야 한다. 심화 기능 선택 시 확인한다.

#### ⑤ `get_schedule` / ⑥ `register_schedule` (로컬 서버 API, 심화 F3023)

| Tool | 입력 | 출력 `data` |
|---|---|---|
| `get_schedule` | `date` (date) | `{ "events": [{ "title", "start", "end" }] }` |
| `register_schedule` | `plan_id` (int)만 받음. 제목과 시각은 서버가 저장소에서 읽음 | `{ "event_id", "calendar": "local" \| "google" }` |

---

## 외부 API 출처와 이용 조건 (NF3007)

| API | 범위 | 인증 | 호출 한도 | 약관상 주의 | 문서 |
|---|---|---|---|---|---|
| IGDB | 필수 | Twitch Client ID + App Access Token (2단계 인증을 켠 Twitch 계정 필요) | 초당 4회 | 비상업적 이용 무료, Twitch 개발자 약관 준수 | https://api-docs.igdb.com |
| Steam Store (appdetails) | 필수 | 없음 | 약 5분당 200회 (비공식) | 공식 문서가 없는 비공식 엔드포인트 | https://store.steampowered.com/api/appdetails |
| CheapShark | 필수 | 없음. 단, 서비스를 식별하는 User-Agent 필수 | 명시된 한도 없음, 과다 호출 시 429 | 출처 표기 권장, 과도한 호출 자제 | https://apidocs.cheapshark.com |
| Steam Web API | 확장 | API 키 (5달러 이상 결제 이력이 있는 계정) | 하루 100,000회 | Steam Web API 이용약관, 비공개 프로필은 조회 불가 | https://steamcommunity.com/dev |

> 호출 한도는 각 공식 문서에서 다시 확인해 갱신한다. CheapShark User-Agent 요구는 2026-11-19 실제 호출에서 확인했다.

---

## 부록 A. 확장 범위 — 보유 게임 반영

필수 기능 F3001~F3019가 모두 동작한 뒤에만 구현한다. 필수 Tool 3개의 입출력은 바꾸지 않고 Tool 하나와 판단식만 더한다.

| 항목 | 내용 |
|---|---|
| Tool | `get_owned_games` (외부 API 툴, Steam Web API `IPlayerService/GetOwnedGames`) |
| 언제 쓰는가 | 참여자의 보유 게임을 반영해 총비용을 줄여 계산해야 할 때 (Steam ID가 설정된 참여자만) |
| 입력 | `steam_id` (SteamID64, 17자리, `7656119`로 시작), `participant_name` |
| 출력 `data` | `{ "participant_name", "steam_id", "game_count", "owned_appids": [] }` |
| 호출 옵션 | `include_played_free_games=1` |
| 추가 실패 코드 | `PRIVATE_PROFILE`: `response`가 빈 객체 → 해당 참여자는 보유 미확인, 구매 기준으로 계산 |
| 바뀌는 판단식 | `total = Σ(참여자별: 보유 ? 0 : price_krw)`, 보유 미확인 참여자가 있으면 "최대 비용"으로 표시 |
| 추가 저장 필드 | `participants[].steam_id`, `participants[].owned` (true/false/null), `cost_is_upper_bound` |
| 추가 화면 | 대화 화면의 "참여자 설정" (이름 + SteamID64) |
| 추가 대표 요청 | "이미 가진 게임은 제외 안 해도 돼" (보유자 비용 0 반영), 비공개 프로필 참여자 포함 요청 |
