#!/usr/bin/env bash
# Codespace 自举(devcontainer postStartCommand:创建时与每次启动都跑,幂等)。
# compose 栈不变,只把本机靠人工做的四件事做掉:
#   ① 密钥落成文件:Codespaces secrets 以环境变量进来,统一同步进根目录 .env(全部密钥的
#      唯一真源),再由 scripts/split-env.sh 拆出采集容器用的 patient/.env(compose 靠 env_file;
#      src-esr 只读文件、src-koreahs 环境变量优先回退文件——走 env_file 两条路都通)
#   ② 首次构建镜像(make check/test/daily 都依赖 tradepulse:latest)
#   ③ 生产库不存在则尽力拉最新快照(全新 Codespace 是空库,而 daily 只做增量)
#   ④ 环境自检
# Codespace = 免代理环境:TPA_PROXY 置空(直连形态),见 README「新机器部署」第③条。
set -euo pipefail
cd "$(dirname "$0")/.."

say() { echo "[codespace] $*"; }

# upsert <文件> <KEY> <值>:有则改、无则追加。逐行重写、值走 %s,不经过任何展开
upsert() {
  local file="$1" key="$2" val="$3" tmp line
  tmp="$(mktemp)"
  if [ -f "$file" ] && grep -q "^$key=" "$file"; then
    while IFS= read -r line || [ -n "$line" ]; do
      case "$line" in
        "$key="*) printf '%s=%s\n' "$key" "$val" ;;
        *) printf '%s\n' "$line" ;;
      esac
    done < "$file" > "$tmp"
  else
    if [ -f "$file" ]; then cat "$file" > "$tmp"; fi
    printf '%s=%s\n' "$key" "$val" >> "$tmp"
  fi
  chmod 600 "$tmp"
  mv "$tmp" "$file"
}

if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  upsert .env TPA_PROXY ""
  say "已生成 .env(TPA_PROXY 置空 = 直连形态)"
else
  chmod 600 .env
fi
# 全部密钥以根目录 .env 为唯一真源:Codespaces secret 以环境变量进来,每次启动同步进 .env
# (轮换 secret 后重启即生效);patient/.env 是生成物——先删旧的,再按 .env 重新拆出
for key in DEEPSEEK_API_KEY TPA_CODE_API_KEY FAS_API_KEY COMTRADE_KEY \
           KOREA_AI_BASE_URL KOREA_AI_API_KEY KOREA_AI_MODEL; do
  if [ -n "${!key:-}" ]; then
    upsert .env "$key" "${!key}"
    say "已同步 $key → .env"
  fi
done
rm -f patient/.env
bash scripts/split-env.sh

# docker-in-docker 特性的 dockerd 与 postStart 并发启动,等它就绪
docker_ready=0
for _ in $(seq 1 30); do
  if docker info >/dev/null 2>&1; then
    docker_ready=1
    break
  fi
  sleep 2
done
if [ "$docker_ready" -ne 1 ]; then
  say "警告: dockerd 在 60 秒内未就绪，跳过镜像构建与环境自检（稍后可手动 make build && make check）"
  exit 0
fi
if ! docker image inspect tradepulse:latest >/dev/null 2>&1; then
  say "构建镜像(首次约 3–5 分钟)…"
  make build
fi

if [ ! -s patient/data/trade_pulse.db ]; then
  make restore-db || say "拉取快照未成功(尚未播种,或 gh 无权限):生产库暂为空,可稍后手动 make restore-db"
fi

make check || true
