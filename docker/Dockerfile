FROM python:3.14-slim
ARG PIP_INDEX_URL=https://pypi.org/simple
WORKDIR /app
RUN groupadd -g 1000 appuser && useradd -m -u 1000 -g 1000 appuser
COPY docker/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -i "$PIP_INDEX_URL" -r /tmp/requirements.txt && rm -f /tmp/requirements.txt
COPY src/ /app/src/
COPY tests/ /app/tests/
USER 1000:1000
CMD ["python3", "-m", "src.cli", "--help"]
