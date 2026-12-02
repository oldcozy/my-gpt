# 서버 노트북에 올리기

배포 틀과 감시(watchdog)는 infra 저장소가 붙인다. 이 문서는 infra가 알아야 할 것과, 처음 한 번 사람이 할 일을 적는다.

## infra가 알아야 할 것

| 항목 | 값 |
| --- | --- |
| 컨테이너 | `my-gpt` 하나 (+ 바깥 접속용 `cloudflared`, 프로필 `tunnel`) |
| 포트 | `127.0.0.1:8200` (이 컴퓨터 안에서만 연다) |
| 살아 있는지 | `GET http://127.0.0.1:8200/health` → 200 `{"ok":true}`. 로그인 없이 된다. |
| compose | `compose.yml` + `compose.server.yml` (`.env`의 `COMPOSE_FILE`로 합친다) |
| 설정 예시 | `.env.server.example` → 서버에서 `.env`로 복사 |
| 자료 | 도커 볼륨 `mygpt_data` (`/data`): `mygpt.db`, `codex-home/`, `workdir/` |
| 메모리 | 한도 512MB. 이 PC에서 쉴 때 약 50~65MB였다(대화 중 값은 서버에서 재 본다). |
| 이미지 | 약 650MB. 빌드는 파이썬 패키지 2개 + 코덱스 실행 파일 받기뿐이다(Node 빌드 없음). |

`/health`는 앱이 켜져 있으면 200이다. 코덱스 로그인이 풀렸거나 한도를 다 쓴 것은 `/health`에 나타나지 않는다
(그럴 때 컨테이너를 다시 켜도 낫지 않기 때문이다). 그 상태는 화면 위쪽 알림과 `/api/status`(로그인 필요)에서 본다.

백업할 것은 볼륨 `mygpt_data` 하나다. 그 안의 `codex-home`에는 코덱스 로그인 정보가 있으니 비밀값처럼 다룬다.

## 처음 한 번 (사람이 할 일)

`$`로 시작하는 줄은 서버 노트북의 WSL 안에서 친다. 운영 폴더는 예시로 `/mnt/d/prod/my-gpt`.

```sh
$ cd /mnt/d/prod/my-gpt
$ cp .env.server.example .env          # 값 확인. 터널 토큰은 서버 창에서 직접 넣는다
$ docker compose up -d --build
$ curl -s http://127.0.0.1:8200/health   # {"ok":true}
```

계정 만들기(비밀번호는 물어볼 때 직접 친다. 채팅·문서에 적지 않는다):

```sh
$ docker compose exec my-gpt python -m app.manage add-user me --name 나 --admin
$ docker compose exec my-gpt python -m app.manage add-user seul --name Seul
```

코덱스 로그인(써봄의 로그인과 따로다. 써봄 것을 건드리지 않는다):

1. 브라우저에서 앱을 열고 관리자 계정으로 로그인한다.
2. [설정] → [코덱스 로그인] → 나온 주소를 열어 회사 ChatGPT 계정으로 로그인하고 코드를 넣는다.
3. 화면 위쪽 알림이 사라지고 한도가 보이면 된 것이다.

화면에서 안 되면 서버에서 직접 할 수도 있다(아직 시험해 보지 않은 길이다):
`docker compose exec -e CODEX_HOME=/data/codex-home my-gpt codex login --device-auth`

바깥 접속: Cloudflare 화면에서 터널의 공개 호스트 이름을 `http://my-gpt:8200`으로 잡고,
**Access 정책으로 본인·Seul의 메일만** 들어오게 한다. 그 뒤 `.env`에 `COMPOSE_PROFILES=tunnel`과 토큰을 넣고
`docker compose up -d`.

## 문제가 생기면

- **답이 안 온다 / "두뇌가 잠깐 꺼졌어요"**: 코덱스 App Server가 죽은 것이다. 다음 메시지 때 앱이 알아서 다시 띄운다.
  계속 그러면 `.env`에 `MYGPT_BRAIN=exec`를 넣고 `docker compose up -d` — 단순한 방식으로 내려간다
  (답이 한 번에 오고, 화면의 한도 표시와 코덱스 로그인 버튼은 쉰다).
- **"코덱스에 도구 서버가 붙어 있어요" / "작업 폴더가 비어 있지 않아요"**: 안전장치가 대화를 막은 것이다.
  `codex-home`에 누가 설정을 넣었거나 `workdir`에 파일이 생겼다. 원인을 찾아 치운다. 안전장치를 끄지 않는다.
- **계정 비밀번호를 잊었다**: `docker compose exec my-gpt python -m app.manage set-password <아이디>`
- **코덱스 버전 올리기**: `Dockerfile`의 `CODEX_VERSION`을 바꾼다. 올리기 전에 개발 PC에서
  `python -m pytest`와 `python -m tests.live_brain "dir 명령을 실행해 줘"`로 대화·안전을 다시 확인한다.
