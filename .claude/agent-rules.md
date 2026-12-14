# 에이전트 규칙 (My GPT)

클라우드 작업자와 하위 에이전트가 따른다. 흐름·등급·배정서 틀은 infra 표준
[`docs/cloud-workers.md`](https://github.com/oldcozy/infra/blob/main/docs/cloud-workers.md)를 따르고, 여기는 My GPT에 덧붙이는 것만 적는다.

## 모두 지킬 것
- 작업 전에 `CLAUDE.md`(특히 "꼭 지킬 안전장치"와 "구조 한눈에")와 배정서의 "먼저 읽을 것"을 읽는다. 보고는 쉬운 한국어로.
- 배정서의 전용 브랜치(`claude/<배정 키>`)에서만 일하고 "고쳐도 되는 파일" 밖은 고치지 않는다. 범위 밖 문제는 PR "남은 것"에 적는다.
- 브랜치 push와 main 대상 PR까지만. main에 push·합치기는 하지 않는다(메인 세션이 infra 메인 승인으로 합친다. main push = 운영 배포).
- 안전장치(`app/brain/safety.py`, 읽기 전용 샌드박스·도구 끄기·승인 거절·빈 작업 폴더)를 약하게 하는 변경은 배정서에 적혀 있을 때만 하고, 그때도 시험을 같이 고친다.
- 진짜 코덱스를 부르지 않는다(클라우드에는 로그인이 없고, 회사 좌석 한도를 쓴다). 확인은 가짜 두뇌를 쓰는 자동 시험으로 한다.
- 비밀값(세션 토큰, 비밀번호 해시, 코덱스 로그인 정보)과 `.env`·`data/`를 커밋하지 않는다.
- `docs/HANDOFF.md`·`docs/PLAN.md`는 메인 세션이 고친다(배정서에 있을 때만 작업자가 고친다).
- 사용자 눈에 보이는 것을 바꾸면 `app/changes.py` 맨 위에 소식을 더한다(이미 나간 소식은 고치지 않는다).

## 이슈로 받기 (2026-12-11 infra 표준)
- 배정서는 `oldcozy/my-gpt` 이슈 본문에 있다(제목 `[배정] <한 일>`). 시작할 때 `gh api repos/oldcozy/my-gpt/issues/N`과
  `gh api repos/oldcozy/my-gpt/issues/N/comments`로 본문과 댓글을 모두 읽고, 배정 키와 끝 표식이 다 보이는지 확인한다.
- 이슈 댓글은 첫 줄에 표식을 단다: `[작업자 보고]`, `[작업자 질문]`. 메인 세션의 답은 `[메인]`이다.
- **회귀 막기**: 파일을 고치기 전에 `git log --oneline -i --grep=fix -- <파일>`과 배정서 "과거 결함"을 보고, 관련 커밋·시험을 읽는다.
  버그를 고치면 그 버그를 다시 잡는 시험을 같이 넣는다. 하위 에이전트에는 배정서(이슈 링크)를 그대로 넘기고 범위를 넓히지 않는다.
- **막히면 묻고 멈춘다**: 정한 것과 어긋나거나 결정이 필요하면, 할 수 있는 만큼 커밋·push한 뒤 이슈에 `[작업자 질문]`
  (무엇이 막혔는지, 고를 수 있는 것, 추천)을 남기고 멈춘다. 메인이 `[메인]`으로 답하면 같은 배정 키·브랜치로 이어 맡는다.

## 커밋·브랜치 규칙
- 커밋 제목: `종류(영역): 한 일`, 72자 안쪽, 쉬운 한국어, 끝에 마침표 없음. 한 커밋에 한 가지 일.
  - 종류: feat fix docs test refactor ci chore
  - 영역: brain chat auth memory ui deploy repo
- 브랜치: `claude/<배정 키>` (예: `claude/mygpt-20261210-changes-tests`).

## 확인
- 설치: `python -m pip install -r requirements-dev.txt` (Python 3.12). 시스템 pip가 막히거나 빌드에 실패하면 `python -m venv .venv` 뒤 `.venv/bin/python`으로 설치·시험한다. 그래도 안 되면 PR에 "못 함"으로 적고 PR CI로 대신한다.
- **시험은 고친 부분만**(2026-12-14 infra 표준 67fd519): 고친 영역의 시험 파일과 빠른 검사만 돌리고 바로 PR을 연다.
  전체 시험은 PR CI가 한 번 돌린다(메인 검토도 다시 돌리지 않는다). 가짜 두뇌를 쓰므로 한도를 쓰지 않는다.
  - 예: 대화·검색 `tests/test_api.py`, 기억 `tests/test_memory.py`, 두뇌 연결 `tests/test_app_server.py`, 안전장치 `tests/test_safety.py`, 사진 `tests/test_uploads.py`, 흘려보내기 `tests/test_sse.py`, 업데이트 소식 `tests/test_changes.py`.
  - 하나만: `python -m pytest -q tests/test_api.py::<시험 이름>`. 영역을 모르겠으면 `grep -rl <고친 함수 이름> tests/`로 찾는다.
- 화면 JS를 고쳤으면: `node --check app/static/app.js`
- 실제 휴대폰·운영 서버에서 본 것이 아니면 "실제 확인 안 함"이라고 적는다.

## 보고 형식 (PR 본문)
1. 바꾼 것(파일)
2. 돌린 확인과 결과(실패·못 한 것은 그대로)
3. 실제 확인 여부(클라우드에서는 보통 "실제 확인 안 함")
4. 사용자·메인이 할 일
5. 남은 것·막힌 것, 실제로 쓴 모델(모르면 "미확인"), 배정 키
6. 관련 과거 수정 확인함: <커밋들 또는 "없음">
7. 배운 것: 다음 작업자가 알면 좋을 한 줄(없으면 "없음")
8. `Closes #N`(배정 이슈 번호. 합치면 이슈가 저절로 닫힌다)
