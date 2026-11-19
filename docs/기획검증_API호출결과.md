# 기획 검증 기록 — 외부 API 호출 확인

- 확인 일시: 2026-11-19 12:30 (Steam Store, CheapShark), 13:38 (IGDB) (KST)
- 확인 방법: `python -X utf8 scripts/verify_apis.py`
- 응답 샘플: [api_samples/](api_samples/) (판단에 필요한 필드만 남김), 전체 요약은 [api_samples/summary.json](api_samples/summary.json)

## 1. 결과 요약

| API | 범위 | 결과 | 비고 |
|---|---|---|---|
| Steam Store | 필수 | **통과** | 키 불필요. 원화 가격, 무료 여부, 장르, 온라인 협동 카테고리 확인 |
| CheapShark | 필수 | **통과** | 키 불필요. 서비스를 식별하는 User-Agent가 있어야 응답함 |
| IGDB | 필수 | **통과** | Twitch Client ID/Secret으로 토큰 발급 성공. 조건 검색, 이름 검색, 인원·Steam 연결 필드 확인 |
| Steam Web API | 확장 | 미확인 | 확장 범위이므로 필수 기한과 무관 |

> 필수 API 3종 호출을 모두 확인했으므로 도메인 조건을 통과했다. 게임 도메인을 유지한다.

## 2. 확인 항목별 결과

### Steam Store (`get_game_details`)

| 확인 | 요청 | 실제 응답 | 설계 반영 |
|---|---|---|---|
| 유료 게임 상세 | `appids=548430&cc=kr&l=korean` | `price_overview.final=3200000` (₩32,000), `is_free=false`, 카테고리에 "온라인 협동"(id 38) 포함, 314ms | `final / 100` 계산식 확인. `has_online_coop` 필드 추가 |
| 무료 게임 | `appids=730` | `is_free=true`, `price_overview` 없음 | 무료면 `price_krw=0` |
| 없는 AppID | `appids=1` | HTTP 200, `{"1": {"success": false}}` | `NO_PRICE` |
| 묶음 조회, 필터 없음 | `appids=548430,730` | HTTP 400, 본문 `null` | 상세정보는 묶음 조회 불가 |
| 묶음 조회, 가격 필터 | `appids=548430,730,1&filters=price_overview` | 무료 게임이 `data: []`로 오고 `is_free`가 빠짐 | 무료와 미판매 구분이 어려워 **AppID별 단건 조회**로 결정 |

### CheapShark (`get_deal_info`)

| 확인 | 요청 | 실제 응답 | 설계 반영 |
|---|---|---|---|
| 일반 User-Agent | `User-Agent: python-requests` | HTTP 400, "Missing or generic User-Agent header detected" | 서비스 이름을 담은 User-Agent를 환경변수로 설정 (`CHEAPSHARK_USER_AGENT`) |
| Steam AppID로 찾기 | `games?steamAppID=548430` | `gameID=178632`, 현재 최저가 $28.49 | 1단계 조회 |
| 상세 묶음 조회 | `games?ids=178632` | `cheapestPriceEver={price: 8.10, date: 1790879618}`, 스토어별 할인 7건 | 역대 최저가와 할인 목록을 한 번에 받음. 날짜는 Unix 시각 → 날짜 변환 |
| 등록 안 된 게임 | `games?steamAppID=999999999` | HTTP 200, `[]` | `NO_DEAL` |
| 스토어 목록 | `stores` | 35개 | `storeID` → 스토어 이름 변환용으로 시작 시 한 번 조회 |

### IGDB (`search_games`)

| 확인 | 요청 | 실제 응답 | 설계 반영 |
|---|---|---|---|
| 토큰 발급 | Twitch `oauth2/token` (client_credentials) | 성공, 약 60일 유효 | 토큰은 서버가 발급해 보관하고, 401이면 1회 재발급 후 `AUTH_FAILED` |
| 조건 검색 | PC + 협동 + `multiplayer_modes.onlinecoopmax >= 3`, 평점 수 정렬 | 10개 반환. 그중 GTA V와 Far Cry 3은 PS3 항목 값으로 통과했고 PC 항목에는 값이 없음. Elden Ring은 플랫폼 미지정 항목에만 값이 있음 | 서버 필터 결과를 코드에서 PC 기준으로 다시 거름. 플랫폼 미지정 값은 추정으로 표시 |
| 인원 정보 밀도 | PC 협동 인기작 50개 | PC 기준 `onlinecoopmax` 없음 25/50, Steam 연결 없음 8/50 | `NO_PLAYER_INFO`, `NO_STEAM_ID` 비율이 높으므로 20개를 받아 거름. R1은 PC 기준 3인 이상 후보 6개가 남아 성립 |
| Steam 연결 필드 | `external_games.*` | `external_game_source`, `uid` 필드 존재. 구버전 `category` 없음 | Steam AppID = `external_game_source = 1`인 항목의 `uid` |
| 이름 검색, 필터 없음 | `search "Deep Rock Galactic"` | 본편과 함께 DLC 팩, 시즌 4개가 섞임 | 이름 검색에 `game_type = 0`(본편) 필터 적용 |
| 이름 검색, 본편 필터 | 위 + `game_type = 0` | 정확히 같은 이름 1개 + Rogue Core, Survivor 등 다른 본편 | 정확히 같은 이름이 하나면 그 게임, 없으면 `AMBIGUOUS` |
| 조건 검색, 본편 필터 | `game_type = (0,8,9,10)` 추가 | HTTP 200, 20개 모두 본편 | 후보 검색에 본편·리메이크·리마스터·확장판만 포함 |

### LLM API (도구 연결 확인)

| 확인 | 결과 |
|---|---|
| OpenAI 호환 API 키와 접속 주소로 1회 호출 | 성공 (사용자 실행 확인, 2026-11-19) |
| Tool 명세를 넘겼을 때 Tool 호출 선택 | 미확인. Tool 구현 시 확인 |

## 3. 설계 변경 내역

| 변경 | 이유 |
|---|---|
| 외부 API를 4종에서 3종으로 축소, Steam Web API는 확장 범위로 이동 | 필수 범위 작업량 축소, 키 발급 조건(5달러 결제 이력) 위험 제거 |
| 필수 외부 API 툴을 6개에서 3개로 축소 (`search_games`, `get_game_details`, `get_deal_info`) | F3002·F3003·F3004에 하나씩 대응 |
| Steam 가격 조회를 묶음 조회에서 AppID별 단건 조회로 변경 | 묶음 조회는 가격 필터가 필요하고, 이때 무료 게임과 미판매 게임 구분이 어려움 |
| CheapShark 호출에 User-Agent 필수 | 일반 User-Agent는 400 거절 |
| R1 예산을 4만 원에서 10만 원으로 조정 | 보유 반영이 빠져 전원 구매 기준이 되었고, 대표 게임 가격이 1인 32,000원 |
| R4 실패 사례를 비공개 프로필에서 CheapShark 실패로 변경 | 보유 게임 조회가 확장 범위로 이동 |
| IGDB 인원은 받은 뒤 PC 기준으로 다시 계산 | 서버 필터가 콘솔 항목 값으로도 통과시킴 |
| IGDB 검색에 본편 필터 추가 | 이름 검색에 DLC·시즌이 섞임 |
| `AMBIGUOUS` 기준을 "정확히 같은 이름이 없을 때"로 정함 | 본편만 걸러도 같은 시리즈 본편이 여러 개 나옴 |

## 4. 남은 확인 (2.7)

- Tool 명세를 넘겼을 때 LLM이 Tool 호출을 선택하는지 확인
- R1과 R2를 설계한 순서대로 따라가 보는 설계 시험
