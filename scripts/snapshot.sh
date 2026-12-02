#!/usr/bin/env bash
# GitHub Release 持久层存取脚本（对应 .github/workflows/daily.yml）。
#   restore [--force]    拉取最新 db-YYYYMMDD.gz → patient/data/backup/ 并解压为生产库，
#                        并按需恢复 scratch/incidents.db
#   publish              上传当日 db-YYYYMMDD.gz、incidents.db、casebook.md、
#                        控制台归档及可选 AI 调用留档至 Release「snapshots」，并滚动清理超龄资产
#   publish-db           仅上传当日 db-YYYYMMDD.gz（用于首次初始化或数据对齐）
#   stage-console <目录> 将控制台产物暂存至目标目录（排除未引用的 ports_daily.csv）
# 依赖：gh、gzip、GNU date；鉴权优先使用 GH_TOKEN，缺省回退 gh 登录态。
set -euo pipefail
cd "$(dirname "$0")/.."

RELEASE_TAG="snapshots"
DB_DIR="patient/data"
BACKUP_DIR="$DB_DIR/backup"
DB_FILE="$DB_DIR/trade_pulse.db"
CONSOLE_DIR="patient/reality_console"
INCIDENTS_DB="scratch/incidents.db"
CASEBOOK_MD="scratch/casebook.md"
LLM_TRACE_DIR="scratch/llm-traces"
RETENTION_DAYS="${TPA_SNAPSHOT_RETENTION_DAYS:-30}"
CONSOLE_MEMBERS=(index.html charts data)
# ports_daily.csv(约 89MB)页面不引用,不入归档包也不入 Artifact(产物存储额度有限)
CONSOLE_EXCLUDE="ports_daily.csv"
TMP_CLEANUP=""

die() {
  echo "[snapshot] 错误: $*" >&2
  exit 1
}

usage() {
  echo "用法: scripts/snapshot.sh restore [--force] | publish | publish-db | stage-console <目录>" >&2
  exit 2
}

# Release 的资产名(每行一个);Release 不存在或未鉴权时把 gh 的报错一并带到输出并返回 1
release_assets() {
  gh release view "$RELEASE_TAG" --json assets --jq '.assets[].name' 2>&1
}

ensure_release() {
  if gh release view "$RELEASE_TAG" --json tagName >/dev/null 2>&1; then
    return 0
  fi
  # Actions 的 checkout 是游离 HEAD,tag 须显式指向当前提交;本机默认落 main
  gh release create "$RELEASE_TAG" --target "${TPA_RELEASE_TARGET:-main}" \
    --title "每日快照(滚动)" \
    --notes "tradepulse 自动化运行持久层（由 scripts/snapshot.sh 自动维护）：包含每日数据库快照 \
db-YYYYMMDD.gz、控制台归档 console-YYYYMMDD.tar.gz、诊断与病历库 incidents.db、可读病历本 \
casebook.md 及可选模型调用留档 llm-<tag>-YYYYMMDD.md。按日资产自动滚动保留 ${RETENTION_DAYS} 天（同日重跑覆盖）。"
}

# 选取 backup/ 内日期最新的 db-YYYYMMDD.gz（严格匹配文件名格式）
latest_db_gz() {
  local name
  name="$(ls "$BACKUP_DIR" 2>/dev/null | grep -E '^db-[0-9]{8}\.gz$' | sort | tail -n 1 || true)"
  [ -n "$name" ] && printf '%s/%s\n' "$BACKUP_DIR" "$name"
  return 0
}

# CONSOLE_MEMBERS 中实际存在的项,每行一个
console_members_present() {
  local m
  for m in "${CONSOLE_MEMBERS[@]}"; do
    [ -e "$CONSOLE_DIR/$m" ] && printf '%s\n' "$m"
  done
  return 0
}

upload_db() {
  local db_gz
  db_gz="$(latest_db_gz)"
  [ -n "$db_gz" ] || die "$BACKUP_DIR 内没有 db-YYYYMMDD.gz(先跑 make daily)"
  ensure_release
  gh release upload "$RELEASE_TAG" "$db_gz" --clobber
  echo "[snapshot] 已上传 $(basename "$db_gz") → Release「$RELEASE_TAG」"
}

restore() {
  local force="${1:-}" assets db_asset
  if [ -s "$DB_FILE" ] && [ "$force" != "--force" ]; then
    die "生产库已存在($DB_FILE);覆盖须加 --force(make restore-db FORCE=1)"
  fi
  if ! assets="$(release_assets)"; then
    # 仅在 Release 不存在时允许空库起步；鉴权或网络异常须直接失败，防止空库覆盖最新快照
    if printf '%s' "$assets" | grep -qi 'not found'; then
      echo "[snapshot] Release「$RELEASE_TAG」不存在,生产库从空库开始"
      echo "[snapshot]   首次播种:本机 gh auth login 后 make publish-db"
      return 0
    fi
    die "取 Release 资产清单失败(鉴权/网络?): $(printf '%s' "$assets" | head -n 1)"
  fi
  db_asset="$(printf '%s\n' "$assets" | grep -E '^db-[0-9]{8}\.gz$' | sort | tail -n 1 || true)"
  if [ -z "$db_asset" ]; then
    echo "[snapshot] Release「$RELEASE_TAG」内无 db-YYYYMMDD.gz,生产库从空库开始"
    return 0
  fi
  mkdir -p "$BACKUP_DIR" scratch
  gh release download "$RELEASE_TAG" --pattern "$db_asset" --dir "$BACKUP_DIR" --clobber
  local tmp_db="$DB_FILE.tmp.$$"
  trap 'rm -f "$tmp_db"' RETURN
  gzip -dc "$BACKUP_DIR/$db_asset" > "$tmp_db"
  mv "$tmp_db" "$DB_FILE"
  echo "[snapshot] 已恢复 $db_asset → $DB_FILE($(du -h "$DB_FILE" | cut -f1));\
gz 留在 backup/ 作控制台〇节的对比基线"
  if printf '%s\n' "$assets" | grep -qx "incidents.db"; then
    gh release download "$RELEASE_TAG" --pattern "incidents.db" --dir scratch --clobber
    echo "[snapshot] 已恢复诊断史 scratch/incidents.db"
  fi
}

stage_console() {
  local dest="$1" members m
  [ -n "$dest" ] || usage
  [ -f "$CONSOLE_DIR/index.html" ] || die "$CONSOLE_DIR/index.html 不存在(先跑 make daily)"
  mkdir -p "$dest"
  mapfile -t members < <(console_members_present)
  for m in "${members[@]}"; do
    if [ "$m" = "data" ]; then
      mkdir -p "$dest/data"
      find "$CONSOLE_DIR/data" -maxdepth 1 -type f ! -name "$CONSOLE_EXCLUDE" \
        -exec cp {} "$dest/data/" \;
    else
      cp -rT "$CONSOLE_DIR/$m" "$dest/$m"    # -T:目标已存在时合并而非嵌套
    fi
  done
  echo "[snapshot] 控制台已暂存到 $dest($(du -sh "$dest" | cut -f1),不含 $CONSOLE_EXCLUDE)"
}

prune() {
  local cutoff rel_id list id name created
  cutoff="$(date -ud "-$RETENTION_DAYS days" +%s)"
  rel_id="$(gh api "repos/{owner}/{repo}/releases/tags/$RELEASE_TAG" --jq '.id')"
  list="$(gh api --paginate "repos/{owner}/{repo}/releases/$rel_id/assets" \
    --jq '.[] | "\(.id)\t\(.name)\t\(.created_at)"')"
  [ -n "$list" ] || return 0
  while IFS=$'\t' read -r id name created; do
    # 只清理带日期的快照/归档/AI 调用记录;incidents.db 等非日期资产不动
    if ! printf '%s\n' "$name" | grep -Eq '^(db-[0-9]{8}\.gz|console-[0-9]{8}\.tar\.gz|llm-[a-z0-9_-]+-[0-9]{8}\.md)$'; then
      continue
    fi
    if [ "$(date -ud "$created" +%s)" -lt "$cutoff" ]; then
      gh api -X DELETE "repos/{owner}/{repo}/releases/assets/$id" >/dev/null
      echo "[snapshot] 已清理超龄资产 $name(${created%%T*},保留 ${RETENTION_DAYS} 天)"
    fi
  done <<< "$list"
}

upload_traces() {
  local tag="${1:-}" pattern files=() f
  if [ -n "$tag" ]; then
    pattern="llm-${tag}-*.md"
  else
    pattern="llm-*.md"
  fi
  if [ -d "$LLM_TRACE_DIR" ]; then
    while IFS= read -r f; do
      [ -s "$f" ] && files+=("$f")
    done < <(find "$LLM_TRACE_DIR" -maxdepth 1 -type f -name "$pattern" | sort)
  fi
  if [ "${#files[@]}" -eq 0 ]; then
    echo "[snapshot] 本轮无 AI 调用记录($LLM_TRACE_DIR/$pattern),跳过上传"
    return 0
  fi
  ensure_release
  for f in "${files[@]}"; do
    gh release upload "$RELEASE_TAG" "$f" --clobber
    echo "[snapshot] 已上传 $(basename "$f") → Release「$RELEASE_TAG」(AI 调用输入输出)"
  done
}

publish_db() {
  upload_db
}

publish() {
  local stamp
  upload_db
  stamp="$(basename "$(latest_db_gz)" .gz)"
  stamp="${stamp#db-}"
  if [ -f "$INCIDENTS_DB" ]; then
    gh release upload "$RELEASE_TAG" "$INCIDENTS_DB" --clobber
    echo "[snapshot] 已上传 incidents.db(诊断史+结构化病历库)"
  fi
  if [ -s "$CASEBOOK_MD" ]; then
    gh release upload "$RELEASE_TAG" "$CASEBOOK_MD" --clobber
    echo "[snapshot] 已上传 casebook.md(历史病历与修复方案本)"
  fi
  if [ -f "$CONSOLE_DIR/index.html" ]; then
    TMP_CLEANUP="$(mktemp -d)"
    trap 'rm -rf "$TMP_CLEANUP"' EXIT    # 全局名:EXIT 时函数局部变量已不存在
    stage_console "$TMP_CLEANUP/console" >/dev/null
    tar -czf "$TMP_CLEANUP/console-$stamp.tar.gz" -C "$TMP_CLEANUP/console" .
    gh release upload "$RELEASE_TAG" "$TMP_CLEANUP/console-$stamp.tar.gz" --clobber
    echo "[snapshot] 已上传 console-$stamp.tar.gz(控制台归档)"
  fi
  if [ "${TPA_PUBLISH_LLM_TRACES:-0}" = "1" ]; then
    upload_traces ""
  fi
  prune
}

case "${1:-}" in
  restore)          shift; restore "$@" ;;
  publish)          publish ;;
  publish-db)       publish_db ;;
  stage-console)    shift; stage_console "${1:-}" ;;
  *)                usage ;;
esac
