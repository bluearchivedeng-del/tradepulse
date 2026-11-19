#!/usr/bin/env bash
# trade-pulse 本地日常采集(2026-11-02 起替代 GitHub Actions CI——用户裁决全部动作本地运行)
# 由 crontab 每日 10:30 调用;亦可手动:bash tools/daily.sh
# 2026-11-16 随迁 tp-agent/patient:采集容器化(compose collector 服务,cron 走
#   docker compose run)。代理地址经 TPA_DAILY_PROXY 注入——容器内走 proxy-relay
#   (host.docker.internal:7898),宿主机手动跑默认仍是本机 Clash 127.0.0.1:7897。
# 故障隔离:各步独立失败不中断(与原 CI 的 _safe 精神一致);日志由 crontab 重定向
set -u
cd "$(dirname "$0")/.."
mkdir -p data/logs data/backup
PROXY="${TPA_DAILY_PROXY:-http://127.0.0.1:7897}"

echo "===== $(date '+%F %T') 本地日常采集开始 ====="

# ① 全量采集(直连;Google News 直连会失败,由 ② 代理补齐;单源故障 _safe 自动隔离)
python3 main.py collect

# ② 哨兵补跑(Google News 需本机 Clash 代理;幂等 upsert,重复跑无副作用)
https_proxy="$PROXY" python3 - <<'EOF' || echo "[daily] newswatch 代理补跑失败(Clash 未开?),跳过"
import json, sys; sys.path.insert(0, ".")
from tp import db, newswatch
cfg = json.load(open("config.json"))
conn = db.connect(); newswatch.run(conn, cfg); conn.close()
EOF

# ②b FRO 运价代理补跑(Yahoo 腿,§一 AIS 可能失真判定消费;幂等重跑)
https_proxy="$PROXY" python3 - <<'EOF' || echo "[daily] market 代理补跑失败(Clash 未开?),跳过"
import json, sys; sys.path.insert(0, ".")
from tp import db, market
cfg = json.load(open("config.json"))
conn = db.connect(); market.run(conn, cfg); conn.close()
EOF

# ②c 乌债日频补跑(Markets Insider 腿,§七 乌债表+图;直连慢超时,必须代理;幂等重跑)
https_proxy="$PROXY" python3 - <<'EOF' || echo "[daily] ukrbonds MI 日频补跑失败(Clash 未开?),跳过"
import json, sys; sys.path.insert(0, ".")
from tp import db, ukrbonds
cfg = json.load(open("config.json"))
conn = db.connect(); ukrbonds.run_mi(conn, cfg); conn.close()
EOF

# ③ 重生成唯一产物(控制台;内部自带乌债图刷新;代码在 skills/tp-console/)
python3 skills/tp-console/reality_console.py

# ④ 数据库本地快照(替代原 CI 的 GitHub Release 云端备份;保留最近 14 份)
python3 - <<'EOF' || echo "[daily] 数据库备份失败,跳过(采集结果不受影响)"
import sqlite3, gzip, shutil, time
from pathlib import Path
bak = Path("data/backup"); bak.mkdir(exist_ok=True)
dst = bak / ("db-" + time.strftime("%Y%m%d") + ".gz")
tmp = bak / "db-tmp"
s = sqlite3.connect("data/trade_pulse.db")
d = sqlite3.connect(tmp)
s.backup(d)          # 在线快照,不锁库
d.close(); s.close()
with open(tmp, "rb") as fi, gzip.open(dst, "wb") as fo:
    shutil.copyfileobj(fi, fo)
tmp.unlink()
olds = sorted(bak.glob("db-*.gz"))
for p in olds[:-14]:
    p.unlink()
print(f"[backup] {dst.name}({dst.stat().st_size // 1024} KB);目录共保留 {len(list(bak.glob('db-*.gz')))} 份")
EOF

python3 main.py status
echo "===== $(date '+%F %T') 完成 ====="
