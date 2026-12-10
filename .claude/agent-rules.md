# 에이전트 규칙 (My GPT)

클라우드 작업자와 하위 에이전트가 따른다. 흐름·등급·배정서 틀은 infra 표준
[`docs/cloud-workers.md`](https://github.com/oldcozy/infra/blob/main/docs/cloud-workers.md)를 따르고, 여기는 My GPT에 덧붙이는 것만 적는다.

## 모두 지킬 것
- 작업 전에 `CLAUDE.md`(특히 "꼭 지킬 안전장치"와 "구조 한눈에")와 배정서의 "먼저 읽을 것"을 읽는다. 보고는 쉬운 한국어로.
- 배정서의 전용 브랜치(`claude/<배정 키>`)에서만 일하고 "고쳐도 되는 파일" 밖은 고치지 않는다. 범위 밖 문제는 PR "남은 것"에 적는다.
- 브랜치 push와 main 대상 PR까지만. main에 push·합치기는 하지 않는다(메인 세션이 사용자 승인으로 합친다. main push = 운영 배포).
- 안전장치(`app/brain/safety.py`, 읽기 전용 샌드박스·도구 끄기·승인 거절·빈 작업 폴더)를 약하게 하는 변경은 배정서에 적혀 있을 때만 하고, 그때도 시험을 같이 고친다.
- 진짜 코덱스를 부르지 않는다(클라우드에는 로그인이 없고, 회사 좌석 한도를 쓴다). 확인은 가짜 두뇌를 쓰는 자동 시험으로 한다.
- 비밀값(세션 토큰, 비밀번호 해시, 코덱스 로그인 정보)과 `.env`·`data/`를 커밋하지 않는다.
- `docs/HANDOFF.md`·`docs/PLAN.md`는 메인 세션이 고친다(배정서에 있을 때만 작업자가 고친다).
- 사용자 눈에 보이는 것을 바꾸면 `app/changes.py` 맨 위에 소식을 더한다(이미 나간 소식은 고치지 않는다).

## 커밋·브랜치 규칙
- 커밋 제목: `종류(영역): 한 일`, 72자 안쪽, 쉬운 한국어, 끝에 마침표 없음. 한 커밋에 한 가지 일.
  - 종류: feat fix docs test refactor ci chore
  - 영역: brain chat auth memory ui deploy repo
- 브랜치: `claude/<배정 키>` (예: `claude/mygpt-20261210-changes-tests`).

## 확인
- 설치: `python -m pip install -r requirements-dev.txt` (Python 3.12). 시스템 pip가 막히거나 빌드에 실패하면 `python -m venv .venv` 뒤 `.venv/bin/python`으로 설치·시험한다. 그래도 안 되면 PR에 "못 함"으로 적고 PR CI로 대신한다
- 자동 시험: `python -m pytest -q` (가짜 두뇌, 한도 안 씀). 하나만: `python -m pytest -q tests/test_api.py::<시험 이름>`
- 화면 JS를 고쳤으면: `node --check app/static/app.js`
- 실제 휴대폰·운영 서버에서 본 것이 아니면 "실제 확인 안 함"이라고 적는다.

## 보고 형식 (PR 본문)
1. 바꾼 것(파일)
2. 돌린 확인과 결과(실패·못 한 것은 그대로)
3. 실제 확인 여부(클라우드에서는 보통 "실제 확인 안 함")
4. 사용자·메인이 할 일
5. 남은 것·막힌 것, 실제로 쓴 모델(모르면 "미확인"), 배정 키
