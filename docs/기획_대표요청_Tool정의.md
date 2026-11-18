# AI 게임 플레이 플래너 — 기획

---

## 3. 대표 사용자 요청과 제약 조건

### 3.1 서비스 범위 결정

| 항목 | 결정 | 이유 |
|---|---|---|
| 플랫폼 | PC(Steam)만 지원 | 보유·가격 확인이 Steam API 기준이므로 콘솔 요청은 범위 밖으로 안내 |
| 참여자 Steam ID | 대화 화면의 "참여자 설정"에서 선택 입력 (이름 + SteamID64) | 대화 중에 17자리 ID를 받는 것은 비현실적. 미입력 시 보유 확인을 생략하고 "전원 구매 기준 최대 비용"으로 계산 |
| 통화 | 원화(KRW)로만 예산 판단 | Steam Store `cc=kr` 가격만 판단에 사용. CheapShark의 USD 값은 참고 표시만 함 |
| "2시간" 같은 플레이 시간 | 추천 판단에 쓰지 않고 계획의 시작·종료 시각으로만 사용 | 한 판 길이를 주는 외부 API가 없음. 임의로 판단하지 않음 (F3008) |

### 3.2 요청 의도 분류

| 의도 | 설명 | 예시 | Tool 호출 |
|---|---|---|---|
| `plan_create` | 조건에 맞는 게임 추천과 플레이 계획 수립 | "3명이서 4만 원 이내 협동 게임" | O |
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
| 선호 조건 | 보유 게임 포함 여부 | "가진 거 제외 안 해도 돼" → `include_owned=true` | 기본값 `true` |
| 제약 조건 | 참여 인원 | "친구 3명이서" → 3 ("나 포함 4명" 등 표현 주의) | **Tool 호출 전에 되묻기** (계산의 기준값) |
| 제약 조건 | 총예산 | "총 4만 원" → 40000 / "1인 1만 원" → 1인 기준으로 환산 | 예산 제약 없이 진행하고 가격만 표시 |
| 제약 조건 | 플랫폼 | "PC" | 기본값 PC, 콘솔이면 범위 밖 안내 |

> "친구 3명이서"가 본인 포함 3명인지 4명인지 모호하면 되묻는다. 인원이 판단의 기준값이므로 추정하지 않는다.

### 3.4 제약 판단 계산식

| 판단 | 계산식 | 사용하는 Tool 결과 | 값이 없을 때 |
|---|---|---|---|
| 인원 적합 | `max_coop_players ≥ 참여 인원` (`max_coop_players` = PC 기준 `onlinecoopmax`) | `search_coop_games`, `get_game_info` | `NO_PLAYER_INFO` → 판단하지 않고 제외, 사유 표시 |
| 1인 가격 | `price_krw = is_free ? 0 : price_overview.final / 100` | `get_steam_prices` | `NO_PRICE` → 판단하지 않고 제외, 사유 표시 |
| 총비용 | `total = Σ(참여자별: 보유 ? 0 : price_krw)` (보유 미확인 참여자는 미보유로 계산하고 "최대 비용"으로 표시) | `get_owned_games`, `get_steam_prices` | – |
| 예산 적합 | `total ≤ budget` | 위 계산 | 예산 미지정이면 판단 생략 |
| 역산 기준 (F3008) | 인원은 맞지만 예산이 초과된 후보 중 `min(total)` → "예산을 ○원으로 올리면 가능" / `budget ÷ 미보유 인원` → "1인 ○원 이하 게임이면 가능" | 판단 단계에서 이미 확보한 값 | – |

### 3.5 재계획 규칙

| 항목 | 내용 |
|---|---|
| 재계획 조건 | 제약을 모두 충족하는 후보가 **0개**일 때만 |
| 재계획하지 않는 경우 | `MISSING_API_KEY`, `AUTH_FAILED`처럼 다시 해도 같은 결과인 실패 → 바로 안내 / 인원 미지정 → 되묻기 |
| 1차 재계획 | 같은 조건으로 다음 후보 페이지 탐색 (`offset += 10`) |
| 2차 재계획 | 저가 후보로 보충: CheapShark에서 Steam 할인 중인 게임을 찾고, IGDB로 인원 확인 |
| 3차 재계획 | 게임 유형 완화: `coop` → `multiplayer` (사용자가 "협동만"이라고 했으면 생략) |
| 상한 | 3회. 도달하면 역산 기준과 함께 조건 조정을 제안 |
| 결과 재사용 | 보유 게임(세션 캐시)과 이미 조회한 가격·인원 정보는 다시 호출하지 않음 |

### 3.6 대표 요청 (4.7 검증 항목 포함)

| ID | 요청 | 추출 조건 | 검증 유형 | Tool 호출 순서 | 기대 동작 | LLM만으로 답하면 틀리는 점 |
|---|---|---|---|---|---|---|
| R1 | "친구 3명이서 오늘 저녁 8시부터 2시간 PC로 게임하려고 해. 총예산 4만 원 이내, 협동 위주로. 이미 가진 게임은 제외 안 해도 돼." | 인원 3 / 2026-11-18 20:00–22:00 / 예산 40000 / coop(완화 가능) / include_owned | **한 번에 충족** | search_coop_games → get_owned_games ×3 → get_steam_prices → (판단) → get_deal_info(상위 3개) | 추천마다 최대 인원, 1인 가격, 보유자를 뺀 총비용, 제외 사유 표시 | 2인 전용 게임을 추천하거나, 현재 가격·할인 여부·보유 여부를 모름 |
| R2 | "4명이서 내일 밤 9시에 협동 게임 할 건데 총 2만 원 안으로." | 인원 4 / 2026-11-19 21:00 / 예산 20000 / coop | **재계획 발생** | 1회차 후보 전부 예산 초과 → 1차(다음 페이지) → 2차(search_discounted_games → get_game_info → get_steam_prices) | 재계획 지점이 로그와 화면에 구분되고, 이미 조회한 결과는 다시 부르지 않음 | 지금 할인 중인 게임을 알 수 없음 |
| R3 | "12명이서 PC 협동만, 총 1만 원." | 인원 12 / 예산 10000 / coop(완화 불가) | **상한 도달** | 1차 → 2차 → (3차는 완화 불가라 다음 페이지로 대체) → 상한 3회 도달 | 멈춘 뒤 "인원 ○명 이하면 후보 n개, 예산 ○원이면 가능" 제안 | 12인 협동 게임 존재 여부와 가격을 지어냄 |
| R4 | (참여자 중 1명의 Steam 프로필이 비공개인 상태에서) R1과 같은 요청 | R1과 같음 | **Tool 하나 실패** | get_owned_games 1건이 `PRIVATE_PROFILE` → 나머지 진행 | 해당 참여자는 "보유 미확인 → 구매 기준"으로 계산하고 최대 비용임을 표시 | – |
| R5 | "안녕! 이거 어떻게 쓰는 거야?" | – | **Tool 불필요** | 없음 (계획 단계 생략) | 사용법 안내 | – |
| R6 | "친구들이랑 싸게 게임하고 싶어." | 인원 없음 | **되묻기** | 없음 | Tool 호출 전에 인원을 되묻기 | – |
| R7 | (R1 직후) "같은 조건에서 예산만 6만 원으로." | 예산만 60000으로 갱신 | **Memory** | 보유·가격 캐시 재사용, 판단만 다시 수행 | 나머지 조건 유지, 추가 호출 최소화 | – |
| R8 | "Deep Rock Galactic 몇 명까지 같이 할 수 있어?" | 게임명 | **사실 조회** | get_game_info(name) | IGDB 값으로 답하고, 값이 없으면 "확인 불가"라고 답함 | 인원을 기억에 의존해 틀릴 수 있음 |

> R3는 실시간 데이터에 따라 실제로 후보가 나올 수도 있다. 기획 검증 때 실제 응답을 확인하고 인원·예산 값을 조정한다.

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
| `participants` | JSON | O | `[{name, steam_id?, owned: true/false/null}]` |
| `max_coop_players` | int | – | 판단에 사용한 최대 인원 |
| `price_per_person_krw` | int | O | 1인 가격 |
| `total_cost_krw` | int | O | 보유자를 뺀 총비용 |
| `cost_is_upper_bound` | bool | O | 보유 미확인 참여자가 있으면 true |
| `budget_krw` | int | – | 요청 당시 예산 |
| `price_checked_at` | datetime | O | 가격 조회 시점 (가격 변동 대비) |
| `store_url` | string | – | Steam 상점 링크 |
| `memo` | string | – | 사용자 메모 |
| `created_at` / `updated_at` | datetime | O | 생성·수정 일시 |

**시간 중복 처리 (F3015)**: 저장할 때 같은 `play_date`에서 `[start_time, end_time)` 구간이 겹치는 계획을 찾는다. 겹치는 계획이 있어도 저장은 하고, 응답의 `overlaps` 배열로 함께 알린다.

**수정 가능 필드 (F3016)**: `play_date`, `start_time`, `end_time`, `participants`, `memo`. 가격은 수정하지 않는다(조회 값이므로).

---

## 4. Tool 정의

### 4.1 Tool 목록

| Tool | 구분 | 출처 API | 요구사항 | 언제 쓰는가 (Agent에게 주는 설명) |
|---|---|---|---|---|
| `search_coop_games` | 외부 API 툴 | IGDB | F3002 | 사용자가 할 게임을 정하지 않았고 인원·플랫폼·게임 유형 조건으로 후보를 찾아야 할 때 |
| `search_discounted_games` | 외부 API 툴 | CheapShark | F3002 (보충) | 예산 때문에 후보가 모두 탈락해 지금 할인 중인 저가 게임으로 후보를 보충해야 할 때 |
| `get_game_info` | 외부 API 툴 | IGDB | F3003 | 특정 게임(이름 또는 Steam AppID)의 최대 인원·게임 모드를 확인해야 할 때 |
| `get_owned_games` | 외부 API 툴 | Steam Web API | F3003 | 참여자의 보유 게임을 반영해 총비용을 계산해야 할 때 (Steam ID가 설정된 참여자만) |
| `get_steam_prices` | 외부 API 툴 | Steam Store | F3003 | 후보 게임의 현재 원화 가격과 할인율을 확인해 예산과 비교해야 할 때 |
| `get_deal_info` | 외부 API 툴 | CheapShark | F3004 | 최종 추천 게임에 다른 스토어 할인가, 역대 최저가, 구매 링크를 함께 보여 줄 때 |
| `search_documents` | 로컬 서버 API 툴 (심화) | Vector DB | F3022 | 외부 API로 확인할 수 없는 게임 정보(공략, 특징 등)를 물었을 때 |
| `get_schedule` | 로컬 서버 API 툴 (심화) | 로컬 저장소 → Google Calendar | F3023 | 계획 시간대에 기존 일정이 있는지 판단해야 할 때 |
| `register_schedule` | 로컬 서버 API 툴 (심화) | 로컬 저장소 → Google Calendar | F3023 | 사용자가 저장된 계획을 캘린더에 등록해 달라고 할 때 |

**Tool로 두지 않는 작업** (모델의 판단이 필요 없으므로 실행 흐름이 직접 수행)
- 계획 저장·수정·삭제, 시간 중복 검사
- 총비용·예산 적합 계산, 역산 기준 계산
- 보유 게임·가격 캐시 조회

### 4.2 Tool 간 데이터 흐름

```
search_coop_games ──steam_appid──┬──> get_steam_prices ──price_krw──┐
        │                        │                                  ├──> (판단: 인원·총비용·예산) ──상위 3개 steam_appid──> get_deal_info
        └─max_coop_players───────┼──────────────────────────────────┤
get_owned_games ──owned_appids───┘──────────────────────────────────┘

[2차 재계획] search_discounted_games ──steam_appid──> get_game_info(steam_appids) ──> get_steam_prices ──> (판단)
```

| 앞 Tool 출력 | 다음 Tool 입력 |
|---|---|
| `search_coop_games.items[].steam_appid` | `get_steam_prices.steam_appids`, `get_deal_info.steam_appids` |
| `search_discounted_games.items[].steam_appid` | `get_game_info.steam_appids` → `get_steam_prices.steam_appids` |
| `get_owned_games.owned_appids` | 판단 단계의 총비용 계산 |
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

- `meta.requested` ≠ `meta.actual`이면 `estimated: true`로 표시한다 (F3002: 요청 기준과 실제 조회 기준이 다르면 밝힘). 예: 1인 예산을 USD로 근사해 CheapShark 탐색 필터로 쓴 경우.
- 여러 항목을 다루는 Tool은 Tool 전체가 성공해도 **항목별 상태**(`items[].status`)를 둔다. 일부 항목에 값이 없다고 Tool 전체를 실패로 만들지 않는다.

### 4.4 실패 코드

| 코드 | 수준 | 의미 | 발생 예 | `retryable` | 처리 |
|---|---|---|---|---|---|
| `MISSING_API_KEY` | Tool | 환경변수에 키가 없음 | `.env`에 `IGDB_CLIENT_ID` 없음 | false | 재계획하지 않고 설정 안내 표시 |
| `AUTH_FAILED` | Tool | 키나 토큰이 유효하지 않음 | 401/403, IGDB 토큰 만료 | false | IGDB는 토큰을 내부에서 1회 재발급 후에도 실패하면 안내 |
| `INVALID_INPUT` | Tool | 입력값 형식 오류 | Steam ID가 17자리가 아님, 인원 0 | true | (심화) Worker가 인자 수정 판단 |
| `NO_RESULT` | Tool | 조회 결과 0건 | 조건에 맞는 게임 없음, 게임명 검색 실패 | true | 재계획 또는 (심화) 인자 수정 재시도 |
| `RATE_LIMITED` | Tool | 호출 한도 초과 | 429 | true | 규칙으로 1회 대기 후 재시도, 이후 실패 처리 |
| `TIMEOUT` | Tool | 10초 초과 | 네트워크 지연 | true | 규칙으로 1회 재시도, 이후 실패 처리 |
| `UPSTREAM_ERROR` | Tool | 외부 서버 오류 | 5xx, 응답 파싱 실패 | false | 사유를 기록하고 다음 단계 진행 |
| `PRIVATE_PROFILE` | Tool | Steam 프로필의 게임 정보가 비공개 | `GetOwnedGames`가 빈 `response` 반환 | false | 해당 참여자는 보유 미확인 → 구매 기준으로 계산 |
| `NO_PLAYER_INFO` | 항목 | 최대 협동 인원 정보 없음 | IGDB `multiplayer_modes` 비어 있음 | – | 판단하지 않고 제외, 제외 사유 표시 |
| `NO_STEAM_ID` | 항목 | Steam에 없는 게임 | IGDB `external_games`에 Steam 항목 없음 | – | 가격·보유 확인 불가 → 제외, 사유 표시 |
| `NO_PRICE` | 항목 | 한국 Steam 가격 없음 | `appdetails`의 `success: false` | – | 판단하지 않고 제외, 사유 표시 |
| `NO_DEAL` | 항목 | CheapShark에 등록되지 않은 게임 | 결과가 빈 배열 | – | 보조 정보만 생략 (추천은 유지) |
| `NO_INDEX` | Tool | Vector DB 색인 없음 (심화) | 컬렉션 없음 | false | "아직 자료를 모으지 못했다"고 안내 |

> 2.7 기획 검증에서 실제 응답을 확인하고 이 표를 고친다. 특히 ① 비공개 프로필일 때 `GetOwnedGames` 응답, ② 무료 게임과 판매하지 않는 게임의 `appdetails` 응답 차이, ③ 여러 AppID를 묶은 `appdetails` 조회가 가능한지 확인한다.

### 4.5 Tool별 입출력 스키마

#### ① `search_coop_games` (IGDB, F3002)

| 입력 | 타입 | 필수 | 기본값 | 설명 |
|---|---|---|---|---|
| `min_players` | int | O | – | 참여 인원 (`onlinecoopmax ≥ min_players`로 필터) |
| `game_mode` | `"coop"` \| `"multiplayer"` | – | `"coop"` | IGDB game_modes (3: Co-operative / 2: Multiplayer) |
| `platform` | `"pc"` | – | `"pc"` | IGDB platform 6 |
| `genres` | string[] | – | `[]` | 장르 필터 |
| `exclude_ids` | int[] | – | `[]` | 이미 본 후보 제외 (재계획 시 사용) |
| `limit` | int | – | 10 | 최대 20 |
| `offset` | int | – | 0 | 1차 재계획 시 +10 |

출력 `data`
```json
{
  "items": [
    {
      "igdb_id": 26164,
      "name": "Deep Rock Galactic",
      "genres": ["Shooter", "Adventure"],
      "game_modes": ["Single player", "Multiplayer", "Co-operative"],
      "max_coop_players": 4,
      "steam_appid": 548430,
      "rating": 87.5,
      "status": "OK"
    },
    {
      "igdb_id": 1234,
      "name": "Example Game",
      "max_coop_players": null,
      "steam_appid": 111111,
      "status": "NO_PLAYER_INFO"
    }
  ],
  "next_offset": 10
}
```
> 위 값은 형식을 보여 주는 예시다. 정렬 기준은 평점 수(`total_rating_count`) 내림차순으로 인기 게임을 우선한다.

#### ② `search_discounted_games` (CheapShark, F3002 보충)

| 입력 | 타입 | 필수 | 기본값 | 설명 |
|---|---|---|---|---|
| `max_price_usd` | number | – | 15 | 탐색용 상한 (판단에는 쓰지 않음) |
| `on_sale_only` | bool | – | true | 할인 중인 게임만 |
| `limit` | int | – | 20 | |
| `exclude_steam_appids` | int[] | – | `[]` | 이미 본 후보 제외 |

출력 `data`
```json
{
  "items": [
    { "title": "Example Game", "steam_appid": 548430, "sale_price_usd": 9.89, "normal_price_usd": 29.99, "savings_pct": 67 }
  ]
}
```
> 가격이 USD이므로 `meta.estimated: true`로 표시한다. 최종 예산 판단은 반드시 `get_steam_prices`의 원화 가격으로 한다.

#### ③ `get_game_info` (IGDB, F3003)

| 입력 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `steam_appids` | int[] | 둘 중 하나 | Steam AppID로 조회 (2차 재계획) |
| `name` | string | 둘 중 하나 | 게임명으로 조회 (사실 조회 R8) |

출력 `data`
```json
{
  "items": [
    {
      "igdb_id": 26164,
      "name": "Deep Rock Galactic",
      "steam_appid": 548430,
      "game_modes": ["Co-operative", "Multiplayer"],
      "max_coop_players": 4,
      "offline_coop": false,
      "age_rating": "PEGI 12",
      "status": "OK"
    }
  ]
}
```

#### ④ `get_owned_games` (Steam Web API, F3003)

| 입력 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `steam_id` | string | O | SteamID64 (17자리, `7656119`로 시작) |
| `participant_name` | string | O | 로그·응답 표시용 |

출력 `data`
```json
{
  "participant_name": "민수",
  "steam_id": "7656119XXXXXXXXXX",
  "game_count": 152,
  "owned_appids": [548430, 892970, 105600]
}
```
> 실행 흐름이 참여자 수만큼 호출하고, 결과를 세션 캐시에 둔다. 재계획 시 다시 호출하지 않는다.

#### ⑤ `get_steam_prices` (Steam Store, F3003)

| 입력 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `steam_appids` | int[] | O | 최대 20개, `cc=kr`로 조회 |

출력 `data`
```json
{
  "items": [
    {
      "steam_appid": 548430,
      "is_free": false,
      "currency": "KRW",
      "initial_krw": 31000,
      "final_krw": 10230,
      "discount_pct": 67,
      "store_url": "https://store.steampowered.com/app/548430",
      "status": "OK"
    },
    { "steam_appid": 111111, "status": "NO_PRICE" }
  ],
  "checked_at": "2026-11-18T14:05:00+09:00"
}
```

#### ⑥ `get_deal_info` (CheapShark, F3004)

| 입력 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `steam_appids` | int[] | O | 최종 추천 후보 (최대 3개) |

출력 `data`
```json
{
  "items": [
    {
      "steam_appid": 548430,
      "title": "Deep Rock Galactic",
      "cheapest_now_usd": 9.89,
      "cheapest_store": "Steam",
      "cheapest_ever_usd": 7.49,
      "cheapest_ever_date": "2025-11-27",
      "deal_url": "https://www.cheapshark.com/redirect?dealID=...",
      "status": "OK"
    },
    { "steam_appid": 111111, "status": "NO_DEAL" }
  ]
}
```
> USD 값은 "참고: 역대 최저가 $7.49"처럼 표시만 하고 예산 판단에는 쓰지 않는다. `deal_url`은 사용자가 확인할 링크다 (F3004).

#### ⑦ `search_documents` (로컬 서버 API, 심화 F3022)

| 입력 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `query` | string | O | 검색 질의 |
| `top_k` | int | – | 기본값 3 |

출력 `data`: `{ "chunks": [{ "text", "source_title", "source_url", "score" }] }` / 색인이 없으면 `NO_INDEX`

#### ⑧ `get_schedule` / ⑨ `register_schedule` (로컬 서버 API, 심화 F3023)

| Tool | 입력 | 출력 `data` |
|---|---|---|
| `get_schedule` | `date` (date) | `{ "events": [{ "title", "start", "end" }] }` |
| `register_schedule` | `plan_id` (int)만 받음. 제목과 시각은 서버가 저장소에서 읽음 | `{ "event_id", "calendar": "local" \| "google" }` |

---

## 외부 API 출처와 이용 조건 (NF3007)

| API | 인증 | 호출 한도 | 약관상 주의 | 문서 |
|---|---|---|---|---|
| IGDB | Twitch Client ID + App Access Token | 초당 4회 | 비상업적 이용 무료, Twitch 개발자 약관 준수 | https://api-docs.igdb.com |
| Steam Web API | API 키 (5달러 이상 결제 이력이 있는 계정) | 하루 100,000회 | Steam Web API 이용약관, 비공개 프로필은 조회 불가 | https://steamcommunity.com/dev |
| Steam Store (appdetails) | 없음 | 약 5분당 200회 (비공식) | 공식 문서가 없는 비공식 엔드포인트 | https://store.steampowered.com/api/appdetails |
| CheapShark | 없음 | 명시된 한도 없음, 과다 호출 시 429 | 출처 표기 권장, 과도한 호출 자제 | https://apidocs.cheapshark.com |

> 호출 한도는 기획 검증 때 각 공식 문서에서 다시 확인해 갱신한다.
