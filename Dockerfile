# LLM-Shield Docker 镜像
FROM python:3.12-slim

LABEL name="LLM-Shield"
LABEL description="5-layer prompt injection defense system"
LABEL version="4.2"

# 系统依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先装 Python 依赖（缓存友好）
COPY requirements.txt .
RUN pip install --no-cache-dir \
    -i https://pypi.tuna.tsinghua.edu.cn/simple/ \
    -r requirements.txt \
    && pip install --no-cache-dir \
    -i https://pypi.tuna.tsinghua.edu.cn/simple/ \
    transformers

# 复制源代码
COPY main.py .
COPY api/ api/
COPY core/ core/
COPY services/ services/
COPY training/ training/
COPY frontend/ frontend/
COPY config/ config/

# 模型文件通过 volume 挂载，不打包进镜像

EXPOSE 8000

ENV PYTHONUNBUFFERED=1
ENV LLM_SHIELD_QUANTIZED=1
ENV USE_FAKE_REDIS=0
ENV REDIS_HOST=redis
ENV REDIS_PORT=6379

HEALTHCHECK --interval=15s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
