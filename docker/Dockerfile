FROM python:3.12-slim
# pip 走国内镜像(构建机直连);如需覆盖:--build-arg PIP_INDEX_URL=...
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
WORKDIR /app
COPY docker/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -i $PIP_INDEX_URL -r /tmp/requirements.txt
COPY src/ /app/src/
COPY tests/ /app/tests/
CMD ["python3", "-m", "src.cli", "--help"]
