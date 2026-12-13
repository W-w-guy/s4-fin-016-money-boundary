# -*- coding: utf-8 -*-
"""本地 PostgreSQL 起停：固定端口、CREATE_NO_WINDOW（绝不弹窗、绝不用 DETACHED）。

跨平台取 postgres 可执行文件目录，优先级：
  1) 环境变量 PG_BIN
  2) PATH 里的 initdb（系统安装的 PostgreSQL）
  3) 常见安装位置：Windows 的 pgserver 内嵌包 / Linux 的 /usr/lib/postgresql/*/bin

买家如果已有自己的 PostgreSQL，完全不必跑本脚本，直接设 DATABASE_URL 指向它即可。
"""
import glob
import os
import shutil
import socket
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)          # tools/ 的上一级才是交付根
PGDATA = os.path.join(ROOT, "_pgdata2882")
SOCKDIR = os.path.join(ROOT, "_pgsock2882")   # 仅 Unix：Debian/Ubuntu 默认 socket 目录在 /var/run/postgresql，普通用户不可写
PORT = 55435
SUFFIX = ".exe" if os.name == "nt" else ""
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
URL = "postgresql://postgres@127.0.0.1:%d/postgres" % PORT


def find_bin():
    """返回含 initdb / postgres 的目录；找不到就抛 SystemExit 并给出可操作的提示。"""
    env = os.environ.get("PG_BIN")
    if env and os.path.exists(os.path.join(env, "initdb" + SUFFIX)):
        return env
    w = shutil.which("initdb")
    if w:
        return os.path.dirname(w)
    cands = []
    # Windows：pgserver 内嵌包
    cands += glob.glob(os.path.join(sys.prefix, "Lib", "site-packages", "pgserver",
                                    "pginstall", "bin"))
    # Linux / macOS：系统安装
    cands += sorted(glob.glob("/usr/lib/postgresql/*/bin"), reverse=True)
    cands += ["/usr/local/pgsql/bin", "/opt/homebrew/opt/postgresql/bin"]
    for c in cands:
        if os.path.exists(os.path.join(c, "initdb" + SUFFIX)):
            return c
    raise SystemExit(
        "找不到 PostgreSQL 可执行文件。三种解法任选其一：\n"
        "  a) 装一个 PostgreSQL 16（Windows 可 pip install pgserver，Linux 用 apt install postgresql-16）\n"
        "  b) 设环境变量 PG_BIN 指向含 initdb 的目录\n"
        "  c) 不跑本脚本，自己起库并把 DATABASE_URL 指向它（推荐，详见 README）")


def port_open(p=PORT, host="127.0.0.1"):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((host, p)) == 0


def init_if_needed(bin_dir):
    if os.path.isdir(PGDATA) and os.path.exists(os.path.join(PGDATA, "PG_VERSION")):
        return False
    os.makedirs(PGDATA, exist_ok=True)
    cmd = [os.path.join(bin_dir, "initdb" + SUFFIX), "-D", PGDATA, "-U", "postgres",
           "-E", "UTF8", "--locale=C"]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise SystemExit("initdb 失败：%s" % (r.stderr or r.stdout)[-500:])
    return True


def start():
    bin_dir = find_bin()
    init_if_needed(bin_dir)
    if port_open():
        print("PG already listening on %d" % PORT)
        return None
    log = open(os.path.join(ROOT, "_pg.log"), "ab")
    cmd = [os.path.join(bin_dir, "postgres" + SUFFIX), "-D", PGDATA,
           "-h", "127.0.0.1", "-p", str(PORT)]
    if os.name != "nt":
        # Debian/Ubuntu 的 PostgreSQL 编译时把默认 unix_socket_directories 设为
        # /var/run/postgresql，普通用户写不进去，启动会在建锁文件那一步 FATAL。
        # 显式指定一个自己可写的目录；Windows 没有 unix socket，不能传这个参数。
        os.makedirs(SOCKDIR, exist_ok=True)
        cmd += ["-k", SOCKDIR]
    p = subprocess.Popen(cmd, stdout=log, stderr=log, creationflags=NO_WINDOW)
    for _ in range(60):
        if port_open():
            print("PG started pid=%d port=%d bin=%s" % (p.pid, PORT, bin_dir))
            return p
        time.sleep(0.5)
    raise SystemExit("PG 启动超时，见 _pg.log")


def stop():
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/IM", "postgres.exe", "/T"],
                       capture_output=True, creationflags=NO_WINDOW)
    else:
        # 只停本脚本起的那个实例，不碰系统上别的 PostgreSQL
        subprocess.run([os.path.join(find_bin(), "pg_ctl"), "-D", PGDATA, "-m", "fast", "stop"],
                       capture_output=True)
    print("stop requested")


if __name__ == "__main__":
    act = sys.argv[1] if len(sys.argv) > 1 else "start"
    if act == "start":
        start()
    elif act == "stop":
        stop()
    elif act == "url":
        print(URL)
    else:
        raise SystemExit("用法：python tools/pgdev.py [start|stop|url]")
