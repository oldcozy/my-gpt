# My GPT

휴대폰에서 ChatGPT처럼 대화하는 "우리만의" 앱. 무엇을 왜 이렇게 만들었는지는 `CLAUDE.md`와 `docs/PLAN.md`에 있다.

## 이 PC에서 켜 보기

PowerShell에서, 이 폴더(`D:\dev\my-gpt`)에서:

```powershell
# 1) 처음 한 번: 설치
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt

# 2) 처음 한 번: 계정 만들기 (비밀번호는 물어볼 때 직접 친다. 8자 이상)
.venv\Scripts\python -m app.manage add-user me --name 나 --admin
.venv\Scripts\python -m app.manage add-user seul --name Seul

# 3) 켜기
.venv\Scripts\python -m app
```

브라우저에서 <http://localhost:8200> 을 열고 로그인한다.

처음에는 위쪽에 "코덱스 로그인이 필요해요"가 보인다. 이 앱은 코덱스 로그인 정보를 **앱 전용 폴더**(`data\codex-home`)에
따로 두기 때문이다. [설정 열기] → [코덱스 로그인]을 누르면 주소와 일회용 코드가 나온다. 그 주소를 열어 회사 ChatGPT 계정으로
로그인하고 코드를 넣으면 끝난다(15분 안에). 앱은 ChatGPT 비밀번호를 받지 않는다.

같은 와이파이의 휴대폰에서 보려면 `.env`에 `MYGPT_HOST=0.0.0.0`을 넣고 켠 뒤 `http://<이 PC의 IP>:8200`을 연다.

## 컨테이너로 켜 보기

```sh
docker compose up -d --build        # http://localhost:8200
docker compose exec my-gpt python -m app.manage add-user me --name 나 --admin
docker compose logs -f my-gpt
```

서버 노트북에 올리는 방법은 `docs/SERVER.md`.

## 시험

```powershell
.venv\Scripts\python -m pytest -q                       # 자동 시험. 가짜 두뇌를 쓴다(한도를 쓰지 않는다)
.venv\Scripts\python -m tests.live_brain "안녕" "또 왔어"   # 진짜 코덱스를 불러 본다(한도를 쓴다)
```

## 폴더

```
app/            백엔드와 화면
  brain/        두뇌 연결 (safety.py: 가두는 설정, app_server.py: 기본, exec_cli.py: 내려갈 곳)
  static/       화면 (빌드 없는 HTML·CSS·JS)
  auth.py       계정·로그인      chat.py   대화      memory.py  기억
  persona.py    성격 글          db.py     SQLite    manage.py  계정 관리 명령
tests/          자동 시험
data/           대화 DB, 코덱스 로그인 정보, 빈 작업 폴더 (커밋하지 않는다)
```
