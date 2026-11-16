"""容器用宿主机代理转发器(基础设施,非诊断工具,不进 TOOLS 白名单)。

背景(2026-11-12 实测):宿主机 Clash 只监听 127.0.0.1:7897,bridge 网络
的 doctor 容器经 host-gateway 访问必被拒(Connection refused)——
market/ukrbonds/newswatch 的沙箱内复现与探针全部失真。本脚本以
network_mode: host 的 sidecar(compose 服务 proxy-relay)跑在同一镜像里:
0.0.0.0:7898 → 127.0.0.1:7897;容器侧 TPD_PROXY=http://host.docker.internal:7898。
不动 Clash 配置(允许局域网是用户级开关),doctor 自身保持 bridge 隔离。

支持通过环境变量 TPD_RELAY_PORT(默认 7898)与 TPD_UPSTREAM_PROXY_PORT(默认 7897)
自定义端口,方便新人适配不同本地代理软件(如 v2ray/sing-box)。
用法:python3 -m src.tools.proxy_relay(由 compose 拉起,前台常驻)
"""
import os
import socket
import threading

LISTEN_HOST = os.environ.get("TPD_RELAY_HOST", "0.0.0.0")
LISTEN_PORT = int(os.environ.get("TPD_RELAY_PORT", "7898"))
UPSTREAM_HOST = os.environ.get("TPD_UPSTREAM_PROXY_HOST", "127.0.0.1")
UPSTREAM_PORT = int(os.environ.get("TPD_UPSTREAM_PROXY_PORT", "7897"))
BUF = 65536


def _pipe(src: socket.socket, dst: socket.socket) -> None:
    try:
        while True:
            data = src.recv(BUF)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        src.close()
        dst.close()


def _handle(client: socket.socket) -> None:
    try:
        upstream = socket.create_connection((UPSTREAM_HOST, UPSTREAM_PORT), timeout=10)
    except OSError:
        client.close()
        return
    threading.Thread(target=_pipe, args=(client, upstream), daemon=True).start()
    _pipe(upstream, client)


def main() -> None:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((LISTEN_HOST, LISTEN_PORT))
    srv.listen(64)
    print(f"[proxy-relay] {LISTEN_HOST}:{LISTEN_PORT} → "
          f"{UPSTREAM_HOST}:{UPSTREAM_PORT}(每连接双线程直通)", flush=True)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=_handle, args=(conn,), daemon=True).start()


if __name__ == "__main__":
    main()
