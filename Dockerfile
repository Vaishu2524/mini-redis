FROM python:3.12-slim
WORKDIR /app
COPY mini_redis ./mini_redis
RUN pip install --no-cache-dir uvloop
EXPOSE 6380
VOLUME /data
CMD ["python", "-m", "mini_redis", "--host", "0.0.0.0", "--port", "6380", "--aof", "/data/appendonly.aof", "--uvloop"]
