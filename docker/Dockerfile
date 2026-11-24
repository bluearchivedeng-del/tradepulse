# 基座 3.12→3.14(2026-11-24):与宿主 python 同栈。当日 bigmodel 网关出现拦
# 容器流量的 WAF 窗口——伪装 401「身份验证失败」,约半小时自愈(判例见
# PROGRESS):窗口内宿主栈恒通、容器栈多被拦,3.12/3.14 均中过招,非确定性
# TLS 版本判据;保留 3.14 仅取与宿主对齐。本机 docker.io 直连超时,构建前先:
#   docker pull docker.m.daocloud.io/library/python:3.14-slim
#   docker tag  docker.m.daocloud.io/library/python:3.14-slim python:3.14-slim
FROM python:3.14-slim
# pip 走国内镜像(构建机直连);如需覆盖:--build-arg PIP_INDEX_URL=...
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
WORKDIR /app
COPY docker/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -i $PIP_INDEX_URL -r /tmp/requirements.txt
COPY src/ /app/src/
COPY tests/ /app/tests/
CMD ["python3", "-m", "src.cli", "--help"]
