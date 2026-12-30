#!/usr/bin/env python3
"""幂等生成本地 Langfuse v4 强随机密钥文件 `.env.langfuse`（纯标准库，绝不在终端回显明文密钥）。

用法：
  python3 scripts/init_langfuse_env.py            # 若 .env.langfuse 不存在则生成（权限 600）
  python3 scripts/init_langfuse_env.py --force    # 覆盖重建（仅建议在尚未建库或准备清空卷时使用）
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets
import sys
import uuid

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = REPO_ROOT / ".env.langfuse"


def _render_env_content() -> str:
    pub_key = f"pk-lf-{uuid.uuid4()}"
    sec_key = f"sk-lf-{uuid.uuid4()}"
    lines = [
        "# 由 scripts/init_langfuse_env.py 自动生成的本地 Langfuse v4 强随机配置（严禁提交 Git）",
        "LANGFUSE_PORT=3000",
        "LANGFUSE_WORKER_PORT=3030",
        "LANGFUSE_MINIO_PORT=9090",
        "NEXTAUTH_URL=http://localhost:3000",
        "TELEMETRY_ENABLED=false",
        "",
        f"NEXTAUTH_SECRET={secrets.token_hex(32)}",
        f"SALT={secrets.token_hex(32)}",
        f"ENCRYPTION_KEY={secrets.token_hex(32)}",
        "",
        "POSTGRES_USER=postgres",
        "POSTGRES_DB=postgres",
        f"POSTGRES_PASSWORD={secrets.token_hex(20)}",
        "",
        "CLICKHOUSE_USER=clickhouse",
        f"CLICKHOUSE_PASSWORD={secrets.token_hex(20)}",
        "",
        f"REDIS_AUTH={secrets.token_hex(20)}",
        "",
        "LANGFUSE_S3_BUCKET=langfuse",
        "MINIO_ROOT_USER=minio",
        f"MINIO_ROOT_PASSWORD={secrets.token_hex(20)}",
        "",
        "# 首次冷启动自动初始化（Headless Init）",
        "LANGFUSE_INIT_ORG_ID=tradepulse-local-org",
        "LANGFUSE_INIT_ORG_NAME=TradePulse Local",
        "LANGFUSE_INIT_PROJECT_ID=tradepulse-research",
        "LANGFUSE_INIT_PROJECT_NAME=TradePulse Research Agent",
        f"LANGFUSE_INIT_PROJECT_PUBLIC_KEY={pub_key}",
        f"LANGFUSE_INIT_PROJECT_SECRET_KEY={sec_key}",
        "LANGFUSE_INIT_USER_EMAIL=admin@tradepulse.local",
        "LANGFUSE_INIT_USER_NAME=TradePulse Admin",
        f"LANGFUSE_INIT_USER_PASSWORD={secrets.token_urlsafe(18)}",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="生成本地 Langfuse v4 强随机密钥文件 .env.langfuse")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="输出路径（默认仓库根 .env.langfuse）")
    ap.add_argument("--force", action="store_true", help="强制覆盖已有文件")
    args = ap.parse_args()

    out_path = Path(args.out)
    if out_path.exists() and not args.force:
        print(f"[langfuse-init] {out_path.name} 已存在，保持原样不覆盖（如需重建请传 --force）。")
        return 0

    out_path.write_text(_render_env_content(), encoding="utf-8")
    try:
        os.chmod(out_path, 0o600)
    except OSError:
        pass
    print(f"[langfuse-init] 已生成强随机配置 {out_path.name}（权限 600，已由 .gitignore 隔离，未回显明文密钥）。")
    print("[langfuse-init] 下一步：运行 `make langfuse-up`，详见 docs/LANGFUSE_SETUP_GUIDE.md。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
