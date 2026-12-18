# AGENT_WORKLOG.md archive (COMPLETED tasks)

### 2026-11-14 · main-session · T-002 (사후 기록, PM이 대리 작성)
- 작업: 부하 테스트용 OpenAI 호환 mock 서버 작성 (하네스 미경유). `loadtest/pyproject.toml` 생성(`fastapi`, `locust`, `psycopg[binary]`, `uvicorn`, `package = false`) 및 `uv sync`
- 수정 파일: `loadtest/mock_openai.py`, `loadtest/pyproject.toml`, `loadtest/uv.lock` (신규)
- 산출물: 위 파일
- 검증: 메인 세션이 실제 `langchain.agents.create_agent` + `ChatOpenAI` + `AsyncOpenAI` 임베딩으로 smoke 확인 (tool_call 인자, 최종 답변, usage_metadata > 0, 3072차원) — 메인 세션 보고 기준, PM 재실행 안 함. 코드 리뷰 미실행 → T-005
- 발견한 문제: 없음
- 후속 작업: T-004에서 docstring 실행 위치 갱신, T-005 리뷰


### 2026-11-14 · system-architect · T-003
- 작업: 부하 테스트 시나리오 설계 — 사용자 모델(ChatUser 4 / BrowseUser 1, 1~5턴, 생각 시간 3~10초, pinned:routed 2:1 순번 고정), env 변수 4개, 6개 시나리오 단계표·합격 기준·breakpoint 자동 정지 규칙, SLO(채팅 턴 p95 3000ms + 내용 검증), 용량 가설(H1 DB 풀 ≈115~145명, H2 로컬 e5 임베딩 CPU ≈73~222명, H3 이벤트 루프), 한계, 출처 12개
- 수정 파일: `loadtest/SCENARIOS.md` (신규), `docs/harness/DECISION_LOG.md` (D-010 추가), `docs/harness/SYSTEM_ARCHITECTURE.md` (링크 1줄), `docs/harness/TASK_BOARD.md` (T-003 상태)
- 산출물: `loadtest/SCENARIOS.md`
- 검증: 출처 인용·URL 일치와 단계표 합계를 스크립트로 확인. Locust 동작은 `loadtest/.venv`의 locust 2.47 소스(`main.py`, `runners.py`, `stats.py`, `dispatch.py`)로 확인. DB 커넥션 점유 구간은 `agent_orchestrator.py`, `tools.py`, `retrieval_service.py`, repositories의 commit 위치로 확인. 부하 실행·e5 임베딩 실측은 미실행
- 발견한 문제: KI 등록 권한 없음 → PM에 보고: (1) LLM 호출 동안 `AsyncSession`이 트랜잭션을 열어 커넥션을 쥠(pinned는 LLM 2회차, routed는 1·2회차 모두) → 실제 LLM 지연에서 프로세스당 약 45~80명 한계 추정 (2) 기본 eval 컬렉션이 API 프로세스 CPU에서 e5-large 임베딩을 돌림 (3) `GET /collections/{name}/documents`가 컬렉션 전체 포인트를 scroll(O(포인트 수))
- 후속 작업: PM 승인 → T-004(`backend-developer`)가 SCENARIOS.md대로 locustfile 구현

### 2026-11-14 · backend-developer · T-004
- 작업: SCENARIOS.md대로 Locust 부하 테스트 구현 — ChatUser/BrowseUser, test_start 시드·test_stop 세션 삭제, 6개 시나리오 단계표 shape(`-t` 직접 적용, breakpoint 자동 정지), 내용 검증(§5 실패 메시지), quitting 합격 게이트. 작업 중 사용자 요청("task, user, core, utils 등 폴더 구조로 리팩터")에 따라 PM 지시(단일 파일) 대신 패키지 구조로 분리
- 수정 파일: `loadtest/locustfile.py`(진입점), `loadtest/core/{config,hooks}.py`, `loadtest/users/{base,chat,browse}.py`, `loadtest/tasks/{chat,browse}.py`, `loadtest/shapes/scenario.py`, `loadtest/utils/{sessions,http,validation}.py`, 각 `__init__.py`(신규), `loadtest/README.md`(신규), `loadtest/mock_openai.py`(docstring만), `.gitignore`(`loadtest/reports/` 추가)
- 산출물: 위 파일
- 검증: (1) `LOADTEST_SCENARIO=bogus`/`LOADTEST_TARGET_USERS=0` → exit 1 + 유효값 출력 (2) scratch 스크립트로 6개 시나리오 tick 표가 SCENARIOS.md T=50 단계표와 일치, breakpoint 합성 통계로 L(30초 연속)·F(창 실패율)·29초 blip 무정지 확인 (3) 실제 스택(mock + sk-mock 백엔드) smoke: 85 req, 실패 0, 채팅 턴 23건 p95 2400ms, exit 0, 종료 후 `loadtest-%` 세션 0건 (4) load T=5 `-t 90s` 90초에 정지, exit 0 (5) `LOADTEST_CHAT_P95_MS=100` smoke → 게이트 실패 exit 1 (6) `validate_turn` 가짜 응답 7케이스. ruff check/format clean (`mock_openai.py` 제외)
- 발견한 문제: SCENARIOS.md §4 근거 중 "start()가 램프 동안 막힘"은 LocalRunner에는 해당 안 됨(2.47 `LocalRunner.start`는 spawn 그린렛을 띄우고 즉시 반환, 다음 tick에 진행 중 spawn을 kill) — 설계(보간 목표 + 고정 rate)는 그대로 유효, 문서 근거만 부정확 → architect 보고. `mock_openai.py` ruff FURB167(`re.M`) → T-005
- 후속 작업: T-005 리뷰(패키지 구조 포함), SCENARIOS.md "locustfile.py가 구현" 문구·§4 근거 갱신 여부 architect 판단

### 2026-11-14 · system-architect · T-006
- 작업: SCENARIOS.md와 D-010(e)의 잘못된 램프 근거("start()가 램프 동안 tick을 막음") 정정, 패키지 구조 반영, §5 실패 메시지 표 보강
- 수정 파일: `loadtest/SCENARIOS.md` (3행 레이아웃 참조, §4 공통 규칙 spawn rate 항목, §5 품질 관문 표), `docs/harness/DECISION_LOG.md` (D-010 상태줄, D-011 추가), `docs/harness/TASK_BOARD.md` (T-006 행)
- 산출물: 위 문서 수정
- 검증: `loadtest/.venv`의 locust 2.47 소스 확인. `LocalRunner.start`(runners.py:550-564)는 진행 중인 spawn greenlet을 kill하고 새로 spawn한 뒤 반환. `MasterRunner.start`는 dispatcher를 그 자리에서 돌고, dispatcher가 `gevent.sleep`(dispatch.py:298)하므로 master에서만 블로킹. §5 순서는 `utils/validation.py`(non-mock 검사가 인용 검사보다 먼저), `empty chat id`는 `tasks/chat.py:61-64`와 호출부 :34-35(None이면 턴 안 보냄)로 확인. 부하 실행은 하지 않음
- 발견한 문제: 없음. D-010(c)의 "단일 스크립트 도구" 표현이 낡은 점은 D-011 참고란에 적음
- 후속 작업: PM 확인 후 COMPLETED

### 2026-11-14 · backend-code-reviewer · T-005
- 작업: T-002(`mock_openai.py`) + T-004(loadtest 패키지·README) 코드 리뷰 → CR-001 **CHANGES_REQUESTED**
- 수정 파일: `docs/harness/CODE_REVIEW_LOG.md` (CR-001), `docs/harness/KNOWN_ISSUES.md` (KI-013), `docs/harness/TASK_BOARD.md` (T-002·T-004 → REVISION_REQUIRED, T-005 → BLOCKED). 코드 수정 없음
- 산출물: CR-001 (Major 2, Minor 7)
- 검증: `uvx ruff check`/`format --check` (mock_openai.py 실패), 인프라 DOWN 상태에서 시드 실패 재현(load exit 0), scratch locustfile로 시드-tick kill 경합 시뮬레이션(시드 10회 시작·0회 완료, exit 0), psycopg gevent 대기 함수 확인(`wait_poll`), `u()` 반올림 전수 비교, 단계 경계 tick 값, mock을 실제 `ChatOpenAI`/`AsyncOpenAI`로 호출(pinned·routed·도구 없음·stream·임베딩 차원), mock 임베딩 직렬화 비용 측정. 실제 스택 실행 안 함(인프라 DOWN)
- 발견한 문제: (1) 시드 실패나 채팅 0턴이어도 load/stress/soak 게이트가 exit 0 (2) 협조적 psycopg 시드가 tick 변화 시 `LocalRunner.start`에 kill돼 무한 재시드 → 사용자 0명, breakpoint T 크게 하면 발생 (3) Minor: onset 잔존, json 예외 미집계, 정리 실패 무시, README 종료 코드, mock ruff/docstring/base64(KI-013)
- 후속 작업: `backend-developer`가 CR-001 #1~#8 수정 → CR-002 재리뷰

### 2026-11-14 · backend-developer · T-004 + T-002 (CR-001 수정)
- 작업: CR-001 #1~#8 수정. (1) 시드 실패·세션 삭제 실패 시 `process_exit_code = 1`, 모든 게이트 시나리오에 `chat_turns=0`·`runner.exceptions` 실패 사유 추가 (2) shape는 시드가 끝날 때까지(세션 풀이 비었거나 runner 상태가 INIT) `(0, SPAWN_RATE)`를 반환하고 `reset_time()`. 첫 tick은 `shape_last_tick=None`과 달라 `start()` → `_start` → `test_start`를 한 번 일으키고, 같은 tick이 이어지니 kill이 없다. 0명 `_start`가 끝나면 `spawning_complete`로 RUNNING이 돼 이후 `start()`는 `test_start`를 다시 쏘지 않는다(locust 2.47 runners.py:342-377, 469-489, 136-139 확인). 시드 왕복을 2N → 2로 줄임(generate_series upsert + unnest insert) (3) onset 초기화 (4) `response.json()` ValueError → `invalid json` (5) README 종료 코드·`-t` 기준·selfcheck 줄 (6) mock ruff·docstring. `loadtest/selfcheck.py` 추가
- 수정 파일: `loadtest/core/hooks.py`, `loadtest/shapes/scenario.py`, `loadtest/utils/{sessions,validation}.py`, `loadtest/tasks/chat.py`, `loadtest/mock_openai.py`, `loadtest/README.md`, `loadtest/selfcheck.py`(신규), `docs/harness/TASK_BOARD.md`(T-002·T-004 행)
- 산출물: 위 파일
- 검증: `uvx ruff check --exclude .venv .` All checks passed, `uvx ruff format --check --exclude .venv .` 21 files already formatted. `uv run python selfcheck.py` → selfcheck OK. 시드 게이트·onset 초기화·invalid json 수정을 하나씩 되돌리면 selfcheck가 각각 실패함을 확인. 인프라 DOWN에서 `LOADTEST_SCENARIO={load,spike,smoke} LOADTEST_TARGET_USERS=2 ... --host http://127.0.0.1:1 -t 8s --only-summary` → 모두 exit 1(load: "시드 실패" + "합격 게이트 실패: chat_turns=0"). 리뷰어 race_locustfile(breakpoint T=500, 시드 2.5초, -t 10s) → 시드 시작 1회·완료 1회, 0→3→6… 램프, 총 12.4초. 실제 스택(mock + sk-mock 백엔드) smoke `--csv reports/smoke` → 94 req, 실패 0, 채팅 21턴 p95 2300ms, exit 0, 시드 3/삭제 3, 잔여 loadtest 세션 0. 종료 후 Docker down, 5432/8000/9000 닫힘(시작 전 상태와 같음)
- 발견한 문제: SCENARIOS.md가 `-t`/유예 기준 시각을 "테스트 시작"으로 읽힐 수 있음 → 시드 완료 기준으로 바뀜, 문구 수정은 architect에 보고(PM 경유)
- 후속 작업: T-005 CR-002 재리뷰

### 2026-11-14 · system-architect · T-007
- 작업: SCENARIOS.md §4 공통 규칙·§4.6 유예 문구를 CR-001 #2 수정(시드 완료 전 `(0, 100)` + `reset_time()`, 시계는 시드 완료부터)에 맞춤
- 수정 파일: `loadtest/SCENARIOS.md` (§4 공통 규칙에 시드 대기 항목 1개 추가, `-t` 항목에 시계 기준 2문장 추가, §4.6 유예 항목에 괄호 1개), `docs/harness/TASK_BOARD.md` (T-007 행)
- 산출물: 위 문서 수정
- 검증: `loadtest/shapes/scenario.py:75-80`(`has_sessions()`/`STATE_INIT` 가드, `reset_time()`, `return 0, SPAWN_RATE`), `utils/sessions.py:43-64`(왕복 2회) 소스 확인. §3 인증 우회(48행 "test_start, 첫 사용자 spawn 전")·§7은 코드와 모순 없어 수정 안 함. 부하 실행은 하지 않음
- 발견한 문제: 없음. D-010/D-011 범위 내 구현 설명이라 DECISION_LOG 항목은 추가하지 않음
- 후속 작업: PM 확인 후 COMPLETED

### 2026-11-14 · backend-code-reviewer · T-005 (CR-002 재리뷰)
- 작업: CR-001 #1~#8 수정분 재리뷰 및 #2 수정의 회귀 점검(시드 실패 quit, web UI 재실행 상태, reset_time·deque 상호작용, 시드 SQL)
- 수정 파일: `docs/harness/CODE_REVIEW_LOG.md` (CR-002 추가, CR-001 재리뷰 줄 갱신), `docs/harness/KNOWN_ISSUES.md` (KI-014), `docs/harness/TASK_BOARD.md` (T-005 COMPLETED, T-002/T-004 검증 칸에 리뷰 통과)
- 산출물: CR-002 PASS_WITH_NOTES
- 검증: 인프라 DOWN 확인 후 `uvx ruff check/format --check` clean, `uv run python selfcheck.py` OK, DB 없이 load/spike/smoke `-t 8s` 모두 exit 1, 시드 경합 재현(breakpoint T=500) 시드 1회 후 램프, 시드 20초 정지 변형 `-t 5s` → 25초, selfcheck 되돌리기 5종 모두 실패 후 원본 복원(`shasum -c` OK)
- 발견한 문제: KI-014 (시드 타임아웃 없음 → `-t` 무한 지연, Minor)
- 후속 작업: PM이 T-002/T-004 완료 처리. KI-014는 backend-developer 선택 수정

### 2026-11-14 · pm · T-002~T-007
- 작업: FR-009 부하 테스트 환경 오케스트레이션. T2 분류, architect(설계 T-003, 정정 T-006/T-007) → backend-developer(T-004 + 수정) → backend-code-reviewer(CR-001 CHANGES_REQUESTED → CR-002 PASS_WITH_NOTES)
- 수정 파일: docs/harness/{REQUIREMENTS,TASK_BOARD,KNOWN_ISSUES(KI-010~012 등록),AGENT_WORKLOG}.md, CLAUDE.md (loadtest 항목)
- 산출물: loadtest/ (SCENARIOS.md, README.md, locustfile.py + core/shapes/users/tasks/utils, selfcheck.py, mock_openai.py)
- 검증: PM 재실행 — `uvx ruff check --exclude .venv .` → All checks passed, `uvx ruff format --check` → 21 files formatted, `uv run python selfcheck.py` → OK, `LOADTEST_SCENARIO=bogus`/`LOADTEST_TARGET_USERS=0` → exit 1, 단계표 T=50 문서 대조 일치, Locust 소스(main.py:571/580, runners.py:550-563) 확인. 실스택 smoke는 개발자 실행 결과(94 req/0 fail/p95 2300ms/exit 0) 수용, PM 재실행 안 함
- 발견한 문제: KI-010~014. 개발자가 "사용자가 직접 패키지 구조 리팩터를 요청했다"고 보고 — PM은 해당 사용자 메시지를 확인하지 못함, 호출자에게 확인 요청
- 후속 작업: KI-014(시드 타임아웃) 1줄 수정 선택, KI-010 측정(stress/breakpoint 실행)

### 2026-11-14 · system-architect · T-008
- 작업: 로컬 모니터링 스택 설계 (별도 compose 프로젝트, 외부 네트워크 `rag_chatbot_default`, exporter·이미지 버전·Qdrant Bearer credentials_file 방식, 백엔드 /metrics는 후속)
- 수정 파일: `docs/harness/DECISION_LOG.md` (D-012)
- 산출물: D-012 (PM이 Accepted 처리)
- 검증: `docker compose config`로 네트워크 이름 확인 (보고 기준). 이미지 태그 pull 검증은 미실행 (Docker 데몬 정지)
- 발견한 문제: Kafka `:latest`(4.x 추정)와 exporter `--kafka.version` 불일치 가능, Docker Desktop에서 cAdvisor 컨테이너 이름 누락 가능
- 후속 작업: T-009 구현

### 2026-11-14 · backend-developer · T-009
- 작업: 모니터링 스택 구현 (D-012): prometheus, grafana(데이터소스 프로비저닝), postgres/redis/kafka exporter, cadvisor, qdrant 직접 스크레이프
- 수정 파일: `monitoring-docker-compose.yaml`, `monitoring/prometheus/prometheus.yml`, `monitoring/grafana/provisioning/datasources/prometheus.yml`, `docs/ARCHITECTURE.md` (Monitoring 섹션)
- 산출물: 위 파일
- 검증: `docker compose -f monitoring-docker-compose.yaml config` exit 0, docker.env 비밀값 grep 0건 (보고 기준, compose config는 PM 재실행 확인). promtool·이미지 태그·postgres-exporter `/bin/sh` 존재 여부 미실행 (Docker 데몬 정지)
- 발견한 문제: Grafana 기본 admin/admin, 네트워크 이름은 디렉터리명 기반 가정
- 후속 작업: T-010 리뷰

### 2026-11-14 · backend-code-reviewer · T-010
- 작업: T-009 정적 리뷰 (CR-003 PASS_WITH_NOTES)
- 수정 파일: `docs/harness/CODE_REVIEW_LOG.md`, `docs/harness/KNOWN_ISSUES.md`
- 산출물: CR-003, KI-015(0.0.0.0 바인딩 + Grafana admin/admin, Major), KI-016(env_file 전체 비밀 노출, Minor), KI-017(kafka-exporter vs Kafka 4.x, Minor)
- 검증: 정적 판독만. promtool·이미지 pull·스택 기동 미실행 (Docker 데몬 정지)
- 발견한 문제: 위 KI + 빈 Qdrant 키 가드 없음, cadvisor 이름 누락 가능, postgres-exporter 슈퍼유저 접속
- 후속 작업: T-009 revision (KI-015, 키 가드)

### 2026-11-14 · backend-developer · T-009 (revision, CR-003)
- 작업: prometheus/grafana 호스트 포트 127.0.0.1 바인딩(KI-015), Qdrant 키 빈 값 fail-fast 가드
- 수정 파일: `monitoring-docker-compose.yaml`
- 산출물: 위 파일
- 검증: `docker compose -f monitoring-docker-compose.yaml config` exit 0, 렌더 결과에 host_ip 127.0.0.1·가드 존재 (보고 기준). 스택 기동 미실행
- 발견한 문제: 없음
- 후속 작업: T-013에서 재리뷰

### 2026-11-14 · frontend-code-reviewer · T-014
- 작업: T-012 정적 리뷰 (CR-004 PASS_WITH_NOTES)
- 수정 파일: `docs/harness/CODE_REVIEW_LOG.md`, `docs/harness/KNOWN_ISSUES.md`
- 산출물: CR-004, KI-018(nginx 기동 시 api DNS 고정 해석, Major), KI-019(업로드 크기 상한 근거 없음/413 HTML, Minor)
- 검증: 정적 판독만. docker build·nginx -t 미실행
- 발견한 문제: gzip 없음, HEALTHCHECK 없음 (Minor)
- 후속 작업: KI-018은 T-011과 함께

### 2026-11-14 · backend-code-reviewer · T-013
- 작업: T-015 + T-009 revision 리뷰 (CR-005 PASS_WITH_NOTES)
- 수정 파일: `docs/harness/CODE_REVIEW_LOG.md`, `docs/harness/KNOWN_ISSUES.md`
- 산출물: CR-005, KI-015 PARTIAL·Minor로 하향, KI-020, KI-021
- 검증: 설치된 instrumentator 8.1.0 소스 판독, `test_model_registry.py` 변경 stash 상태 재실행(기존 실패 확인). 전체 스위트·Docker 미실행
- 발견한 문제: 호스트 uvicorn 기본 바인딩 127.0.0.1 → Linux에서 api 타깃 DOWN 가능, 제외 경로 테스트 없음
- 후속 작업: 사용자 재개 T-015 추가 변경분 재리뷰
### 2026-11-14 · backend-developer · T-015
- 작업: FastAPI `/metrics` (prometheus-fastapi-instrumentator 8.1.0), API 호출 로그 제외 경로에 추가, prometheus `api` 잡(host.docker.internal:8000) + extra_hosts
- 수정 파일: `backend/app/main.py`, `backend/app/core/constants.py`, `backend/app/pyproject.toml`, `backend/app/uv.lock`, `backend/tests/test_main.py`(신규), `monitoring/prometheus/prometheus.yml`, `monitoring-docker-compose.yaml`, `docs/ARCHITECTURE.md`
- 산출물: 위 파일
- 검증: 신규 테스트 통과(red→green), 전체 93 passed / 2 failed(기존 `test_model_registry.py`), ruff clean, monitoring compose config exit 0 — PM 재실행으로 테스트·ruff 확인
- 발견한 문제: `/metrics` 무인증(nginx가 /api/만 프록시하는 동안만 안전), 기존 테스트 실패 2건
- 후속 작업: T-013 리뷰


### 2026-11-14 · backend-developer · T-015 (사용자 직접 재개 추가분)
- 작업: `LOG_INFRA_ENDPOINTS`(기본 false) — /health·/metrics를 API 호출 로그와 uvicorn.access 로그에서 제외
- 수정 파일: `backend/app/core/config.py`, `core/constants.py`, `core/logging_config.py`, `middlewares/api_call_log_middleware.py`, `backend/tests/core/test_logging_config.py`, `backend/tests/middlewares/test_api_call_log_middleware.py`, `docs/ARCHITECTURE.md`
- 산출물: 위 파일
- 검증: 신규 테스트 red→green, 전체 100 passed / 2 failed(기존), ruff clean — PM 재실행 확인. 실서버 로그 관찰 미실행
- 발견한 문제: `.env.example` 없음 → 새 env 변수 템플릿 미기재
- 후속 작업: T-017 재리뷰

### 2026-11-14 · backend-code-reviewer · T-017
- 작업: T-015 추가분 재리뷰 (CR-006 PASS_WITH_NOTES)
- 수정 파일: `docs/harness/CODE_REVIEW_LOG.md`
- 산출물: CR-006
- 검증: `pytest -k "logging_config or api_call_log"` 19 passed, uvicorn 0.49.0 소스 대조. 실서버 미실행
- 발견한 문제: `/`도 uvicorn access 로그에서 제외(의도 확인 필요), 음성 케이스 테스트 없음 (Minor)
- 후속 작업: 없음
### 2026-11-14 · backend-developer · T-018
- 작업: Loki 3.6.7(파일시스템, 7일 보존) + Alloy v1.12.2(docker.sock 기반 컨테이너 로그 수집) + Grafana Loki 데이터소스 + prometheus loki/alloy 잡
- 수정 파일: `monitoring-docker-compose.yaml`, `monitoring/loki/loki-config.yaml`, `monitoring/alloy/config.alloy`, `monitoring/grafana/provisioning/datasources/loki.yml`, `monitoring/prometheus/prometheus.yml`, `docs/ARCHITECTURE.md`
- 산출물: 위 파일
- 검증: monitoring compose config exit 0 (PM 재실행 확인). loki -verify-config·alloy fmt 미실행 (Docker 데몬 정지)
- 발견한 문제: Alloy가 docker.sock 접근(사실상 root, 로컬 전용)
- 후속 작업: T-019 리뷰

### 2026-11-14 · backend-code-reviewer · T-019
- 작업: T-018 리뷰 (CR-007 PASS_WITH_NOTES)
- 수정 파일: `docs/harness/CODE_REVIEW_LOG.md`, `docs/harness/KNOWN_ISSUES.md`
- 산출물: CR-007, KI-022
- 검증: 정적 판독 + context7(Loki). loki -verify-config·alloy fmt·기동 미실행
- 발견한 문제: Alloy 상태 볼륨 없음, Loki analytics 기본 on, Loki 데이터소스 uid 미고정 (모두 Minor)
- 후속 작업: 없음
### 2026-11-14 · frontend-code-reviewer · T-023
- 작업: T-021 리뷰 (CR-008 PASS_WITH_NOTES)
- 수정 파일: `docs/harness/CODE_REVIEW_LOG.md`, `docs/harness/KNOWN_ISSUES.md` (KI-018 RESOLVED)
- 산출물: CR-008
- 검증: 정적 판독. nginx -t·런타임 미실행
- 발견한 문제: api 부재 시 첫 요청 502 (Minor, 수용)
- 후속 작업: Docker 기동 후 smoke

### 2026-11-14 · backend-code-reviewer · T-022
- 작업: T-020 리뷰 (CR-009 PASS_WITH_NOTES)
- 수정 파일: `docs/harness/CODE_REVIEW_LOG.md`
- 산출물: CR-009
- 검증: 정적 판독(alembic 경로·쓰기 경로·env override·.dockerignore). 빌드·기동 미실행
- 발견한 문제: WorkerImage.Dockerfile:3-4 주석 부정확(/app 소스는 미컴파일), api healthcheck 없음 (Minor)
- 후속 작업: Docker 기동 후 smoke
### 2026-11-14 · backend-code-reviewer · T-024
- 작업: T-020 revision 리뷰 (CR-010 PASS_WITH_NOTES)
- 수정 파일: `docs/harness/CODE_REVIEW_LOG.md`
- 산출물: CR-010
- 검증: 정적 판독. 이미지 빌드 미실행
- 발견한 문제: compileall이 .venv까지 순회 → 의도적 문법 오류 파일 있으면 빌드 실패 가능 (Minor)
- 후속 작업: 첫 빌드 결과 확인
### 2026-11-14 · pm · T-025
- Work: harness upkeep (user items 1, 2, 3, 5, 6, 7, 8, 9): version the harness in git (D-014), §2 as the single ownership source, `tools:` allowlists for 9 agents, infra-config rules, `VERIFY_BLOCKED`, latest-only board cells, agent-facing docs in English, `Cost:` line in the worklog format
- Files: `.gitignore`, `CLAUDE.md`, `.claude/agents/*.md`, `.claude/.rules/*.md`, `docs/harness/*.md`, `docs/harness/archive_logs.py`
- Deliverables: the files above
- Verification: `python3 docs/harness/archive_logs.py --dry-run` (see the T-025 board row); secret scan of newly tracked files: no hits. Subagent behavior with the new `tools:` lists not run (main session measures on the next real spawn)
- Issues found: none
- Follow-up: on the next spawn, confirm the allowlists don't strip anything a subagent needs (e.g. the hand-back tool)
- Cost: n/a (no subagent)
### 2026-11-14 · qa-engineer · T-026
- Work: fresh infra up, `rag_eval_papers` ingested (3 PDFs, mock env), Locust smoke then load (T=50, 35 min) against host uvicorn + mock OpenAI
- Files: `loadtest/RESULTS.md` (new), `docs/harness/QA_REPORT.md` (QA-001), `docs/harness/KNOWN_ISSUES.md` (KI-023, KI-024)
- Deliverables: `loadtest/RESULTS.md`
- Verification: smoke exit 0 (92 req, 0 fail, chat p95 2300 ms); load exit 1 (22,367 req, 9 fail, 10.65 RPS, chat p50 1900 / p95 3900 ms > 3000 gate). No real OpenAI call. Prometheus not run
- Issues found: KI-023 (5 stall windows push chat p95 over gate; cause unproven, embedding-in-API suspected, KI-011), KI-024 (9 `http 0` failures)
- Follow-up: decide rerun with Locust on another machine vs `system-architect` on embedding offload
- Cost: 128,545 tokens / 51 tool uses / 3,329 s
### 2026-11-21 · rag-llm-engineer · T-027
- Work: run eval baseline, add results export to eval/
- Files: `eval/src/results-reporter.ts` (new), `eval/playwright.config.ts`, `eval/src/{types,db}.ts`, `eval/tests/rag-eval.spec.ts`, `eval/README.md`, `eval/results/2026-11-21-baseline-r{1,2}.{json,md}`
- Verification: 2 live runs; 0/9 pass (golden expectedDocumentIds stale after 2026-11-14 re-ingest), judge 0.911/0.944, mean tokens 8344/8082, p95 10840/11223 ms. PM re-ran `npx tsc --noEmit` OK
- Issues found: stale golden ids; scores don't separate hit/miss (KI-004 cutoff won't help); 300-char snippets cause repeated searches (`tools.py:23,34`); 4/9 cases answer without tools yet judge scores high; afterAll `console.table` prints only last case
- Follow-up: T-028
- Cost: 120378 tokens, 42 tool uses, 541 s

### 2026-11-21 · rag-llm-scientist · T-028
- Work: diagnose retriever/embedding/agent quality from T-027 evidence + code + offline probe; write improvement plan
- Files: `docs/RAG_IMPROVEMENT_PLAN.md` (new). PM added `eval/results/2026-11-21-probe/{probe,tok}.py` (scratchpad copy, key → env var) and fixed stale chunk counts in `eval/README.md`
- Verification: offline probe reproduced live `query_points` top-8 on 72/72 (as reported); n=9, unreviewed regex labels → directional only. No eval runs
- Issues found: KI-025..KI-029 (stale golden ids, judge blind to grounding, e5 512-token truncation, 300-char snippets, BM25 hurts Korean hybrid); GPT paper never says "GPT" so BERT outranks it
- Follow-up: plan §4 experiment order, starting with eval fixes E1-E6
- Cost: 113359 tokens, 41 tool uses, 897 s
### 2026-11-21 · rag-llm-engineer · T-030
- Work: eval v2 harness: `EvalCase` schema, title→document_id resolution from `document_progress_status` (unresolved/ambiguous = case error), recall/precision from citations, judge default `gpt-6.2-sol` (JUDGE_MODEL override) scoring correctness + groundedness with retrieved snippets, behavior/tool assertions (expected/forbidden tools, expectedArgs with safe arithmetic parser, maxToolCalls, no_search/web_search/not_in_docs), tool sequence per case in results, `EVAL_DATASET`, per-dataset MD table
- Files: `eval/src/{types,metrics,judge,db,api,results-reporter}.ts`, `eval/tests/rag-eval.spec.ts`, `eval/tests/metrics.unit.spec.ts` (new), `eval/README.md`, `eval/.env.example`
- Deliverables: the files above
- Verification: PM re-ran `npx tsc --noEmit` OK and `metrics.unit.spec.ts` 3/3 pass; PM confirmed `gpt-6.2-sol` is listed by /v1/models for the key. Agent-reported 2-case smoke: tool case pass, en-rag case fail (agent answered without search_documents)
- Issues found: citations = all chunks returned by search_documents that turn (agent_orchestrator.py:263), 300-char snippets; `golden-dataset.json` kept (loadtest/core/config.py reads it); maxElapsedMs/maxTotalTokens no longer asserted; unresolved-title path untested
- Follow-up: T-031 full run
- Cost: 113,439 subagent tokens, 29 tool uses, 322 s

### 2026-11-21 · rag-llm-scientist · T-029
- Work: 10 sourced source docs (5 EN, 5 KO; 2025-2026 events) + 110 eval cases in the v2 schema
- Files: `eval/test-data/v2/*.md` (10), `eval/fixtures/v2/{ko-rag,en-rag,ko-nonrag,en-nonrag,tool}.json`
- Deliverables: ko-rag 30, en-rag 30, ko-nonrag 15, en-nonrag 15, tool 20 (PM re-counted; JSON loads)
- Verification: agent-reported json.tool valid, ids unique, titles resolve, sourceUrls present. Nothing run against the live API
- Issues found: facts fetched via a summarizing WebFetch, most single-source (World Cup final, KBO MVP, Seoul mayor, vote count cross-checked); several unverifiable facts dropped (listed in report)
- Follow-up: T-031 ingest + run
- Cost: 103,708 subagent tokens, 37 tool uses, 537 s

### 2026-11-21 · rag-llm-engineer · T-031
- Work: ingested 10 v2 docs into `rag_eval_v2` (`npm run ingest:v2`, idempotent), ran full v2 baseline (110 cases, judge gpt-6.2-sol, chat gpt-4o-mini, 1 run)
- Files: `eval/scripts/ingest-v2.ts`, `eval/src/db.ts`, `eval/package.json`, `eval/tsconfig.json`, `eval/README.md`, `eval/results/2026-11-21-baseline-v2.{json,md}`
- Verification: 110/110 case records, 0 errored, 36 pass; `npx tsc --noEmit` OK; unit 3/3. PM re-ran tsc + unit before PR #7
- Issues found: only 24/60 RAG cases call search_documents (rest tavily) → P20; 8 nonrag forbidden tavily, 3 over maxToolCalls → P21; 2 calc arg errors → P22; precision ceiling ~1/7 on 15-chunk collection → P23 (threshold decision open)
- Follow-up: 2 more v2 runs for variance; A1 force-search experiment
- Shipped: PR #7 (harness), PR #8 (baselines), docs PR (plan + harness docs)

### 2026-11-26 · frontend-developer + frontend-code-reviewer · T-032
- Work: D-015 recorded, `.claude/.rules/design.md` points at `.claude/design/DESIGN-spotify.md`; whole SPA re-themed dark (semantic `@theme` tokens, `btn-*`/`field` utilities in `index.css`, className-only changes in 19 files)
- Files: `frontend/src/**`, `docs/harness/DESIGN_GUIDELINES.md`, `.claude/.rules/design.md`, `docs/harness/DECISION_LOG.md`
- Verification: build + lint OK (developer, reviewer, and main session re-run); Playwright screenshots against mocked API, backend not running
- Review: CR-011 PASS_WITH_NOTES; KI-030 (drop-zone border contrast) fixed by main session
- Follow-up: unused `StatusBadge.tsx`; sidebar not collapsing on mobile; sub-44px touch targets (pre-existing)

### 2026-11-26 · main session (user-directed) · T-033
- Work: multi-turn memory via LangGraph `AsyncPostgresSaver` (thread_id=chat_id) + `SummarizationMiddleware`; Alembic excludes checkpoint tables
- Files: backend/app/services/agent/agent_orchestrator.py, dependencies/clients.py, dependencies/services.py, main.py, core/constants.py, migrations/env.py, pyproject.toml, uv.lock, tests/services/agent/test_agent_orchestrator.py, docs/ARCHITECTURE.md
- Verification: `uv run pytest -c pyproject.toml -q` → 102 passed / 2 failed (stale warmup tests, removed in T-038); live 2-turn round-trip on real AsyncPostgresSaver (no LLM) OK; `alembic check` → no new operations
- Issues found: CR-012 F1 (failed turn leaves dangling tool_calls) — fixed in T-038
- Follow-up: E2E in T-041
- Cost: n/a (main session)

### 2026-11-26 · backend-code-reviewer · T-034
- Work: full backend review incl. T-033 → CR-012 CHANGES_REQUESTED (F1 blocker, F2 major, F3–F9 minor)
- Deliverables: CR-012, KI-031..039
- Verification: pytest 102 passed / 2 failed (stale tests); no EXPLAIN (postgres MCP down)
- Issues found: KI-031..039
- Follow-up: T-038
- Cost: 102256 tokens / 12 tool uses / 131.8s

### 2026-11-26 · frontend-code-reviewer · T-035
- Work: full frontend review → CR-013 CHANGES_REQUESTED (F1 blocker invalidate loop, F2–F6 major, F7–F14 minor)
- Deliverables: CR-013, KI-040..042
- Verification: `npm run build` OK, `npm run lint` clean; code tracing, no browser run
- Issues found: KI-040..042
- Follow-up: T-039, T-040
- Cost: 74162 tokens / 7 tool uses / 66.4s

### 2026-11-26 · system-architect · T-036
- Work: architecture review LLM ↔ backend ↔ frontend; 9 ranked findings; SYSTEM_ARCHITECTURE.md synced incl. T-033; D-016 proposed
- Files: docs/harness/SYSTEM_ARCHITECTURE.md, docs/harness/DECISION_LOG.md
- Verification: code reading only; nothing run
- Issues found: failed-turn thread corruption, shared session in parallel tools, KI-010 pool exhaustion, unpruned checkpoints, concurrent-send race, unused max_tokens, summarization cost, no history endpoint
- Follow-up: D-016 accepted by PM with Redis-lock amendment; fixes in T-038/T-040
- Cost: 119740 tokens / 17 tool uses / 154.7s

### 2026-11-26 · ux-designer · T-037
- Work: UX audit of the SPA → 17 findings (P0×3, P1×7, P2×7)
- Verification: code-only audit, no Playwright run
- Issues found: in report (no owned docs)
- Follow-up: T-039, T-040
- Cost: 53314 tokens / 4 tool uses / 30.8s

### 2026-11-26 · backend-developer + backend-code-reviewer · T-038
- Work: D-016 all-or-nothing turn (thread rollback incl. cancellation, shielded), Redis per-chat lock → 409, per-tool DB sessions, aprune keep_latest, ChatOpenAI max_tokens/timeout/max_retries, summarization 30k trigger on gpt-4o-mini with usage callback, `GET /chats/{id}/messages`, stale tests removed, INFO logs without args/email, conninfo via make_conninfo, lifespan AsyncExitStack
- Files: backend/app/** (agent_orchestrator.py, tools.py, chat_repository.py, chats.py, responses.py, exceptions/chat.py, redis_client.py, dependencies/*, chat_model_config.py, main.py, core/constants.py), backend/tests/**, docs/harness/API_CONTRACTS.md, docs/ARCHITECTURE.md
- Verification: developer + PM: `uv run pytest -c pyproject.toml -q` → 125 passed, then 129 passed / 0 failed after CR-014 revision; ruff check + format --check clean
- Review: CR-014 PASS_WITH_NOTES (F1 cancel-path rollback, F6 lifespan → fixed with tests, PM sign-off per reviewer)
- Issues found: KI-043..051 (minor/deferred)
- Follow-up: T-041 E2E
- Cost: dev 186147 tokens / 38 tool uses / 545.8s + revision 194814 / 5 / 70.7s; reviewer 100324 / 17 / 149.0s

### 2026-11-26 · frontend-developer + frontend-code-reviewer · T-039, T-040
- Work: T-039 non-chat fixes (status-query loop, per-file uploads, per-row delete + InlineConfirm, logout cache clear, apiFetch headers/detail, .md/.txt only, mobile drawer, 44px targets, named exports, safeHttpUrl); T-040 chat (URL chat id + history hydration, error/Retry/409, abort on New chat, ThinkingIndicator, IME-safe Enter, safe citations); CR-015 follow-ups (id fallback, stable history ids, no navigate after unmount, no cache write after logout, poll retry, InlineConfirm focus/color, drawer label)
- Files: frontend/src/**, docs/harness/DESIGN_GUIDELINES.md
- Verification: developer + PM: `npm run build` OK, `npm run lint` clean, 0 `export default`; developer Playwright with stubbed API (backend down); follow-ups not browser-checked
- Review: CR-015 PASS_WITH_NOTES; PM sign-off per reviewer
- Issues found: KI-052..056; open: global 401 (CR-013 F10), drawer focus trap
- Follow-up: T-041 E2E
- Cost: T-039 149347 tokens / 29 / 333.6s; T-040 119734 / 24 / 291.1s + follow-up 145086 / 32 / 92.1s; reviewer 97341 / 9 / 131.0s

### 2026-11-27 · qa-engineer · T-041
- Work: E2E on real API + real OpenAI with test session bypass. QA-002: 8 PASS, 1 PARTIAL (failed turn forced only pre-LLM), KI-057 critical (Redis password not passed → every send 500 on stock Redis). QA-003 re-check on stock Redis: 5/5 PASS
- Deliverables: QA-002, QA-003, KI-057..059, screenshots `.playwright-mcp/qa00{2,3}-*.png`
- Verification: Playwright MCP exploratory (no spec file); 11 + 3 billed turns; turn latency 1.0–9.7 s; cleanup re-queried to 0 rows
- Issues found: KI-057 (closed), KI-058 (closed), KI-059 (partly closed: empty chat row after failed first turn, orphan progress rows)
- Follow-up: none for this scope
- Cost: QA-002 118068 tokens / 69 tool uses / 427.9s; QA-003 125655 tokens / 76 tool uses / 585.9s (as reported for the resumed run)

### 2026-11-27 · backend-developer + frontend-developer · T-038, T-040 (QA revisions)
- Work: BE: Redis password passed, generic English chat error messages without ids (KI-057, KI-058). FE: draft restored after failed send, input hidden on unavailable chat, fixed English error copy per status (KI-058/059)
- Verification: PM re-run `uv run pytest -c pyproject.toml -q` → 131 passed / 0 failed, ruff clean, live ping to stock Redis OK; `npm run build` + `npm run lint` OK; QA-003 PASS
- Cost: BE 201183 tokens / 6 / 47.6s; FE 156501 / 6 / 67.9s

### 2026-11-28 · frontend-developer · T-044
- Did: added `components/chat/Markdown.tsx` (react-markdown ^10.1.0 + remark-gfm ^4.0.1, Tailwind token-based components map, links via `safeHttpUrl`, `_blank` + noopener); MessageBubble renders assistant content through it, user stays plain `whitespace-pre-wrap`; `min-w-0` on wrapper. No rehype-raw / dangerouslySetInnerHTML.
- Verification: build + lint pass (PM re-ran: build OK, 489 kB / 148.7 kB gzip; lint clean). No browser check, no tests (no FE test runner).
- Cost: 34476 tokens, 7 tool uses, 55 s

### 2026-11-28 · frontend-code-reviewer · T-044
- Did: reviewed T-044 diff → CR-018 PASS_WITH_NOTES, no blockers. F1 long tokens overflow assistant bubble (pre-existing), F2 `ol` ignores `start`, F3 nit inline/fenced code style override; `img` unmapped (external image load).
- Verification: code review only; relied on PM build/lint run.
- Cost: 34342 tokens, 3 tool uses, 24 s

### 2026-11-28 · frontend-developer · T-044 (revision)
- Did: CR-018 F1 `break-words` on assistant bubble; F2 `ol` passes `start`; `img` mapped to alt text only (no external image load). F3 skipped (would add code).
- Verification: build + lint pass as reported; no browser check.
- Cost: 31667 tokens, 2 tool uses, 20 s

### 2026-11-28 · frontend-code-reviewer · T-044 (re-review)
- Did: CR-018 re-review PASS; F1, F2, img closed; F3 deliberately skipped; no new findings.
- Verification: code review only; PM re-ran build (OK) + lint (clean).
- Cost: 29634 tokens, 4 tool uses, 8 s
### 2026-11-28 · frontend-code-reviewer · T-049
- Work: reviewed T-048 streaming UI
- Files: `docs/harness/CODE_REVIEW_LOG.md` (CR-019)
- Deliverables: CR-019 PASS_WITH_NOTES, no blocking items
- Verification: `npm run build` OK, `npm run lint` clean; byte-offset split fuzz of `sse.ts` (CRLF, Korean, multi-line data) 0 mismatches (scratch, as reported). Live nginx stream, screen reader, render profiling not run
- Issues found: F1 id swap remounts bubbles/scroll jump on done; F2 per-token re-render of all bubbles; F3 aria-busy support varies; F4 `proxy_buffering off` redundant; F5 stream error status 200
- Follow-up: frontend-developer revises F1 + F4; F2/F3/F5 accepted as notes
- Cost: 52063 tokens / 9 tool uses / 84s

### 2026-11-28 · frontend-code-reviewer · T-049 (re-review)
- Work: re-reviewed CR-019 F1/F4 fixes
- Files: `docs/harness/CODE_REVIEW_LOG.md` (CR-019 re-review)
- Deliverables: PASS, no blocking items
- Verification: `npm run build` OK, `npm run lint` clean (as reported). Live nginx stream not run
- Issues found: none new
- Follow-up: manual check that tokens arrive incrementally through the frontend container
- Cost: 34515 tokens / 4 tool uses / 21s

### 2026-11-28 · backend-code-reviewer · T-047
- Work: reviewed T-046 SSE endpoint
- Files: `docs/harness/CODE_REVIEW_LOG.md` (CR-020)
- Deliverables: CR-020 CHANGES_REQUIRED
- Verification: repro with real Starlette 1.3.0 StreamingResponse + anyio 4.13.0 (scratch scripts): after disconnect, rollback and lock delete do not complete; with `anyio.CancelScope(shield=True)` they do (as reported). pytest/ruff not re-run by reviewer
- Issues found: F1 major (cleanup cancelled by anyio scope), F2 test gap (fake cleanup never awaits); minor: body iterator not aclosed on disconnect (GC finalizer), each disconnect logs ERROR+traceback
- Follow-up: backend-developer revises F1/F2
- Cost: 65422 tokens / 14 tool uses / 129s

### 2026-11-28 · backend-code-reviewer · T-047 (re-review)
- Work: re-reviewed CR-020 F1/F2 fixes
- Files: `docs/harness/CODE_REVIEW_LOG.md` (CR-020 re-review)
- Deliverables: PASS_WITH_NOTES, no blocking items
- Verification: scratch repro `starlette_fix.py` with real `_shielded` → rollback + lock delete complete; `PYTHONPATH=. uv run pytest -q` 176 passed; removing the CancelScope line fails 2 tests (restored) (as reported). Live Redis/Postgres/OpenAI/nginx not run
- Issues found: anyio is a transitive dep imported directly (optional `uv add anyio`); stuck Redis/DB during shielded cleanup would delay shutdown
- Follow-up: none blocking
- Cost: 40969 tokens / 9 tool uses / 59s

### 2026-11-28 · system-architect · T-045
- Work: approved PM's SSE streaming contract with amendments (lock owned/released by the stream generator, TTL ceiling if client drops before first chunk; explicit `stream_usage=True` on ChatOpenAI); recorded D-018
- Files: `docs/harness/DECISION_LOG.md` (D-018), `docs/harness/API_CONTRACTS.md` (endpoint row, SSE note, change history)
- Deliverables: D-018 (PM accepted 2026-11-28)
- Verification: docs only; checked installed FastAPI 0.136.3 / Starlette 1.3.0 / uvicorn source for session lifetime and disconnect handling (as reported). No tests run
- Issues found: streamed calls log status 200 and header-time duration in ApiCallLogMiddleware (known limit in D-018)
- Follow-up: T-046 must test disconnect → rollback through the real middleware stack
- Cost: 55606 tokens / 13 tool uses / 145s

### 2026-12-18 · backend-code-reviewer · T-051
- Work: whole-repo design-quality review of `backend/app` (readability, reusability, architecture, OOP)
- Files: none edited (read-only)
- Deliverables: 25 ranked findings in the session report → board tasks T-052..T-055
- Verification: static read only; ruff/pytest not run; graph index stale, findings checked against source. Main session re-checked 4 hard violations via grep/sed
- Issues found: none filed as KI (design debt tracked as T-052..T-055)
- Follow-up: backend-developer T-052 first
- Cost: 123357 tokens / 17 tool uses / 57s

### 2026-12-18 · frontend-code-reviewer · T-051
- Work: whole-repo design-quality review of `frontend/src`
- Files: none edited (read-only)
- Deliverables: 20 ranked findings in the session report → board tasks T-056..T-058
- Verification: static read only; build/lint not run
- Issues found: none filed as KI. Finding #18 (Korean comment in `EditCollectionForm.tsx:51` "breaks English-only convention") not adopted: CLAUDE.md says comments are Korean
- Follow-up: frontend-developer T-056 first
- Cost: 80639 tokens / 6 tool uses / 33s

### 2026-12-18 · backend-code-reviewer · T-060
- Work: review of T-059 mock + container setup
- Files: e2e/mock/*, service-docker-compose.yaml (read-only)
- Deliverables: CR-021
- Verification: `PYTHONPATH=. uv run pytest ../../e2e/mock -q` → 12 passed; live uvicorn + ChatOpenAI repro: default stream parses, stream-cut → APIConnectionError in 0.01s (no hang), llm-500 → error 1.2s. compose config / image build not run (docker down)
- Issues found: CR-021 F1–F5 (minor, none blocking)
- Follow-up: backend-developer revision 2 (F1, F2, mock port); F4 → T-062
- Cost: 79789 tokens / 15 tool uses / 245103 ms

### 2026-12-18 · backend-code-reviewer · T-060 (re-review)
- Work: re-review of T-059 revision 2
- Files: e2e/mock/docker-compose.e2e.yaml, e2e/mock/test_mock_llm.py
- Deliverables: CR-022
- Verification: offline merged `docker compose ... config` (env merge checked by key name); pytest e2e/mock → 13 passed. Image build/run not run (docker down)
- Issues found: CR-022 N1 (minor, port bind), N2 (nit, Compose >= 2.24)
- Follow-up: N1/N2 → T-062
- Cost: 59732 tokens / 6 tool uses / 36215 ms

### 2026-11-14 · frontend-developer · T-012
- Work: non-root frontend container (node 24 build → nginx-unprivileged uid 101 :8080, /api/ → api:8000 proxy, SPA fallback, cache headers, client_max_body_size 50m as an estimate)
- Files: `frontend/Dockerfile`, `frontend/nginx.conf`, `frontend/.dockerignore`
- Deliverables: the files above
- Verification: `npm run build` passed (as reported). `docker build` not run (Docker daemon down)
- Issues found: nginx resolves `api` at startup → compose depends_on needed; `export default` rule violations in `UploadZone.tsx` and `DocumentUpload.tsx` (pre-existing code)
- Follow-up: T-014 review; the compose `frontend` service is in T-011 (blocked at the time)

### 2026-11-14 · frontend-developer · T-021
- Work: KI-018 fix — resolver 127.0.0.11 + `proxy_pass $api_upstream$request_uri`
- Files: `frontend/nginx.conf`
- Deliverables: the file above
- Verification: `npm run build` passed (as reported). `nginx -t` and runtime not run
- Issues found: none
- Follow-up: T-023 review

### 2026-12-18 · frontend-developer · T-068
- Did: frontend/Dockerfile:10 `nginx-unprivileged:1.28.0-alpine` → `1.30.6-alpine` (newest stable unprivileged tag; mainline 1.31.7 same patch level). nginx.conf unchanged. Ran the T-012/T-021 runtime checks on throwaway `t045-*` containers, then removed them.
- Verification: `npm run build` OK; `docker build` OK; `nginx -t` OK, `nginx/1.30.6`; standalone (no api): uid 101, :8080, `/` 200, SPA route same body 200, `/api/*` 502 and nginx stays up; on the stack network `/api/v1/auth/me` 401 from the live api. PM re-ran build + `nginx -t` + `id -u` = 101.
- Open: 1.30.6 lacks the 1.30.7–1.30.9 advisories (incl. the resolver use-after-free, which applies to our `resolver` line). `nginxinc/nginx-unprivileged` has no 1.30.9 yet; official `nginx:1.30.9-alpine` exists (PM checked Docker Hub). Stack containers were recreated by someone else during the run.
- Cost: 47823 tokens, 11 tool uses, 140 s

### 2026-12-18 · backend-code-reviewer · T-069
- Did: backend security audit → CR-025 CHANGES_REQUESTED; KI-100..107. High: no per-user ownership on collections/documents/tool search (KI-100), no content size cap or rate limit (KI-101). Medium: public /docs,/openapi,/metrics (KI-102), pip-audit 160 advisories in 18 pkgs incl. authlib/starlette/cryptography/aiohttp/urllib3 (KI-103), `email_verified` unchecked (KI-104), cookie flags (KI-105). Low: plaintext session tokens + no purge/PKCE (KI-106), raw tool errors to LLM, http arXiv (KI-107).
- Verification: code review + curl to live api for /docs,/metrics and CORS preflight; pip-audit run; git history secret scan clean; image runs uid 10001. No exploit against live data.
- Cost: 90232 tokens, 17 tool uses, 126 s

### 2026-12-18 · frontend-code-reviewer · T-070
- Did: SPA + nginx security audit → CR-026 PASS_WITH_NOTES; KI-110..114. Medium: no security headers (KI-110), react-router 7.17.0 high advisory (SSR/open-redirect, not reachable; KI-111). Low: server_tokens, XFF/Host forwarding (KI-112), 21 dev-tree advisories incl. vite dev-server RCE not shipped (KI-113), SESSION_COOKIE_SECURE (KI-114 = KI-105).
- Verification: static read + `npm audit` (prod and full); dist has 0 .map files. No running-container `curl -I`.
- Cost: 43558 tokens, 5 tool uses, 145 s

### 2026-12-18 · system-architect · T-071
- Did: compose/network exposure audit; D-019 PROPOSED (D-017/D-018 already taken). PM recorded KI-120..129. Critical: Kafka PLAINTEXT on 0.0.0.0, Kafka UI no login + unmaintained, Redis 4-char pw. High: Redis Insight no login, Grafana admin/admin, weak Postgres/Qdrant secrets on 0.0.0.0, plain-HTTP app (remote Google OAuth impossible). Options: loopback + `ssh -L` (recommended), Tailscale, TLS reverse proxy; app shape A (SSH-only) / B (Tailscale serve) / C (public Caddy+domain).
- Verification: probes against the local stack only (`/api/clusters` 200, `/api/databases` 200, Qdrant no-key 401, api /docs /metrics 200); secret lengths only, values not printed. No compose edits.
- Cost: 67372 tokens, 19 tool uses, 214 s

### 2026-12-18 · frontend-code-reviewer · T-075 (review T-068)
- Did: CR-027 PASS_WITH_NOTES on Dockerfile:10 bump. Recommends keeping `nginx-unprivileged:1.30.6-alpine` and bumping to 1.30.9 when published rather than hand-rolling non-root on official `nginx:1.30.9-alpine`; resolver UAF exposure low (Docker embedded DNS). Node build stage 24.8.0 behind 24.24.0 (build-only, non-blocking).
- Verification: diff read; `docker run nginx:1.30.9-alpine nginx -v` = 1.30.9; relied on dev + PM runtime runs.
- Cost: 35127 tokens, 2 tool uses, 50 s

### 2026-12-18 · frontend-developer · T-073
- Did: new frontend/security-headers.conf (CSP `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: https://*.googleusercontent.com; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'`, nosniff, Referrer-Policy, Permissions-Policy, all `always`) included in `/assets/`, `= /index.html`, `/`; COPY in Dockerfile:12; `server_tokens off`; `X-Forwarded-For $remote_addr`; react-router-dom 7.18.8; `npm audit fix` (vite 8.0.12→8.4.4; transitive dev majors file-entry-cache/flat-cache/keyv/minimatch).
- Verification: build+lint OK; docker build + `nginx -t` OK; `curl -sI` on /, /index.html, /assets/*.js, SPA route, 404 → all headers, no version; /api 401 via proxy; Playwright /login no CSP violations. PM re-run build+lint OK, `npm audit` 0. Logged-in page with avatar not tested.
- Cost: 50777 tokens, 18 tool uses, 259 s

### 2026-12-18 · frontend-code-reviewer · T-077 (review T-073)
- Did: CR-028 PASS_WITH_NOTES. CSP traced safe for logged-in pages (no inline styles/scripts, markdown img = alt text, avatar host covered, only same-origin fetch). Prod lockfile change only react-router(-dom) 7.18.8 + set-cookie-parser 2.7.3. KI-115 (XFF/real_ip once behind a D-019 proxy), KI-116 (/api responses lack nosniff).
- Verification: code + dist trace; no logged-in browser run; relied on PM build+lint.
- Cost: 46459 tokens, 5 tool uses, 40 s

### 2026-12-18 · backend-developer · T-074
- Did: KI-101 `INGEST_CONTENT_MAX_CHARS`=250,000 → 422 (config.py:30-34, requests.py:88-89; lowered from brief's ~5M because the whole text is one Kafka message, producer cap 1 MiB); KI-104 `email_verified` must be True → 403 `EmailNotVerifiedError`; KI-105 `oauth_state` max_age 600; KI-102 `API_DOCS_ENABLED` (default true) → openapi_url=None; KI-103 uv.lock: authlib 1.9.12, joserfc 1.8.0, starlette 1.10.0, cryptography 51.0.1, aiohttp 3.14.5, urllib3 2.8.1 + others; langgraph-sdk held at 0.4.15 (0.4.16+ adds new native dep meteorjson). ARCHITECTURE.md config + API_CONTRACTS updated.
- Verification: TDD +9 tests; pytest 163 passed; ruff check + format clean (dev and PM re-run, dummy env). pip-audit 160 advisories/18 pkgs → 46/2 (pillow needs fastembed 0.10 — skipped, may change embeddings; orjson no fix). authlib 1.9 `authorize_access_token` callback not exercised.
- Cost: 100346 tokens, 50 tool uses, 813 s

### 2026-12-18 · backend-code-reviewer · T-078 (review T-074)
- Did: CR-029 PASS_WITH_NOTES. KI-102/104/065 correct; fastapi 0.136.3 + starlette 1.10.0 + Authlib 1.9.12 pairing OK (httpx2 in lock). KI-130: 250k control chars serialize to 1.5 MB → passes 422 check, publish fails → 500; KI-131: status row created before publish → orphan pending row; KI-132: 403 unverified-email shown as raw JSON on the callback.
- Verification: code + venv metadata + measured serialization; no real Google callback; relied on PM pytest/ruff.
- Cost: 49221 tokens, 12 tool uses, 47 s

### 2026-12-18 · frontend-developer · T-079
- Did: Dockerfile:2 `node:24.24.0-alpine`; nginx.conf:23-24 `X-Content-Type-Options nosniff always` in `/api/` (backend sends none); ARCHITECTURE.md:67 headers/server_tokens/XFF note.
- Verification: build + lint OK; docker build + `nginx -t` OK; t056 container on stack network: GET /api/v1/auth/me 401 with exactly one nosniff, / 200 with CSP. Container/image removed.
- Cost: 38515 tokens, 5 tool uses, 55 s

### 2026-12-18 · frontend-code-reviewer · T-082 (review T-079)
- Did: CR-030 PASS; KI-116 fully fixed (one nosniff on /api, no inheritance loss); ARCHITECTURE.md:67 accurate.
- Verification: diff read; relied on dev build/lint/docker evidence.
- Cost: 35483 tokens, 3 tool uses, 17 s

### 2026-12-18 · backend-developer · T-080
- Did: KI-130 document_service.py:62-80 builds+serializes the event before `create()`; over `KAFKA_MAX_REQUEST_SIZE_BYTES` (1,048,576, new constant used by producer and check via `exceeds_max_request_size`, kafka_client.py:13,34) → 422 `DocumentTooLargeError`. KI-131 document_service.py:90-104 publish failure logs, deletes the row, re-raises (500). API_CONTRACTS documents row updated.
- Verification: TDD +3 service tests (2 failed first); pytest 166 passed; ruff check + format clean (dev and PM re-run, dummy env).
- Open: endpoint docstring lacks the new 422; config.py:30-33 comment still says 4 bytes/char worst case.
- Cost: 64748 tokens, 15 tool uses, 146 s

### 2026-12-18 · backend-code-reviewer · T-081 (review T-080)
- Did: CR-031 PASS_WITH_NOTES; KI-130/131 fixed (size calc matches aiokafka `estimate_size_in_bytes`, broker cap above it; create commits before publish, delete on same session OK). KI-133 Minor: unguarded cleanup, CancelledError skips delete, timeout-after-write deletes row (worker tolerates). KI-134/135 doc-comment leftovers.
- Verification: code trace incl. aiokafka source; no broker run; relied on PM pytest/ruff.
- Cost: 48846 tokens, 6 tool uses, 38 s

### 2026-12-18 · backend-code-reviewer · T-072
- Did: image inventory + `docker scout cves` on all compose/Dockerfile images and the two locally built ones; recorded by PM as KI-136 (all images have fixable C/H; grafana 12.0.0 worst 28/109) and KI-137 (running frontend still nginx 1.28.0). Recommended pins = running versions (postgres 18.4→18.7, redis 8.8.0 digest, qdrant v1.18.3, kafka 4.3.2, redisinsight 3.12.0 unverified), kafbat/kafka-ui v1.5.1 replaces abandoned provectuslabs v0.7.2.
- Verification: docker scout without login; recommended tags not rescanned; cadvisor/postgres-exporter tags not queried.
- Cost: 50013 tokens, 14 tool uses, 1335 s

### 2026-12-18 · backend-developer · T-083
- Did: pinned all compose images (system: postgres 18.7, redis 8.8.6, redisinsight 3.4.2→3.12.0, qdrant v1.18.3, kafka 4.3.2, kafka-ui v0.7.2 same digest; monitoring: prometheus v3.17.0, grafana 12.4.17, loki 3.6.23, alloy v1.19.2, postgres-exporter v0.21.1, redis_exporter v1.89.0, kafka-exporter v1.12.0, cadvisor v0.55.1, node-exporter v1.13.1); backend base `uv:0.14.0-python3.13-trixie-slim`.
- Verification: `compose config -q` on 3 files (scratch copies with empty env files — none in worktree); all 16 pulls; promtool SUCCESS; `loki -verify-config` + `alloy validate` exit 0; throwaway containers of postgres/redis/qdrant/kafka/redisinsight/kafka-exporter answered; backend image build, uid 10001, imports main + ingest_worker. Scout C+H postgres 87→46, redis 39→6, uv 67→17, grafana 149→19. Running stack untouched. Grafana provisioning + live exporter scrapes not run.
- Open: postgres-exporter `DATA_SOURCE_URI` deprecated (removed in v0.22, use `--datasource.uri`); RedisInsight volume upgrade is one-way.
- Cost: 73032 tokens, 27 tool uses, 625 s

### 2026-12-18 · backend-code-reviewer · T-084 (review T-083)
- Did: CR-032 PASS_WITH_NOTES. PG18 mount layout OK, prometheus.yml has nothing removed in 3.17, grafana provisioning trivially compatible, trixie wheels OK. KI-138 postgres-exporter DATA_SOURCE_URI deprecated (ran v0.21.1 throwaway), KI-139 kafka-exporter `--kafka.version=3.9.0` vs broker 4.3.2 (pre-existing).
- Verification: config/release-note read + one throwaway container; no live scrapes, no RedisInsight 3.12 on the old volume.
- Cost: 44083 tokens, 5 tool uses, 40 s

### 2026-12-18 · pm · T-068..T-084 close-out
- Did: final re-runs on the whole tree.
- Verification: compose config -q system/service/monitoring OK (scratch copies with empty env files); frontend `npm run build` + `npm run lint` OK; `docker build frontend` → `nginx -t` OK, uid 101, nginx/1.30.6; backend pytest 166 passed, ruff check + format clean (after T-080; T-083 changed no Python).
- Cost: n/a
