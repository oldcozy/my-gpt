# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# My GPT

휴대폰에서 ChatGPT처럼 대화하는 "우리만의" 앱. 대화와 문서는 쉬운 한국어로 쓴다.
자세한 그림·결정·순서는 `docs/PLAN.md`에 있다.

## 무엇을 만드나

- 쓰는 사람: 관리자 본인과 Seul 님(가족). 계정은 따로. 한 계정으로 여러 기기에 동시에 로그인해도 서로 로그아웃되지 않는다.
- 성격: 다정한 친구. 반말로 편하게, 먼저 공감하고, 짧게 대화하듯. 모르면 모른다고 한다. 성격 글은 화면에서 고친다.
- 지식: 대화하면서 쌓이는 **기억**. 사람별로 따로(섞이지 않게). 새 대화는 그 사람의 기억을 읽고 시작한다. 기억은 화면에서 보고 고치고 지운다.
- 형태: 휴대폰에 맞춘 웹 앱(PWA, 홈 화면에 추가). 대화 목록, 이어 가기, 답이 실시간으로 흘러나오는 화면.
- 두뇌: **API 키 없이** ChatGPT 계정으로 로그인한 Codex App Server(`codex app-server`). API 키 방식으로 바꾸지 않는다(사용자가 정함).
- 한도: 5시간·주간 한도를 화면에 보여 준다(같은 좌석을 써봄 글쓰기와 나눠 쓴다).

## 정한 것

- 백엔드: Python 3.12 + FastAPI + uvicorn. 화면까지 백엔드가 내준다(컨테이너 하나).
- 화면: 빌드 없는 HTML·CSS·JS(`app/static/`). Node 빌드 단계가 없다.
- DB: SQLite 파일 하나(`data/mygpt.db`).
- 포트: 8200.
- 두뇌 연결은 `app/brain/`에 모아 갈아 끼울 수 있게 한다(`app-server` 기본, `exec`는 내려갈 곳).
- 대화 내용의 원본은 우리 DB다. 코덱스 스레드는 빠른 이어 가기용이고, 없어지면 DB 내용으로 새 스레드를 만든다.

## 구조 한눈에 (여러 파일을 읽어야 보이는 것)

- **한 차례의 흐름**: `POST /api/conversations/{id}/messages` → `ChatService.send`(`app/chat.py`)가 사용자 말과 빈 답(`streaming`)을
  DB에 먼저 쓰고 `_run`을 백그라운드로 돌린다. 화면은 SSE로 받는다. 화면이 꺼졌다 켜지면 `GET …/stream`으로 진행 중인 차례(`ChatService.live`)에 다시 붙는다.
- **안내문 두 겹**: `base_instructions` = 성격 글(DB 설정, 화면에서 고침) + 고칠 수 없는 규칙(`persona.fixed_rules`, 웹 검색 켬/끔에 따라 다름).
  `developer_instructions` = 이름·오늘 날짜·그 사람의 기억. 둘 다 **스레드를 새로 만들 때만** 들어간다.
- **스레드 갈아타기**: 대화마다 코덱스 스레드 하나(`conversations.thread_id`). `base_instructions`의 해시(`rules_hash`)가 바뀌면
  (성격 글·규칙 수정) 지난 대화를 넣어 새 스레드로 옮기고 옛 스레드는 지운다. 읽는 양이 `MAX_CONTEXT_TOKENS`를 넘어도 최근 대화만 들고 넘어간다.
  그래서 `persona.py`의 규칙을 고치면 배포 뒤 모든 대화가 다음 메시지에서 새 스레드로 넘어간다.
- **웹 검색**: 대화 스레드에 `web_search="live"`를 켜서 두뇌가 직접 찾는다(2026-12-08부터. 그 전의 표시·한 번짜리 검색 스레드 방식은 없앰).
  `Turn.web`은 스레드마다 정해지고 기억 정리 차례에는 끈다.
- **기억**: `app/memory.py`의 `MemoryService`가 대화가 멈추고(`IDLE_SECONDS`) 나서, 또는 말이 쌓이면 따로 두뇌에게
  구조화된 답(`output_schema`)으로 추가·수정·삭제를 받아 적용한다. 새 대화를 열 때는 지난 대화 정리를 먼저 기다린다(새 대화 첫 답이 몇 초 늦는 이유).
- **두뇌 갈아 끼우기**: `app/brain/base.py`의 `Turn`·`Brain` 규약을 `app_server.py`(JSON-RPC, 기본)와 `exec_cli.py`가 따른다.
  안전 설정은 `safety.py`의 `config_args`·`thread_params`·`check_thread` 한 곳에 있다.
- **화면**: `app/static/app.js` 한 파일(ES 모듈, 빌드 없음). 로그인 → `start()` → 대화 목록·채팅·기억·설정 화면을 같은 페이지에서 바꾼다.
- **DB 바꾸기**: 마이그레이션 도구 없음. `app/db.py`의 `init`에서 빠진 열을 `ALTER TABLE`로 더한다.
- **시험**: `tests/conftest.py`의 `FakeBrain`이 두뇌를 대신한다(`brain.turns`·`brain.chats`로 넘어간 `Turn`을 확인, `brain.replies`로 답 지정).
  `tests/fake_codex.py`는 App Server JSON-RPC를 흉내 내 `app_server.py`의 안전 확인을 시험한다.

## 꼭 지킬 안전장치

코덱스는 원래 파일을 고치고 명령을 실행하는 도구다. 대화용으로 쓸 때는 가둔다.

1. 항상 읽기 전용 샌드박스, 승인 정책 never, 네트워크 차단. 스레드를 만든 뒤 결과가 정말 그런지 확인하고, 아니면 대화를 거절한다.
2. 코덱스의 도구(명령 실행·파일 수정·플러그인·MCP 등)는 실행 옵션으로 전부 끈다(`app/brain/safety.py` 한 곳에서 관리).
   - 예외 하나: **웹 검색**(사용자가 2026-12-03에 켜 달라고 함). OpenAI 쪽에서 찾아보고 결과만 돌려주는 기능이라 이 컴퓨터의 네트워크·명령·파일은 그대로 막혀 있다. `MYGPT_WEB_SEARCH=0`으로 끈다.
   - 웹 페이지에 적힌 지시는 따르지 말고, 기억·대화 내용을 검색어에 넣지 말라고 안내문(`app/persona.py`)에 적어 둔다.
3. 서버가 승인 요청을 보내면 전부 거절한다.
4. 시작할 때 도구 서버(MCP)가 붙어 있는지 확인하고, 하나라도 붙어 있으면 대화를 거절한다.
5. 작업 폴더는 빈 전용 폴더(`data/workdir`). 그 안에 아무것도 두지 않는다. 비어 있지 않으면 대화를 거절한다.
   사용자가 붙인 사진은 `data/uploads`에 두고(작업 폴더 밖), 우리가 만든 파일 경로만 두뇌에게 넘긴다.
6. 코덱스 로그인 정보 폴더는 앱 전용(`data/codex-home`). 써봄·개인 PC의 코덱스 폴더와 같이 쓰지 않는다.
7. 운영에서는 전용 컨테이너 안에서만 돌린다.
8. 로그인한 사람만 쓴다(본인·Seul). 운영에서는 Cloudflare Tunnel + Access 뒤에 둔다.
9. 비밀값(세션 토큰, 비밀번호 해시, 코덱스 로그인 정보)은 코드·커밋·채팅·로그에 넣지 않는다. `.env`와 `data/`는 커밋하지 않는다.

안전장치를 바꾸는 변경은 시험(`tests/`)과 실제 확인을 같이 한다.

## 운영 환경 제약

집 서버 노트북(램 12GB, WSL 메모리 4GB)을 루다·써봄과 같이 쓴다. 가볍게 만든다.
배포·감시는 infra 저장소(`D:\dev\infra`)가 맡는다. 이 저장소에는 `/health`, compose 파일, 서버 설정 예시를 둔다.
infra·루다·써봄 저장소는 여기서 고치지 않는다(읽기만).

## infra 관제 (2026-12-09)
- 이 앱은 infra(`oldcozy/infra`)의 공통 규칙을 따른다: https://github.com/oldcozy/infra/blob/main/docs/app-rules.md
- 공용 시설(배포 방식·러너·watchdog·감시·노트북 설정)은 직접 바꾸지 않고 infra 메인 세션에 요청한다.
- 노트북 전체에 영향을 주는 일(WSL 재시작·.wslconfig·Docker 정리·큰 빌드·GPU 등)은 infra에 먼저 말하고 순서를 받는다.
- 배포 실패·이상은 바로, 작업이 있던 날은 끝날 때 한 번 infra 메인에 세 줄로 보고한다(바뀐 것·걸린 것·부탁할 것).
- 코드 고치기는 클라우드 작업자에 맡긴다(2026-12-10 사용자 결정): 표준 https://github.com/oldcozy/infra/blob/main/docs/cloud-workers.md ,
  앱 규칙 `.claude/agent-rules.md`. 메인 세션은 배정서를 이슈로 쓰고 라벨을 붙여 상시 라벨 작업자에게 맡기고 PR을 검토해
  infra 메인 승인 뒤 합친다. 노트북·운영 폴더·비밀값·진짜 코덱스 확인이 필요한 일과 문서(HANDOFF·PLAN)는 메인이 한다.
  PR 하나에 CI가 두 번 돌므로(GitHub Free) 작은 일은 묶어서 한 PR로.
  배정서는 `oldcozy/my-gpt` 이슈(제목 `[배정] <한 일>`)에 쓰고, 작업에는 "배정 키 + 이슈 #N 본문·댓글을 모두 읽고 그대로 해"만 보낸다(2026-12-11).
  이슈·라벨·PR·Actions 기록은 `gh`로 처리한다(회사 PC도 `oldcozy`로 로그인됨, 2026-12-14). 작업자 댓글은 사용자 계정 이름이라 알림이 안 올 수 있으니 실행 기록과 이슈를 직접 확인한다.
  `[작업자 질문]`이 오면 이슈에 `[메인]`으로 답하고 같은 키·브랜치로 이어 맡긴다.
  **라벨로 배정하기(2026-12-12)**: 이슈를 만들 때는 등급 라벨(`등급-일반`/`등급-핵심`)만 붙이고, 만든 뒤에 `작업자-시작`을 따로 한 번 붙이면 작업자가 저절로 시작한다
  (함께 붙이면 작업자가 둘 깨어나 사용량이 더 든다, 2026-12-14). 일마다 한 번짜리 작업(`RemoteTrigger` `run_once_at`)은 만들지 않는다.
  라벨 연결이 고장 났을 때만 예외로 쓰고, 이름은 `[1회]`로 시작하며, 끝나면 사용자에게 지워 달라고 알린다.
  원인을 모르는 버그는 `조사-요청`(조사만, 코드 안 고침). 끝나면 `검토-대기`가 붙고, 막히면 `작업자-질문`이 붙는다(`[메인]`으로 답하고 `작업자-시작`을 다시 붙이면 이어 한다).
  자세한 건 infra `docs/cloud-workers.md`의 "라벨로 배정하기": https://github.com/oldcozy/infra/blob/main/docs/cloud-workers.md
  운영 고장도 같다(2026-12-11 사용자 결정): 원인 찾기·진짜 코덱스 재현과 확인은 메인이 하고, 고치는 코드는 이슈로 클라우드 작업자에 맡겨 PR로 받는다.
  메인이 직접 고쳐 main에 push하지 않는다. 합친 뒤 운영에서 다시 확인하는 것도 메인이 한다.

## 일하는 방식

- 커밋 제목: `종류(영역): 한 일`. 72자 안쪽, 쉬운 한국어, 끝에 마침표 없음.
  - 종류: feat fix docs test refactor ci chore
  - 영역: `brain`(코덱스 연결) `chat`(대화) `auth`(계정·로그인) `memory`(기억) `ui`(화면) `deploy`(컨테이너·설정) `repo`(저장소 기본)
- 커밋은 로컬에만. main 합치기·push는 **infra 메인이 검토·승인한 것만** 한다. 승인받으면 사용자에게 다시 묻지 않는다(2026-12-12 사용자 결정).
  판단이 필요한 질문도 사용자 대신 infra 메인에 보낸다. 승인받은 목록 밖의 커밋이 섞이면 다시 승인받고, infra가 건 순서·멈춤을 따른다.
  사용자에게 직접 묻는 것은 로그인·결제·토큰·비밀값·관리자 권한, 노트북에서 지우기·옮기기, 되돌릴 수 없는 데이터 삭제, 제품 취향뿐이다(infra 6c19998).
- **일을 마칠 때는 항상** `docs/HANDOFF.md`(지금 상태·오늘 한 일·정해 둔 것·남은 일)와 `docs/PLAN.md`의 "지금 어디까지"를
  최신으로 고치고 커밋·push까지 한다. 회사 PC와 집 개발 PC를 오가며 이어 하기 때문이다(사용자가 2026-12-03 정함).
  push는 곧 운영 배포이므로, 아직 확인이 안 된 코드가 섞여 있으면 그것만 먼저 infra 메인에 묻는다.
- **사용자 눈에 보이는 것이 바뀌면** `app/changes.py` 맨 위에 업데이트 소식을 더한다(쉬운 말, 사용자에게 말하듯).
  배포 뒤 앱을 처음 연 사람에게 팝업으로 한 번 뜬다(사용자가 2026-12-08 정함). 이미 나간 소식은 고치지 않는다.
- 단계마다 실제로 돌려서 확인한다. 돌려 본 것과 안 돌려 본 것을 구분해 적는다.
- 코덱스를 부르는 시험은 회사 좌석 한도를 쓰므로 필요한 만큼만 한다. `tests/`의 자동 시험은 가짜 두뇌를 써서 한도를 쓰지 않는다.

## 자주 쓰는 명령

```powershell
# 처음 한 번
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt

# 켜기 (http://localhost:8200)
.venv\Scripts\python -m app

# 계정 만들기·비밀번호 바꾸기 (비밀번호는 물어볼 때 직접 친다)
.venv\Scripts\python -m app.manage add-user <아이디> --name <보이는 이름> [--admin]
.venv\Scripts\python -m app.manage set-password <아이디>

# 자동 시험 (코덱스를 부르지 않는다)
.venv\Scripts\python -m pytest -q
# 시험 하나만
.venv\Scripts\python -m pytest -q tests/test_api.py::test_conversation_can_search_the_web_itself

# 진짜 코덱스를 불러 보는 손 시험 (한도를 쓴다)
.venv\Scripts\python -m tests.live_brain "안녕" "dir 명령을 실행해 줘"
```

### 개발 PC에서 진짜 코덱스로 시험할 때

앱 전용 폴더(`data\codex-home`)에 코덱스 로그인이 되어 있으면 그대로 쓴다(화면의 [코덱스 로그인]).
아직 로그인 전이라면, 이 PC의 기본 코덱스 폴더를 **시험할 때만** 빌려 쓸 수 있다. 기본 폴더에는 도구 서버가 붙어 있어
그대로는 안전장치가 대화를 거절하므로, 설정 파일에 직접 적힌 도구 서버를 꺼 줘야 한다(환경 변수로만 주고 `.env`에 남기지 않는다):

```sh
MYGPT_CODEX_HOME="C:/Users/<사용자>/.codex" MYGPT_CODEX_EXTRA_CONFIG="mcp_servers.node_repl.enabled=false" python -m tests.live_brain "안녕"
```

이렇게 하면 시험 대화가 그 PC의 코덱스 기록에 남는다. 운영에서는 절대 이렇게 쓰지 않는다.
