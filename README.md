# AI 게임 플레이 플래너 (AIエージェントによるゲームプレイプランナー)

## 日本語概要

人数・予算・時間の条件に合わせてPCゲームを推薦し、プレイ計画として保存・管理できるAIエージェント型のプランナーサービスです。「自分を含めて3人、合計10万ウォン以内で協力ゲーム」のような自然文の依頼から条件を抽出し、外部API（IGDB・Steam Store・CheapShark）をツールとして呼び出して条件を判定します。条件に合うゲームがない場合は、自動で再計画を行います。

- **開発期間**：2026年11月（3日間）・個人開発
- **担当**：企画・設計・実装・テスト・ドキュメント作成のすべて

<img src="docs/screenshots/03_chat_R1.png" alt="会話画面：条件に合うゲームの推薦と、右側の実行過程パネル" width="760">

### 主な機能

| 機能 | 内容 |
|---|---|
| エージェント | LangGraphで「意図分析 → 計画 → ツール実行 → 判定 → 応答」の実行フローを構成。条件を満たす候補がない場合は再計画（上限3回） |
| 外部APIツール | IGDB（最大プレイ人数）、Steam Store（ウォン建て価格）、CheapShark（割引情報）。前のツールの結果を次のツールの入力につなげて候補を絞り込み |
| Memory | 会話の文脈を保持し、後続の依頼では変更された条件のみ更新。取得済みの結果はキャッシュで再利用 |
| 計画管理 | 推薦結果を計画として保存・閲覧・編集・削除（同じ日の時間帯の重複を通知） |
| 実行ログ・異常検知 | ロギング用サブエージェントが実行イベントを記録。同一入力の繰り返し呼び出し、過度な再計画、計画外のツール呼び出しをルールで判定し、異常な実行のみLLMで原因を診断 |
| 画面 | Vue 3による会話・計画管理・実行ログ画面。ツール呼び出しや再計画の過程を順番に表示 |

### 技術スタック

Python / LangGraph / LangChain / FastAPI / SQLite / Vue 3 / OpenAI API（gpt-4.1-mini）/ pytest

### 品質検証

- 外部APIを模擬応答に置き換えた単体テスト・結合テスト計96件（pytest）
- 実際のLLM・外部APIを用いた代表シナリオ12件の検証（実行ログ・画面キャプチャ付き）
- 異常検知機能により「検索結果が0件のとき次ページの位置が更新されず、同じ条件でAPIを繰り返し呼び出す」不具合を発見し、修正後に回帰テストを追加

### ドキュメント

要件定義書・エージェント設計書・ツール定義書・API仕様書・検証結果を [docs/](docs/) に、実行画面を [docs/screenshots/](docs/screenshots/) にまとめています。

> ※ 以下の本文およびドキュメントは韓国語で記載しています。

---

## 개요

친구들과 함께 할 PC 게임을 인원·예산·시간 조건에 맞춰 추천하고, 플레이 계획으로 저장·관리하는 Agent 기반 플래너 서비스입니다.
"나 포함 3명이서 총 10만 원 안으로 협동 게임"처럼 말하면, 메인 Agent가 IGDB(최대 인원)·Steam Store(원화 가격)·CheapShark(할인 정보)를 Tool로 호출해 조건을 판단하고, 맞는 게임이 없으면 재계획합니다.

## 주요 기능

| 구분 | 기능 |
|---|---|
| 필수 (F3001~F3019) | 외부 API 툴 3개, LangGraph 메인 Agent(의도 분석 → 계획 수립 → Tool 호출 → 결과 통합·판단·재계획 → 최종 응답), 대화 맥락(Memory), 실행 이벤트 발행과 로깅 서브 Agent, 계획 저장·조회·수정·삭제(시간 겹침 알림), 실행 로그 조회·삭제, FastAPI 백엔드, Vue 3 화면(대화·계획 관리·실행 로그, 실행 과정 표시) |
| 심화 | F3020 이상 징후 판단: 로깅 Agent가 실행이 끝날 때마다 같은 입력 반복 호출, 과도한 재계획, 계획에 없던 Tool 호출을 규칙으로 판정하고(근거가 없으면 판정 불가), 이상인 실행에만 LLM으로 원인을 진단합니다. 메인 Agent는 다음 요청에서 직전 판정을 참조합니다. 결과는 대화 화면과 실행 로그 화면에 표시됩니다 |

## 폴더 구조

```
backend/app/     config.py, container.py, agent/, tools/, events/, logging_agent/, data/, services/, api/
backend/tests/   Tool·Agent·API 테스트
frontend/        index.html, app.js, style.css, config.js (Vue 3 CDN)
scripts/         API 호출 확인, 설계 시험, Tool 점검, 대표 시나리오 실행
docs/            문서 1~5 (아래 「문서」 표), 실행 로그 샘플, 화면 캡처, 검증 자료
```

## 실행 방법 (Windows 기준)

1. 가상환경과 라이브러리

   ```
   python -m venv .venv
   .venv\Scripts\python -m pip install -r requirements-dev.txt
   ```

2. 키 설정: `.env.example`을 `.env`로 복사하고 값을 채웁니다. `.env`는 커밋하지 않습니다. 셸에 같은 이름의 환경변수가 있어도 `.env`가 우선합니다.

3. 백엔드 (포트 8000, API 문서는 http://localhost:8000/docs)

   ```
   .venv\Scripts\python -m uvicorn app.api.main:app --app-dir backend --port 8000
   ```

4. 프론트엔드 (포트 5500): 다른 터미널에서 실행한 뒤 브라우저로 http://localhost:5500 을 엽니다.

   ```
   .venv\Scripts\python -m http.server 5500 --directory frontend
   ```

5. 테스트와 점검

   ```
   .venv\Scripts\python -m pytest                          # 단위·통합 테스트 (외부 API를 부르지 않음)
   .venv\Scripts\python -X utf8 scripts\check_tools.py     # Tool 실제 호출 점검
   .venv\Scripts\python -X utf8 scripts\run_scenarios.py   # 대표 시나리오 실행
   .venv\Scripts\python -X utf8 scripts\run_anomaly_checks.py   # 심화 F3020 이상 징후 판단 검증
   ```

## API 키 발급과 설정

| 변수 | 발급 방법 |
|---|---|
| `OPENAI_API_KEY`, `OPENAI_BASE_URL` | OpenAI(또는 OpenAI 호환 서비스)에서 발급한 키와 접속 주소 (기본값 `https://api.openai.com/v1`) |
| `IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET` | Twitch 계정에서 2단계 인증을 켠 뒤 dev.twitch.tv/console 에서 애플리케이션을 등록하고 Client ID와 Client Secret을 받습니다 |
| `CHEAPSHARK_USER_AGENT` | 키는 없습니다. 서비스를 식별하는 User-Agent 문자열을 적습니다 (일반 값은 거절됨) |
| Steam Store | 키가 필요 없습니다 |

## 외부 API 출처와 이용 조건

| API | 용도 | 호출 한도 | 이용 조건 |
|---|---|---|---|
| [IGDB](https://api-docs.igdb.com) | 후보 게임, 게임 모드, 최대 인원 | 초당 4회 (넘으면 429) | 비상업적 이용 무료 (Twitch Developer Service Agreement) |
| [Steam Store appdetails](https://store.steampowered.com/api/appdetails) | 한국 원화 가격, 무료 여부, 장르 | 공식 문서 없음 (비공식 엔드포인트) | 동시 4건, 세션 캐시 30분으로 과다 호출 방지 |
| [CheapShark](https://apidocs.cheapshark.com) | 다른 스토어 할인가, 역대 최저가 | 공개 수치 없음 (과다 호출 시 429와 `Retry-After`) | 식별 가능한 User-Agent 필수, 할인 링크는 CheapShark 리다이렉트 링크 사용, 가격은 USD(참고용) |

## 문서

| # | 문서 | 파일 | 내용 |
|---|---|---|---|
| 1 | 요구사항 정의서 | [docs/1_요구사항정의서.md](docs/1_요구사항정의서.md) | 기능별 요구사항 표(F3001~F3023), 비기능 요구사항, 구현 범위 |
|   | ├ 도메인과 대표 요청 | [docs/1-1_도메인과_대표요청.md](docs/1-1_도메인과_대표요청.md) | 도메인 선택 조건 충족 근거(외부 API 목록, 제약이 있는 요청 예시, 저장할 결과물), 조건 분류, 외부 API 출처와 이용 조건 |
|   | └ 기획 검증 결과 | [docs/1-2_기획검증결과.md](docs/1-2_기획검증결과.md) | 외부 API 호출 확인, Tool 출력 구조 대조, 설계 시험과 설계 변경 (자료: [docs/기획검증자료/](docs/기획검증자료/)) |
| 2 | Agent 설계 문서 | [docs/2_Agent설계.md](docs/2_Agent설계.md) | 실행 단계와 단계별 입출력, 계획·재계획 판단 조건, 메인 Agent와 로깅 Agent의 이벤트 흐름, Memory, 심화 F3020 |
| 3 | Tool 정의서 | [docs/3_Tool정의서.md](docs/3_Tool정의서.md) | Tool별 이름·설명·입력 파라미터·출력 구조, 실패 케이스와 처리 방식, 등록과 확장 방법 |
| 4 | API 명세서 | [docs/4_API명세서.md](docs/4_API명세서.md) | 대화·계획·실행 로그 API의 경로와 요청·응답 형식, 저장 구조, 화면 구성 |
| 5 | 검증 결과 | [docs/5_검증결과.md](docs/5_검증결과.md) | 확인 항목별 결과, 대표 시나리오 검증 기록, 최종 점검 목록 |
|   | ├ 실행 로그 샘플 | [docs/실행로그샘플/](docs/실행로그샘플/) | 대표 요청 R1 전체 실행 로그(`log_R1.json`), 재계획 사례 R2(`log_R2.json`), 상한 도달 R3(`log_R3.json`), 요청별 요약(`result.json`) |
|   | ├ 화면 캡처 | [docs/screenshots/](docs/screenshots/) | 확인 항목별 실행 결과 화면 13장 |
|   | └ 검증 자료 | [docs/검증자료/](docs/검증자료/) | Tool 실제 호출 점검(`tool_check/`), 심화 F3020 검증(`anomaly/`) |
| 6 | 구현 소스코드 | [backend/](backend/), [frontend/](frontend/) | FastAPI 백엔드(Agent, Tool, 이벤트, 로깅 Agent, 심화 F3020), Vue 3 프론트엔드, 테스트 |
| 7 | README.md | 이 문서 | 개요, 실행 방법, 기능, API 키 설정, 외부 API 출처와 이용 조건 |
