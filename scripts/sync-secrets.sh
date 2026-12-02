#!/usr/bin/env bash
# 密钥单向同步:根目录 .env(全部密钥的唯一真源) → GitHub Actions 与 Codespaces 两处仓库级密钥库。
#
# 背景:GitHub 的 Secret 只写不读,Actions 与 Codespaces 的密钥库又相互独立——轮换密钥
# (如开源前全部换新)时,本地文件加 GitHub 两处共要改三个地方。本脚本以根目录 .env 为准,
# 一条命令同步到 GitHub;全程只写不读,不打印任何密钥值(仅名称与长度)。
#
#   bash scripts/sync-secrets.sh --check   只读:对比本地已配置的密钥与 GitHub 两处密钥库(仅名称)
#   bash scripts/sync-secrets.sh --dry-run 演练:列出将同步的密钥(名称/长度),不写入
#   bash scripts/sync-secrets.sh           同步:逐个写入 Actions 与 Codespaces 仓库级密钥库
#
# 仓库缺省取 git remote origin;可用 SYNC_SECRETS_REPO=OWNER/REPO 覆盖。
# 非密钥配置(TPA_* 等)不在同步范围;采集容器用的 patient/.env 由 scripts/split-env.sh 另行生成。
set -euo pipefail
cd "$(dirname "$0")/.."

# 密钥名(末项为可选密钥,未配置即跳过)
KEYS=(
  DEEPSEEK_API_KEY
  TPA_CODE_API_KEY
  FAS_API_KEY
  COMTRADE_KEY
  KOREA_AI_API_KEY
)
APPS=(actions codespaces)

say() { printf '[secrets] %s\n' "$*"; }

# dotenv_get <文件> <键>:取该键最后一次出现的值(去一层成对引号);未配置输出空串。
# 值只进调用方变量,本函数不写任何日志;不剥行内注释(密钥可含 #)。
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

MODE="${1:-sync}"
case "$MODE" in
  --check|--dry-run|sync) ;;
  *) echo "用法: $0 [--check | --dry-run]" >&2; exit 2 ;;
esac

[ -f .env ] || { echo "[secrets] 缺少根目录 .env(先 cp .env.example .env 并填写)" >&2; exit 1; }
REPO="${SYNC_SECRETS_REPO:-$(gh repo view --json nameWithOwner --jq .nameWithOwner)}"
[ -n "$REPO" ] || { echo "[secrets] 无法确定仓库(请设置 SYNC_SECRETS_REPO=OWNER/REPO)" >&2; exit 1; }

if [ "$MODE" = "--check" ]; then
  say "仓库 $REPO · 对照根目录 .env 与 GitHub 两处密钥库(仅名称,值不可读回)"
  a_names="$(gh secret list --repo "$REPO" | cut -f1 | sort || true)"
  c_names="$(gh api "repos/$REPO/codespaces/secrets" --jq '.secrets[].name' | sort || true)"
  printf '  %-20s %-8s %-16s %s\n' 密钥 本地 Actions Codespaces
  for key in "${KEYS[@]}"; do
    [ -n "$(dotenv_get .env "$key")" ] && local_s="已配置" || local_s="未配置"
    grep -qx "$key" <<<"$a_names" && a_s="有" || a_s="—"
    grep -qx "$key" <<<"$c_names" && c_s="有" || c_s="—"
    printf '  %-20s %-8s %-16s %s\n' "$key" "$local_s" "$a_s" "$c_s"
  done
  extra="$(comm -23 <(printf '%s\n%s\n' "$a_names" "$c_names" | sort -u) \
            <(printf '%s\n' "${KEYS[@]}" | sort -u) | sed '/^$/d')"
  [ -z "$extra" ] || say "GitHub 上另有本脚本不管理的密钥: $(echo "$extra" | tr '\n' ' ')"
  exit 0
fi

[ "$MODE" = "--dry-run" ] && say "演练模式:不写入 GitHub。将以根目录 .env 为准同步到 ${APPS[*]}($REPO)"
for key in "${KEYS[@]}"; do
  val="$(dotenv_get .env "$key")"
  if [ -z "$val" ]; then
    say "· $key:本地 .env 未配置,跳过"
    continue
  fi
  if [ "$MODE" = "--dry-run" ]; then
    say "▶ $key(长度 ${#val})→ ${APPS[*]}"
    continue
  fi
  for app in "${APPS[@]}"; do
    # 值经标准输入传给 gh(不进命令行参数、不进日志)
    printf '%s' "$val" | gh secret set "$key" --app "$app" --repo "$REPO"
    say "✓ $key → $app(长度 ${#val})"
  done
done
unset val
[ "$MODE" = "--dry-run" ] || say "完成。已有的 Codespace 需重启后生效;Actions 自下一次运行起生效"
