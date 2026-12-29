FROM python:3.13-slim
ENV TZ=Asia/Jerusalem PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8080 DATA_DIR=/data TRUST_PROXY=1
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir "anthropic>=2,<3" && useradd -m shop && mkdir /data && chown shop /data
WORKDIR /app
COPY engine ./engine
COPY .claude/skills/ecom-auto ./.claude/skills/ecom-auto
COPY .claude/skills/ecom-build ./.claude/skills/ecom-build
USER shop
VOLUME /data
HEALTHCHECK CMD python3 -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/health')"
CMD ["python3", "engine/server.py"]
