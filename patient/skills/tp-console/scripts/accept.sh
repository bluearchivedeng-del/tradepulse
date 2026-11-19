#!/usr/bin/env bash
# tp-console 验收协议一键化(判例全部固化):
#   ①存基线 ②重生成 ③时间戳归零 diff(每段必须可解释为意图改动)
#   ④图表零孤儿/零缺失(2026-11-12 产物归一:乌债图迁入本目录 charts/,
#     reports/ 退役,无跨目录引用)
#   ⑤CSV 连跑哈希稳定(导出必须带主键 ORDER BY)
# 用法: bash skills/tp-console/scripts/accept.sh   (从项目根或任意目录均可)
set -u
cd "$(dirname "$0")/../../.."          # 项目根

FAIL=0
BASE=$(mktemp /tmp/tp-accept-base.XXXXXX.html)
DIFF=/tmp/tp-accept.diff

echo "== ① 存基线 + ② 重生成 =="
cp reality_console/index.html "$BASE"
python3 skills/tp-console/reality_console.py || { echo "FAIL: 重生成失败"; exit 1; }

echo "== ③ 时间戳归零 diff =="
if diff <(sed 's/[0-9]\{4\}-[0-9]\{2\}-[0-9]\{2\} [0-9:]*//g' "$BASE") \
        <(sed 's/[0-9]\{4\}-[0-9]\{2\}-[0-9]\{2\} [0-9:]*//g' reality_console/index.html) > "$DIFF"; then
  echo "PASS: 归零 diff 为空"
else
  echo "REVIEW: $(grep -cE '^[0-9]' "$DIFF") 个变化块——逐段核对,每段必须能解释为本次意图改动(解释不了=错改):"
  cat "$DIFF"
fi

echo "== ④ 图表零孤儿/零缺失 =="
ls reality_console/charts | sed 's|^|charts/|' | sort > /tmp/tp-accept-have.txt
grep -o 'charts/[A-Za-z0-9_.-]*\.svg' reality_console/index.html | sort -u > /tmp/tp-accept-refs.txt
orphans=$(comm -13 /tmp/tp-accept-refs.txt /tmp/tp-accept-have.txt)
missing=$(comm -23 /tmp/tp-accept-refs.txt /tmp/tp-accept-have.txt)
if [ -n "$orphans" ]; then
  echo "FAIL: 孤儿图(有文件无引用) $(echo "$orphans" | wc -l) 张:"; echo "$orphans"; FAIL=1
else
  echo "PASS: 零孤儿(共 $(wc -l < /tmp/tp-accept-have.txt) 张)"
fi
if [ -n "$missing" ]; then
  echo "FAIL: 缺失图(有引用无文件):"; echo "$missing"; FAIL=1
else
  echo "PASS: 零缺失"
fi

echo "== ⑤ CSV 连跑哈希稳定 =="
md5sum reality_console/data/*.csv | sort > /tmp/tp-accept-csv.md5
python3 skills/tp-console/reality_console.py > /dev/null || { echo "FAIL: 二次重生成失败"; exit 1; }
if md5sum -c /tmp/tp-accept-csv.md5 --quiet 2>/dev/null; then
  echo "PASS: $(wc -l < /tmp/tp-accept-csv.md5) 张 CSV 连跑哈希稳定"
else
  echo "FAIL: CSV 连跑不稳定(导出缺主键 ORDER BY?)"; FAIL=1
fi

echo "== 结果 =="
if [ "$FAIL" -eq 0 ]; then
  echo "全部 PASS(diff 为空即零错删;REVIEW 项请人工逐段归因)"
else
  echo "存在 FAIL 项,先修复再继续"
fi
exit $FAIL
