#!/usr/bin/env bash
# 控制台基线验收脚本：时间戳归零 diff、图表完整性检查、CSV 稳定性校验。
set -euo pipefail
cd "$(dirname "$0")/../../.."

FAIL=0
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT
BASE="$TMP_DIR/base.html"
DIFF="$TMP_DIR/accept.diff"
HAVE="$TMP_DIR/have.txt"
REFS="$TMP_DIR/refs.txt"
CSV_MD5="$TMP_DIR/csv.md5"

echo "== ① 存基线 + ② 重生成 =="
cp reality_console/index.html "$BASE"
python3 skills/tp-console/reality_console.py || { echo "FAIL: 重生成失败"; exit 1; }

echo "== ③ 时间戳归零 diff =="
if diff <(sed 's/[0-9]\{4\}-[0-9]\{2\}-[0-9]\{2\} [0-9:]*//g' "$BASE") \
        <(sed 's/[0-9]\{4\}-[0-9]\{2\}-[0-9]\{2\} [0-9:]*//g' reality_console/index.html) > "$DIFF"; then
  echo "PASS: 归零 diff 为空"
else
  echo "REVIEW: $(grep -cE '^[0-9]' "$DIFF" || true) 个变化块："
  cat "$DIFF"
fi

echo "== ④ 图表零孤儿/零缺失 =="
ls reality_console/charts | sed 's|^|charts/|' | sort > "$HAVE"
grep -o 'charts/[A-Za-z0-9_.-]*\.svg' reality_console/index.html | sort -u > "$REFS" || true
orphans="$(comm -13 "$REFS" "$HAVE")"
missing="$(comm -23 "$REFS" "$HAVE")"
if [ -n "$orphans" ]; then
  echo "FAIL: 孤儿图(有文件无引用) $(echo "$orphans" | wc -l) 张:"; echo "$orphans"; FAIL=1
else
  echo "PASS: 零孤儿(共 $(wc -l < "$HAVE") 张)"
fi
if [ -n "$missing" ]; then
  echo "FAIL: 缺失图(有引用无文件):"; echo "$missing"; FAIL=1
else
  echo "PASS: 零缺失"
fi

echo "== ⑤ CSV 连跑哈希稳定 =="
md5sum reality_console/data/*.csv | sort > "$CSV_MD5"
python3 skills/tp-console/reality_console.py > /dev/null || { echo "FAIL: 二次重生成失败"; exit 1; }
if md5sum -c "$CSV_MD5" --quiet 2>/dev/null; then
  echo "PASS: $(wc -l < "$CSV_MD5") 张 CSV 连跑哈希稳定"
else
  echo "FAIL: CSV 连跑不稳定"; FAIL=1
fi

echo "== 结果 =="
if [ "$FAIL" -eq 0 ]; then
  echo "全部 PASS"
else
  echo "存在 FAIL 项"
fi
exit "$FAIL"
