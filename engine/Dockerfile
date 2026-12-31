FROM python:3.13-slim
ENV TZ=Asia/Jerusalem PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8080 DATA_DIR=/data TRUST_PROXY=1
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir "anthropic>=2,<3" && useradd -m shop && mkdir /data && chown shop /data
# Blender, for rendering the product on the server. Off by default: it needs about 1.5 GB of disk and 4 GB of memory
ARG STUDIO=0
RUN if [ "$STUDIO" = 1 ]; then apt-get update && apt-get install -y --no-install-recommends libgl1 libegl1 libice6 libsm6 libx11-6 libxfixes3 libxi6 libxkbcommon0 libxrender1 libxxf86vm1 && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir "bpy>=5,<6"; fi
WORKDIR /app
COPY engine ./engine
COPY .claude/skills/ecom-auto ./.claude/skills/ecom-auto
COPY .claude/skills/ecom-build ./.claude/skills/ecom-build
USER shop
VOLUME /data
HEALTHCHECK CMD python3 -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/health')"
CMD ["python3", "engine/server.py"]
