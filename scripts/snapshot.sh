#!/usr/bin/env bash
# GitHub Release 持久层存取脚本（对应 .github/workflows/daily.yml）。
# 双层结构：
#   - 公开 Release「snapshots」（Latest）：仅展示最新 1 期（db-YYYYMMDD.gz、console-YYYYMMDD.tar.gz、recent_failures.json），保持页面清爽；
#   - 草稿 Release「snapshots-archive」（Draft，对外隐藏）：滚动保留 14 天历史 db-YYYYMMDD.gz（14 天控制台由 Actions Artifacts 留存）。
# 用法：
#   restore [--force] [--date YYYYMMDD]  拉取最新（或指定日期归档）db-YYYYMMDD.gz 解压为生产库，并按需恢复 scratch/recent_failures.json
#   backfill-changelog                   仅当生产库 console_changelog 为空时，从草稿归档拉取近 14 天快照冷启动回填 §〇 时间轴
#   list-archive                         列出公开最新期与草稿归档中的历史数据库快照
#   publish [staged_console_dir]         发布当日资产至「snapshots」、归档库快照至草稿「snapshots-archive」并双侧滚动清理
#   publish-db                           仅发布当日 db-YYYYMMDD.gz（用于首次初始化或数据对齐）
#   stage-console <目录>                 将控制台产物暂存至目标目录（排除未引用的 ports_daily.csv）
# 依赖：gh、gzip、GNU date、python3；鉴权优先使用 GH_TOKEN，缺省回退 gh 登录态。
set -euo pipefail
cd "$(dirname "$0")/.."

RELEASE_TAG="snapshots"
ARCHIVE_TAG="snapshots-archive"
DB_DIR="runtime/data"
BACKUP_DIR="$DB_DIR/backup"
DB_FILE="$DB_DIR/trade_pulse.db"
CONSOLE_DIR="runtime/reality_console"
FAILURES_FILE="scratch/recent_failures.json"
RETENTION_DAYS="${TPA_SNAPSHOT_RETENTION_DAYS:-14}"
CONSOLE_MEMBERS=(index.html summary.json verify_report.json charts data)
# ports_daily.csv(约 89MB)页面不引用,不入归档包也不入 Artifact(产物存储额度有限)
CONSOLE_EXCLUDE="ports_daily.csv"
TMP_PATHS=()

cleanup_tmps() {
  local p
  for p in "${TMP_PATHS[@]}"; do
    [ -n "$p" ] && rm -rf "$p"
  done
}
trap cleanup_tmps EXIT

die() {
  echo "[snapshot] 错误: $*" >&2
  exit 1
}

usage() {
  echo "用法: scripts/snapshot.sh restore [--force] [--date YYYYMMDD] | backfill-changelog | list-archive | publish [目录] | publish-db | stage-console <目录>" >&2
  exit 2
}

# Release 的资产名(每行一个);Release 不存在或未鉴权时把 gh 的报错一并带到输出并返回 1
release_assets() {
  local tag="${1:-$RELEASE_TAG}"
  gh release view "$tag" --json assets --jq '.assets[].name' 2>&1
}

ARCHIVE_REL_ID=""
ARCHIVE_REL_ID_LOADED=0

# 查草稿归档 Release ID（/releases/tags/<tag> 不返回草稿，须遍历 /releases；进程内缓存防重复分页 API 调用）
load_archive_release_id() {
  if [ "$ARCHIVE_REL_ID_LOADED" -eq 0 ]; then
    local out
    out="$(gh api --paginate "repos/{owner}/{repo}/releases?per_page=100" \
      --jq ".[] | select(.draft == true and .tag_name == \"$ARCHIVE_TAG\") | .id")"
    ARCHIVE_REL_ID="${out%%$'\n'*}"
    ARCHIVE_REL_ID_LOADED=1
  fi
}

# 按 Release ID 列出全部资产：id \t name
release_assets_by_id() {
  local rel_id="$1"
  gh api --paginate "repos/{owner}/{repo}/releases/$rel_id/assets?per_page=100" \
    --jq '.[] | "\(.id)\t\(.name)"'
}

# 草稿刚创建后偶有数秒索引延迟，短轮询直至 gh release view 可见
wait_archive_ready() {
  local _i
  for _i in $(seq 1 10); do
    if gh release view "$ARCHIVE_TAG" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  die "草稿归档「$ARCHIVE_TAG」创建后等待可见超时"
}

ensure_release() {
  if gh release view "$RELEASE_TAG" --json tagName >/dev/null 2>&1; then
    return 0
  fi
  # Actions 的 checkout 是游离 HEAD,tag 须显式指向当前提交;本机默认落 main
  gh release create "$RELEASE_TAG" --target "${TPA_RELEASE_TARGET:-main}" \
    --title "每日快照(最新)" \
    --notes "tradepulse 自动化运行持久层（由 scripts/snapshot.sh 自动维护）：本页仅展示最新一期 \
db-YYYYMMDD.gz、console-YYYYMMDD.tar.gz 与未恢复失败记忆 recent_failures.json；近 ${RETENTION_DAYS} 天历史数据库快照滚动留档于草稿 Release「${ARCHIVE_TAG}」。"
}

# 将单个 db-YYYYMMDD.gz 上传至草稿归档「snapshots-archive」（不存在时随首个文件原子创建草稿）
upload_archive_db() {
  local file="$1" name
  name="$(basename "$file")"
  load_archive_release_id
  if [ -z "$ARCHIVE_REL_ID" ]; then
    gh release create "$ARCHIVE_TAG" "$file" --draft \
      --target "${TPA_RELEASE_TARGET:-main}" \
      --title "历史快照归档(草稿·滚动保留 ${RETENTION_DAYS} 天)" \
      --notes "tradepulse 内部历史数据库快照归档（由 scripts/snapshot.sh 自动维护，Draft 草稿态对访客隐藏）：\
滚动保留近 ${RETENTION_DAYS} 天 db-YYYYMMDD.gz；公开 Release「${RELEASE_TAG}」仅展示最新一期。"
    wait_archive_ready
    ARCHIVE_REL_ID_LOADED=0
    load_archive_release_id
    echo "[snapshot] 已创建草稿归档「$ARCHIVE_TAG」并归档 $name"
  else
    gh release upload "$ARCHIVE_TAG" "$file" --clobber
    echo "[snapshot] 已归档 $name → 草稿「$ARCHIVE_TAG」"
  fi
}

# 从 db-YYYYMMDD.gz 文件名解析当日 23:59:59 UTC 时间戳（不依赖上传时间，兼容历史迁移资产）
db_asset_epoch() {
  local name="$1" ymd
  ymd="${name#db-}"
  ymd="${ymd%.gz}"
  date -ud "${ymd:0:4}-${ymd:4:2}-${ymd:6:2} 23:59:59" +%s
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
  local db_gz="${1:-}"
  [ -n "$db_gz" ] || db_gz="$(latest_db_gz)"
  [ -n "$db_gz" ] || die "$BACKUP_DIR 内没有 db-YYYYMMDD.gz(先跑 make daily && make verify)"
  ensure_release
  gh release upload "$RELEASE_TAG" "$db_gz" --clobber
  echo "[snapshot] 已上传 $(basename "$db_gz") → Release「$RELEASE_TAG」"
}

restore() {
  local force="" target_date="" assets db_asset source_tag="$RELEASE_TAG"
  while [ $# -gt 0 ]; do
    case "$1" in
      --force) force="--force"; shift ;;
      --date)
        [ $# -ge 2 ] || die "--date 缺少 YYYYMMDD 参数"
        target_date="$2"
        printf '%s' "$target_date" | grep -Eq '^[0-9]{8}$' || die "--date 须为 8 位数字 YYYYMMDD（如 20261204）"
        shift 2
        ;;
      *) usage ;;
    esac
  done

  if [ -s "$DB_FILE" ] && [ "$force" != "--force" ]; then
    die "生产库已存在($DB_FILE);覆盖须加 --force(make restore-db FORCE=1)"
  fi
  if ! assets="$(release_assets "$RELEASE_TAG")"; then
    # 仅在 Release 不存在时允许空库起步；鉴权或网络异常须直接失败，防止空库覆盖最新快照
    if [ -z "$target_date" ] && printf '%s' "$assets" | grep -qi 'not found'; then
      echo "[snapshot] Release「$RELEASE_TAG」不存在,生产库从空库开始"
      echo "[snapshot]   首次播种:本机 gh auth login 后 bash scripts/snapshot.sh publish-db"
      return 0
    fi
    die "取 Release 资产清单失败(鉴权/网络?): $(printf '%s' "$assets" | head -n 1)"
  fi

  if [ -n "$target_date" ]; then
    db_asset="db-${target_date}.gz"
    if printf '%s\n' "$assets" | grep -qx "$db_asset"; then
      source_tag="$RELEASE_TAG"
    else
      local arch_assets=""
      load_archive_release_id
      if [ -n "$ARCHIVE_REL_ID" ]; then
        arch_assets="$(release_assets_by_id "$ARCHIVE_REL_ID" | cut -f2 || true)"
      fi
      if printf '%s\n' "$arch_assets" | grep -qx "$db_asset"; then
        source_tag="$ARCHIVE_TAG"
      else
        die "未在「$RELEASE_TAG」或草稿「$ARCHIVE_TAG」找到 $db_asset（可用 list-archive 查看可恢复日期）"
      fi
    fi
  else
    db_asset="$(printf '%s\n' "$assets" | grep -E '^db-[0-9]{8}\.gz$' | sort | tail -n 1 || true)"
    if [ -z "$db_asset" ]; then
      echo "[snapshot] Release「$RELEASE_TAG」内无 db-YYYYMMDD.gz,生产库从空库开始"
      return 0
    fi
  fi

  mkdir -p "$BACKUP_DIR" scratch
  gh release download "$source_tag" --pattern "$db_asset" --dir "$BACKUP_DIR" --clobber
  local tmp_db="$DB_FILE.tmp.$$"
  TMP_PATHS+=("$tmp_db")
  gzip -dc "$BACKUP_DIR/$db_asset" > "$tmp_db"
  mv "$tmp_db" "$DB_FILE"
  echo "[snapshot] 已从「$source_tag」恢复 $db_asset → $DB_FILE($(du -h "$DB_FILE" | cut -f1));\
gz 留在 backup/ 作控制台〇节的对比基线"
  if [ -z "$target_date" ] && [ "$db_asset" = "db-$(date -u +%Y%m%d).gz" ]; then
    ensure_prev_day_baseline || true
  fi
  if printf '%s\n' "$assets" | grep -qx "recent_failures.json"; then
    gh release download "$RELEASE_TAG" --pattern "recent_failures.json" --dir scratch --clobber
    echo "[snapshot] 已恢复未恢复失败记忆 scratch/recent_failures.json"
  fi
}

# 同日多次重跑时 backup/ 仅含今日快照；顺手从草稿归档补齐最近一份非当日快照作 §〇 对比基线（容错不阻塞）
ensure_prev_day_baseline() {
  local today_ymd has_prev arch_names prev_name
  today_ymd="$(date -u +%Y%m%d)"
  has_prev="$(ls "$BACKUP_DIR" 2>/dev/null | grep -E '^db-[0-9]{8}\.gz$' | grep -vx "db-${today_ymd}.gz" | tail -n 1 || true)"
  [ -z "$has_prev" ] || return 0
  load_archive_release_id || return 0
  [ -n "$ARCHIVE_REL_ID" ] || return 0
  arch_names="$(release_assets_by_id "$ARCHIVE_REL_ID" | cut -f2 | grep -E '^db-[0-9]{8}\.gz$' | sort || true)"
  prev_name="$(printf '%s\n' "$arch_names" | grep -vx "db-${today_ymd}.gz" | tail -n 1 || true)"
  if [ -n "$prev_name" ]; then
    mkdir -p "$BACKUP_DIR"
    if gh release download "$ARCHIVE_TAG" --pattern "$prev_name" --dir "$BACKUP_DIR" --clobber >/dev/null 2>&1; then
      echo "[snapshot] 同日重跑：已从草稿「$ARCHIVE_TAG」补齐昨日对比基线 $BACKUP_DIR/$prev_name"
    fi
  fi
}

# 冷启动回填 console_changelog（仅当生产库无记录时从草稿归档拉取近 14 天 db-*.gz，首跑一次后不再下载）
backfill_changelog() {
  [ -s "$DB_FILE" ] || { echo "[snapshot] 生产库不存在，跳过更新日志冷启动回填"; return 0; }
  local existing
  existing="$(python3 -c '
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
try:
    row = con.execute("SELECT COUNT(*) FROM console_changelog").fetchone()
    print(row[0] if row else 0)
except sqlite3.OperationalError:
    print(0)
finally:
    con.close()
' "$DB_FILE")"
  if [ "$existing" -gt 0 ]; then
    echo "[snapshot] console_changelog 已有 ${existing} 天记录，跳过冷启动回填"
    return 0
  fi

  load_archive_release_id
  if [ -z "$ARCHIVE_REL_ID" ]; then
    echo "[snapshot] 草稿归档「$ARCHIVE_TAG」尚未创建，跳过冷启动回填"
    return 0
  fi

  local names
  names="$(release_assets_by_id "$ARCHIVE_REL_ID" | cut -f2 | grep -E '^db-[0-9]{8}\.gz$' | sort | tail -n 15 || true)"
  if [ -z "$names" ] || [ "$(printf '%s\n' "$names" | wc -l)" -lt 2 ]; then
    echo "[snapshot] 草稿归档不足 2 份历史快照，跳过冷启动回填"
    return 0
  fi

  local hist_dir name today_ymd prev_name=""
  hist_dir="$(mktemp -d)"
  TMP_PATHS+=("$hist_dir")
  while IFS= read -r name; do
    [ -n "$name" ] || continue
    if [ -f "$BACKUP_DIR/$name" ]; then
      cp "$BACKUP_DIR/$name" "$hist_dir/$name"
    else
      gh release download "$ARCHIVE_TAG" --pattern "$name" --dir "$hist_dir" --clobber
    fi
  done <<< "$names"

  python3 runtime/skills/tp-console/changelog.py --db "$DB_FILE" --backfill-dir "$hist_dir" --only-if-empty

  # 同日手动重跑时 backup/ 仅含今日快照；顺手补齐前一日快照作实时 diff 基线
  today_ymd="$(date -u +%Y%m%d)"
  prev_name="$(printf '%s\n' "$names" | grep -vx "db-${today_ymd}.gz" | tail -n 1 || true)"
  if [ -n "$prev_name" ] && [ ! -f "$BACKUP_DIR/$prev_name" ] && [ -f "$hist_dir/$prev_name" ]; then
    mkdir -p "$BACKUP_DIR"
    cp "$hist_dir/$prev_name" "$BACKUP_DIR/$prev_name"
    echo "[snapshot] 已补齐昨日对比基线 $BACKUP_DIR/$prev_name"
  fi
}

list_archive() {
  echo "=== 公开最新快照（Release: $RELEASE_TAG）==="
  if ! gh release view "$RELEASE_TAG" --json assets \
      --jq '.assets | sort_by(.name) | reverse[] | "  \(.name)\t\((.size / 1048576 * 10 | round) / 10) MB\t\(.updatedAt[0:10])"' 2>/dev/null; then
    echo "  (不存在或无访问权限)"
  fi
  echo "=== 草稿历史归档（Draft Release: $ARCHIVE_TAG，保留 ${RETENTION_DAYS} 天）==="
  load_archive_release_id
  if [ -z "$ARCHIVE_REL_ID" ]; then
    echo "  (尚未创建)"
    return 0
  fi
  gh api --paginate --slurp "repos/{owner}/{repo}/releases/$ARCHIVE_REL_ID/assets?per_page=100" \
    | python3 -c '
import json, sys
pages = json.load(sys.stdin)
assets = [a for page in pages for a in (page if isinstance(page, list) else [])]
for a in sorted(assets, key=lambda x: x.get("name", ""), reverse=True):
    name = a.get("name", "")
    mb = round(a.get("size", 0) / 1048576, 1)
    day = (a.get("updated_at") or "")[:10]
    print(f"  {name}\t{mb} MB\t{day}")
'
}

stage_console() {
  local dest="$1" members m
  [ -n "$dest" ] || usage
  [ -f "$CONSOLE_DIR/index.html" ] || die "$CONSOLE_DIR/index.html 不存在(先跑 make verify)"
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

# 公开 Release「snapshots」只留最新 1 期（db + console + recent_failures.json）；
# 旧日期资产直接从公开页移除（历史 db-*.gz 已由 upload_archive_db 归档至草稿「snapshots-archive」）。
prune_latest() {
  local keep_db="$1" keep_console="${2:-}"
  local rel_id list id name
  rel_id="$(gh api "repos/{owner}/{repo}/releases/tags/$RELEASE_TAG" --jq '.id')"
  list="$(release_assets_by_id "$rel_id")"
  [ -n "$list" ] || return 0

  if [ -z "$keep_console" ]; then
    keep_console="$(printf '%s\n' "$list" | cut -f2 | grep -E '^console-[0-9]{8}\.tar\.gz$' | sort | tail -n 1 || true)"
  fi

  while IFS=$'\t' read -r id name; do
    # 仅处理带日期的快照/归档;recent_failures.json 等非日期资产不动
    if ! printf '%s\n' "$name" | grep -Eq '^(db-[0-9]{8}\.gz|console-[0-9]{8}\.tar\.gz)$'; then
      continue
    fi
    if [ "$name" = "$keep_db" ] || { [ -n "$keep_console" ] && [ "$name" = "$keep_console" ]; }; then
      continue
    fi
    gh api -X DELETE "repos/{owner}/{repo}/releases/assets/$id" >/dev/null
    echo "[snapshot] 已从公开「$RELEASE_TAG」移除旧资产 $name"
  done <<< "$list"
}

# 草稿归档「snapshots-archive」滚动保留最近 RETENTION_DAYS 天 db-YYYYMMDD.gz
prune_archive() {
  local list cutoff id name
  load_archive_release_id
  [ -n "$ARCHIVE_REL_ID" ] || return 0
  list="$(release_assets_by_id "$ARCHIVE_REL_ID")"
  [ -n "$list" ] || return 0
  cutoff="$(date -ud "-$RETENTION_DAYS days" +%s)"
  while IFS=$'\t' read -r id name; do
    if ! printf '%s\n' "$name" | grep -Eq '^db-[0-9]{8}\.gz$'; then
      continue
    fi
    if [ "$(db_asset_epoch "$name")" -lt "$cutoff" ]; then
      gh api -X DELETE "repos/{owner}/{repo}/releases/assets/$id" >/dev/null
      echo "[snapshot] 已清理草稿超龄归档 $name(保留 ${RETENTION_DAYS} 天)"
    fi
  done <<< "$list"
}

publish_db() {
  local db_gz db_name
  db_gz="$(latest_db_gz)"
  [ -n "$db_gz" ] || die "$BACKUP_DIR 内没有 db-YYYYMMDD.gz(先跑 make daily && make verify)"
  db_name="$(basename "$db_gz")"
  upload_db "$db_gz"
  upload_archive_db "$db_gz"
  prune_latest "$db_name" ""
  prune_archive
}

publish() {
  local db_gz db_name stamp keep_console=""
  db_gz="$(latest_db_gz)"
  [ -n "$db_gz" ] || die "$BACKUP_DIR 内没有 db-YYYYMMDD.gz(先跑 make daily && make verify)"
  db_name="$(basename "$db_gz")"
  stamp="${db_name#db-}"
  stamp="${stamp%.gz}"
  upload_db "$db_gz"
  upload_archive_db "$db_gz"
  if [ -f "$FAILURES_FILE" ]; then
    gh release upload "$RELEASE_TAG" "$FAILURES_FILE" --clobber
    echo "[snapshot] 已上传 recent_failures.json(未恢复失败记忆)"
  fi
  if [ -f "$CONSOLE_DIR/index.html" ]; then
    local staged="${1:-}" tmp_dir
    tmp_dir="$(mktemp -d)"
    TMP_PATHS+=("$tmp_dir")
    keep_console="console-$stamp.tar.gz"
    if [ -n "$staged" ] && [ -f "$staged/index.html" ]; then
      tar -czf "$tmp_dir/$keep_console" -C "$staged" .
    else
      stage_console "$tmp_dir/console" >/dev/null
      tar -czf "$tmp_dir/$keep_console" -C "$tmp_dir/console" .
    fi
    gh release upload "$RELEASE_TAG" "$tmp_dir/$keep_console" --clobber
    echo "[snapshot] 已上传 $keep_console(控制台归档)"
  fi
  prune_latest "$db_name" "$keep_console"
  prune_archive
}

case "${1:-}" in
  restore)            shift; restore "$@" ;;
  backfill-changelog) backfill_changelog ;;
  list-archive)       list_archive ;;
  publish)          shift; publish "${1:-}" ;;
  publish-db)       publish_db ;;
  stage-console)    shift; stage_console "${1:-}" ;;
  *)                usage ;;
esac
