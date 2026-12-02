#!/usr/bin/env bash
# 由仓库根目录的 .env 生成 patient/.env(采集容器读取的密钥子集)。
#
# 约定(2026-12-02 密钥单文件化):全部密钥只在根目录 .env 维护。诊断容器经 compose env_file
# 直接读整份 .env;采集容器不读整份 .env(否则诊断模型的密钥会进采集容器),而是读本脚本从
# 根目录 .env 挑出的采集密钥子集 patient/.env。patient/.env 是生成物——改密钥只改根目录
# .env,再运行 `make env-split`(`make daily`、CI 与 Codespace 自举都会自动先跑)。本脚本不
# 打印任何密钥值,只报告写入了哪些键名。
#
#   bash scripts/split-env.sh            生成 patient/.env(缺根目录 .env 则报错退出)
#   bash scripts/split-env.sh --check    只打印将写入的键名,不落盘
#   FORCE=1 bash scripts/split-env.sh    现有 patient/.env 里有键将消失时仍强制覆盖(默认拒绝)
set -euo pipefail
cd "$(dirname "$0")/.."

SRC=".env"
DST="patient/.env"
# 采集容器需要的键:两个采集 API Key + 可选的韩国旬报 AI 互验凭据(三项均非空才启用)
KEYS=(FAS_API_KEY COMTRADE_KEY KOREA_AI_BASE_URL KOREA_AI_API_KEY KOREA_AI_MODEL)

say() { printf '[env-split] %s\n' "$*"; }

# dotenv_get <文件> <键>:取该键最后一次出现的值(去一层成对引号);未配置输出空串。
# 不剥行内注释(密钥可含 #);值只进调用方变量。
dotenv_get() {
  local file="$1" key="$2" line val=""
  [ -f "$file" ] || { printf ''; return 0; }
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in
      "$key="*)
        val="${line#*=}"
        case "$val" in
          \"*\") val="${val#\"}"; val="${val%\"}" ;;
          \'*\') val="${val#\'}"; val="${val%\'}" ;;
        esac
        ;;
    esac
  done < "$file"
  printf '%s' "$val"
}

[ -f "$SRC" ] || { say "缺少根目录 $SRC(先 cp .env.example .env 并填写)"; exit 1; }

lines=()
names=()
for key in "${KEYS[@]}"; do
  val="$(dotenv_get "$SRC" "$key")"
  [ -n "$val" ] || continue
  lines+=("$key=$val")
  names+=("$key")
done
unset val

if [ "${1:-}" = "--check" ]; then
  say "将写入 $DST 的键:${names[*]:-(无)}"
  exit 0
fi

# 防丢键守卫:现有 patient/.env 里已配置的键若不会出现在新文件里(通常是根目录 .env 漏填),
# 默认拒绝覆盖——2026-12-02 判例:源文件缺键时直接重写,把已配置的采集密钥清空了。
# 确实要丢弃这些键时显式 FORCE=1(生成环境如 Codespace 自举可先删除生成物再拆分)。
existing=()
if [ -f "$DST" ]; then
  for key in "${KEYS[@]}"; do
    [ -n "$(dotenv_get "$DST" "$key")" ] && existing+=("$key")
  done
fi
lost=()
for key in ${existing[@]+"${existing[@]}"}; do
  present=0
  for k in ${names[@]+"${names[@]}"}; do
    [ "$k" = "$key" ] && present=1
  done
  [ "$present" = 1 ] || lost+=("$key")
done
if [ "${#lost[@]}" -gt 0 ] && [ "${FORCE:-}" != "1" ]; then
  say "拒绝覆盖:$DST 已配置 ${lost[*]},但根目录 $SRC 里没有对应值(疑似漏填)。"
  say "请先把它们补进根目录 $SRC;确认要丢弃这些键时执行 FORCE=1 bash scripts/split-env.sh"
  exit 1
fi

mkdir -p patient
tmp="$(mktemp)"
chmod 600 "$tmp"
{
  printf '# 自动生成,勿手改:真源为仓库根目录的 .env(make env-split 重新生成)\n'
  printf '# 采集容器经 compose env_file 读取;src-esr / src-koreahs 也会直接读取本文件作回退\n'
  for line in ${lines[@]+"${lines[@]}"}; do
    printf '%s\n' "$line"
  done
} > "$tmp"
mv "$tmp" "$DST"
chmod 600 "$DST"
say "已生成 $DST(共 $(wc -l < "$DST") 行):${names[*]:-未写入任何密钥}"
