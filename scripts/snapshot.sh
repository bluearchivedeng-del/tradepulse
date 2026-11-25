#!/usr/bin/env bash
# 快照存取:一次性 runner / Codespace 的持久层 = GitHub Release 资产(2026-11-23
# 用户裁决"定时权移交 GitHub Actions"的配套;workflow 见 .github/workflows/daily.yml)。
#   restore [--force]    最新 db-YYYYMMDD.gz → patient/data/backup/ 并解压为生产库;
#                        incidents.db → scratch/(当日去重/复发升级/经验记忆都读它)
#   publish              当日 db-YYYYMMDD.gz + incidents.db + 控制台归档 + AI 调用记录 → 滚动
#                        Release「snapshots」(Actions 每日档用;同日重跑覆盖;超龄清理)
#   publish-db           只上传当日 db-YYYYMMDD.gz:本机首次播种,或本机与 CI 各跑过
#                        daily 后以本机血缘对齐
#   publish-trace [tag]  上传 scratch/llm-traces/llm-<tag>-YYYYMMDD.md 到 Release「snapshots」
#                        (Actions 修复档/独立上传用;同日重跑覆盖;无调用则静默跳过)
#   stage-console <目录> 控制台拷到 <目录>(与归档包同一份文件清单,供 Artifact 上传)
# 依赖 gh + gzip + GNU date(runner 与 Codespace 自带;本机仅播种/对齐/拉取时需要,
# 须先 gh auth login;开发机网络下 gh 访问 github.com 须带代理,如
# HTTPS_PROXY=http://127.0.0.1:7897——2026-11-23 实测直连全部超时)。
# 鉴权:GH_TOKEN(Actions 注入 github.token)→ 缺省走 gh 登录态;
# 仓库由 GH_REPO 或 git remote 推断。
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
  echo "用法: scripts/snapshot.sh restore [--force] | publish | publish-db | publish-trace [tag] | stage-console <目录>" >&2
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
    --notes "tp-agent 持久层,由 scripts/snapshot.sh 自动维护,勿手改:每日数据库快照 \
db-YYYYMMDD.gz、诊断史与病历库 incidents.db、人类可读病历本 casebook.md、控制台归档 \
console-YYYYMMDD.tar.gz、AI 调用输入输出 llm-<阶段>-YYYYMMDD.md。按日资产滚动保留 \
${RETENTION_DAYS} 天(同日重跑自动覆盖;最新一份库含全部历史,逐日份仅用于对比基线与回滚)。"
}

# backup/ 内最新的每日快照 db-YYYYMMDD.gz(文件名日期=容器内 UTC 日期,字典序即
# 时间序)。只认这一种格式,与 restore 的选取规则同款:同目录还有清库前的
# db-purge-*.gz 等手工快照,按通配取会把它们误当最新(2026-11-23 播种前实测踩中)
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
    # 「Release 不存在」=合法的空库起步(首次播种前);其余失败(鉴权/网络)
    # 硬退出——CI 上静默空库会把空库后裔发布成"最新"快照,污染次日血缘
    # (2026-11-24 Actions 二轮实跑判例:恢复步漏配 GH_TOKEN,采集档在空库上
    # 拉了全史,1.2MB 伪快照顶掉了播种库的"最新"位)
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
  gzip -dc "$BACKUP_DIR/$db_asset" > "$DB_FILE"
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
  local cutoff list id name created
  cutoff="$(date -ud "-$RETENTION_DAYS days" +%s)"
  list="$(gh api "repos/{owner}/{repo}/releases/tags/$RELEASE_TAG" \
    --jq '.assets[] | "\(.id) \(.name) \(.created_at)"')"
  while read -r id name created; do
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

publish_trace() {
  upload_traces "${1:-}"
  if gh release view "$RELEASE_TAG" --json tagName >/dev/null 2>&1; then
    prune
  fi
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
  upload_traces ""
  prune
}

case "${1:-}" in
  restore)          shift; restore "$@" ;;
  publish)          publish ;;
  publish-db)       publish_db ;;
  publish-trace)    shift; publish_trace "$@" ;;
  stage-console)    shift; stage_console "${1:-}" ;;
  *)                usage ;;
esac
