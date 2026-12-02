# My GPT: 백엔드가 화면까지 내주는 컨테이너 하나.

# 1) 코덱스 실행 파일만 꺼낸다. npm 패키지 안에 리눅스용 실행 파일(혼자 도는 파일)이 들어 있다.
#    Node와 나머지 부속(음성·코드 모드 등)은 최종 이미지에 넣지 않는다(약 250MB 절약).
FROM node:24-slim AS codex
# 코덱스 버전은 고정한다. 올릴 때는 이 PC에서 대화·안전 시험을 다시 한 뒤 올린다.
ARG CODEX_VERSION=0.172.0
RUN npm install -g @openai/codex@${CODEX_VERSION} \
    && cp /usr/local/lib/node_modules/@openai/codex/node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/bin/codex /codex \
    && /codex --version

# 2) 앱
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY --from=codex /codex /usr/local/bin/codex

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app

# root가 아닌 사용자로 돈다. 자료(DB·코덱스 로그인 정보·빈 작업 폴더)는 /data 볼륨에만 쓴다.
RUN useradd --create-home --uid 1000 app && mkdir /data && chown app:app /data
USER app
ENV MYGPT_HOST=0.0.0.0 \
    MYGPT_PORT=8200 \
    MYGPT_DATA_DIR=/data
VOLUME /data
EXPOSE 8200

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8200/health', timeout=4)"]

CMD ["python", "-m", "app"]
