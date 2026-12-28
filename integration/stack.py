"""通过独立 Compose 项目在回环地址启动十一仓合成验收环境，保留各仓数据库和权限边界。"""
from __future__ import annotations

import argparse
import concurrent.futures
import fcntl
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import uuid

HERE = Path(__file__).resolve().parent
PARENT = HERE.parents[1]
LAB = HERE.parent / ".atlas" / "local-cluster"
NAMES = {i: name for i, name, _ in (line.split() for line in (HERE / "repos").read_text().splitlines())}
EDGES = {
    "01": ["02"], "02": [], "03": ["04", "05", "06", "11"], "04": ["01", "02", "05", "08"],
    "05": ["01", "03", "11"], "06": ["01", "02", "03", "04", "05", "08", "11"],
    "07": ["05", "08"], "08": ["02"], "09": ["02", "08"], "10": ["02", "05"], "11": ["02", "03"],
}
# 不继承用户在别处设置的 Compose 项目名、数据库口令和外部服务凭据。
ENV = {k: v for k, v in os.environ.items() if not k.startswith(("ATLAS_", "COMPOSE_", "POSTGRES_", "OLLAMA_"))}


def command(folder: Path, *argv: str, password: str | None = None) -> None:
    """在 folder（Path）执行固定指令及字符串参数。可选 password（str）只走标准输入，无返回，失败抛 CalledProcessError。"""
    subprocess.run(argv, cwd=folder, check=True, env=ENV, text=True,
                   input=None if password is None else password + "\n", timeout=3600)


def project(folder: Path) -> str:
    """从本脚本创建的 folder（Path）读取 Compose 项目名，返回受限 str，目录或内容不符抛 ValueError。"""
    value = (folder / ".env").read_text()
    match = re.search(r"^COMPOSE_PROJECT_NAME=(atlas-[a-z]+-[0-9a-f]{12})$", value, re.M)
    if not match or not match[1].startswith(folder.name + "-") or "ATLAS_SECURE_COOKIE=0\n" not in value:
        raise ValueError("验收配置与本仓项目不一致")
    return match[1]


def compose(folder: Path, *args: str) -> None:
    """对 folder（Path）对应的独立工程应用联调覆盖文件和字符串指令，无返回，失败抛子进程错误。"""
    command(folder, "docker", "compose", "-p", project(folder), "-f", "compose.yaml", "-f", "compose.cli.yaml",
            "-f", "link.json", "--profile", "cli", *args)


def initialize(base_port: int) -> None:
    """用 base_port（int）分配回环端口。只复制运行必需的文件，返回空，已有环境或缺仓抛异常。"""
    if LAB.exists():
        raise SystemExit("已有联调环境。使用 up 复用目录，脚本不会覆盖配置或数据。")
    for name in NAMES.values():
        source = PARENT / name
        if not (source / "scripts/atlas.sh").is_file() or f'PRODUCT = "{name}"' not in (source / "app/core.py").read_text():
            raise SystemExit("缺少正确的相邻仓库 " + name)
    LAB.mkdir(mode=0o700)
    tag = "atlas-check-" + secrets.token_hex(8)
    (LAB / "network").write_text(tag)
    (LAB / "port").write_text(str(base_port))
    incoming = {key: [] for key in NAMES}
    outgoing = {key: {} for key in NAMES}
    for source, destinations in EDGES.items():
        for target in destinations:
            mapping = outgoing[source][NAMES[target]] = {}
            for shop in ("shop-a", "shop-b"):
                token = secrets.token_hex(32)
                mapping[shop] = {"token": token, "url": "http://" + NAMES[target] + ":8000"}
                incoming[target].append({"name": NAMES[source], "shop_id": shop, "token": token})
    for i, name in NAMES.items():
        source, folder = PARENT / name, LAB / name
        folder.mkdir(mode=0o700)
        for key in ("app", "web/src", "web/public", "docs/samples"):
            if (source / key).is_dir():
                shutil.copytree(source / key, folder / key, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.env"))
        for key in ("Dockerfile", ".dockerignore", "compose.yaml", "compose.cli.yaml", "compose.models.yaml", ".env.example",
                    "requirements.txt", "requirements-domain.txt", "scripts/atlas.sh", "web/package.json",
                    "web/package-lock.json", "web/tsconfig.json", "web/index.html", "web/vite.config.ts"):
            (folder / key).parent.mkdir(exist_ok=True, parents=True)
            shutil.copy2(source / key, folder / key)
        # 仅本地验收环境主动选择离线。真实服务的默认 CLI、数据库和供应商配置保持原样。
        command(folder, "./scripts/atlas.sh", "init", "--offline", "--port", str(base_port + int(i)))
        env = {"ATLAS_SERVICES_JSON": json.dumps(incoming[i]), "ATLAS_PEERS_JSON": json.dumps(outgoing[i])}
        link = {"services": {"app": {"environment": env, "networks": {"exchange": {"aliases": [name]}}}},
                "networks": {"exchange": {"external": True, "name": tag}}}
        (folder / "link.json").write_text(json.dumps(link))
    (LAB / "ready").touch()


def launch(i: str, password: str | None) -> None:
    """按编号 i（str）启动并按需用 password（可选 str）播种，无返回，任何命令失败均中止本仓安装。"""
    folder = LAB / NAMES[i]
    if not (folder / "seeded").exists():
        if not password:
            raise SystemExit("首次启动请提供隔离样本口令。")
        command(folder, "./scripts/atlas.sh", "up")
        # 必须在关联凭据启用之前导入，初始化入口会自行复核空库和未联网状态。
        command(folder, "./scripts/atlas.sh", "seed", "--password-stdin", password=password)
        (folder / "seeded").touch()
    compose(folder, "up", "-d", "--wait", "--wait-timeout", "180", "app")
    print(i, NAMES[i], "已就绪", flush=True)


def check(password: str) -> None:
    """使用合成账号密码 password（str）核验各服务身份和跨仓咨询，返回空，异常或证据不符抛错。"""
    import httpx
    base = int((LAB / "port").read_text())
    for i, name in NAMES.items():
        with httpx.Client(base_url=f"http://127.0.0.1:{base+int(i)}", trust_env=False, timeout=90) as client:
            if client.get("/health").raise_for_status().json()["service"] != name:
                raise RuntimeError("端口与预期服务不匹配")
            if i != "06":
                continue
            client.post("/api/auth/login", json={"username": "admin-a", "password": password}).raise_for_status()
            try:
                response = client.post("/api/chat", json={"product_id": "TRAVEL-01", "request_id": uuid.uuid4().hex,
                    "message": "里面有几份指南？能看看图和讲解视频吗？今天多少钱？"}).raise_for_status().json()
                media = response["media"]
                if not (response["mode"] == "connected" and "两份" in response["answer"] and response["sources"]
                        and (response.get("quote") or {}).get("price_cents") == 248000
                        and any(m["kind"] == "image" for m in media)
                        and any(m["kind"] == "video" and m["start_seconds"] == 125 for m in media)):
                    raise RuntimeError("跨仓证据不齐。请确认使用未改动的样本并检查各服务审计记录。")
            finally:
                client.post("/api/auth/logout").raise_for_status()
    print("十一仓健康检查及 A 店知识、图片、125 秒视频和独立核价均通过。")


def main() -> None:
    """从命令行读取动作，不接收函数参数，无返回。参数、项目校验和容器异常时终止执行。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "up", "check", "down"])
    parser.add_argument("--base-port", type=int, default=18600)
    parser.add_argument("--password-stdin", action="store_true")
    options = parser.parse_args()
    os.umask(0o077)
    if not 1024 <= options.base_port <= 65524:
        parser.error("基础端口必须位于 1024 到 65524 之间")
    if LAB.parent.is_symlink() or LAB.is_symlink():
        raise SystemExit("拒绝通过符号链接选择验收目录")
    LAB.parent.mkdir(mode=0o700, exist_ok=True)
    with (LAB.parent / "cluster.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if options.action == "init":
            initialize(options.base_port)
            return
        if not (LAB / "ready").is_file():
            raise SystemExit("先运行 init，或检查初始化失败原因。")
        network = (LAB / "network").read_text()
        if not re.fullmatch("atlas-check-[0-9a-f]{16}", network):
            raise SystemExit("网络名称未通过校验")
        if options.action == "down":
            for name in reversed(list(NAMES.values())):
                compose(LAB / name, "down")
            # 独立部署只清理自身网络。联调总线须在所有端点断开后释放，否则多轮验收会耗尽 Docker 地址池。
            marker = LAB / "network-ready"
            if marker.exists():
                command(LAB, "docker", "network", "rm", network)
                marker.unlink()
            return
        password = None
        if options.action == "check" or any(not (LAB / name / "seeded").exists() for name in NAMES.values()):
            password = sys.stdin.readline().rstrip("\r\n") if options.password_stdin else getpass.getpass("输入独立验收口令 ")
            if not 12 <= len(password) <= 512:
                raise SystemExit("验收口令需为 12 至 512 个字符")
        if options.action == "check":
            check(password)
            return
        if not (LAB / "network-ready").exists():
            command(LAB, "docker", "network", "create", "--internal", network)
            (LAB / "network-ready").touch()
        # 限制并行度避免解压依赖、拉镜像和初始化数据库同时耗尽宿主资源。
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            tasks = [pool.submit(launch, i, password) for i in NAMES]
            for task in tasks:
                task.result()


if __name__ == "__main__":
    main()
