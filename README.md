# AI 게임 플레이 플래너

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
docs/            요구사항 정의서, 기획·Tool 정의서, Agent 설계, API 명세서, 기획 검증 결과, 검증 결과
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

| 문서 | 내용 |
|---|---|
| [요구사항 정의서](docs/요구사항정의서.md) | 기능·비기능 요구사항 표, 구현 범위 |
| [기획과 Tool 정의서](docs/기획_대표요청_Tool정의.md) | 도메인 확정, 대표 요청, 저장 결과물, Tool 입출력·실패 코드·등록 방법 |
| [Agent 설계](docs/Agent설계.md) | 실행 단계와 상태, 제약 판단, 재계획, Memory, 실행 이벤트, 로깅 Agent |
| [API 명세서](docs/API명세서.md) | 경로와 요청·응답 형식, 저장 구조, 화면 구성 |
| [기획 검증 결과](docs/기획검증결과.md) | API 호출 확인, 출력 구조 대조, 설계 시험과 설계 변경 |
| [검증 결과](docs/검증결과.md) | 항목별 결과, 대표 시나리오, 화면 캡처 |
