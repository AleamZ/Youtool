FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv ffmpeg blender python3-numpy \
      fontconfig fonts-dejavu-core fonts-noto-core fonts-noto-cjk ca-certificates curl npm tzdata \
    && rm -rf /var/lib/apt/lists/*
# Claude Code chỉ dùng khi bạn chọn "Gói Claude". Bỏ dòng này nếu dùng API key.
RUN npm install -g @anthropic-ai/claude-code
WORKDIR /srv
COPY requirements.txt .
RUN python3 -m venv /venv && /venv/bin/pip install --no-cache-dir -r requirements.txt
COPY app app
RUN useradd -u 10001 -m youtool && mkdir -p /data/home /data/music && chown -R youtool /data
USER youtool
ENV YOUTOOL_DATA=/data HOME=/data/home PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD curl -fs http://127.0.0.1:8080/health || exit 1
CMD ["/venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log", "--timeout-graceful-shutdown", "20"]
