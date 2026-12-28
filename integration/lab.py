"""按场景创建临时多仓环境。每仓独立解释器、SQLite、文件目录和认证密钥。"""

import json
import os
import secrets
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
import tempfile
from tempfile import TemporaryDirectory

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
REPOS = {int(number): name for number, name, _ in
         (line.split(maxsplit=2) for line in (HERE / "repos").read_text().splitlines())}


class Lab:
    """在场景内复用各仓的登录会话，保留真实跨仓 HTTP 状态和模型输入检查结果。"""

    def __init__(self, root: Path, numbers: tuple[int, ...], stack: ExitStack) -> None:
        """接收目录、仓号元组和资源栈，构造空会话及一次性凭证，无返回值，未知仓号抛 KeyError。"""
        self.root = root
        self.stack = stack
        self.password = secrets.token_urlsafe(24)
        self.processes: dict[str, subprocess.Popen] = {}
        self.users: dict[tuple[int, str], httpx.Client] = {}
        self.names = [REPOS[n] for n in numbers]
        self.tokens = {(src, dst, shop): secrets.token_urlsafe(36)
                       for src in self.names for dst in self.names if src != dst for shop in ("shop-a", "shop-b")}

    def start(self, name: str) -> subprocess.Popen:
        """启动一个仓名字符串指定的服务，返回进程对象，文件或启动错误抛 OSError。"""
        services = [{"name": src, "shop_id": shop, "token": token}
                    for (src, dst, shop), token in self.tokens.items() if dst == name]
        peers = {dst: {shop: {"url": f"http://{dst}.test", "token": self.tokens[name, dst, shop]}
                       for shop in ("shop-a", "shop-b")} for dst in self.names if dst != name}
        routes = {f"{dst}.test": str(self.root / (dst + ".sock")) for dst in peers}
        env = {
            "PATH": os.environ["PATH"], "PYTHONPATH": str(ROOT / name),
            "HOME": str(self.root), "TMPDIR": str(self.root), "PYTHONDONTWRITEBYTECODE": "1",
            "ATLAS_LLM_MODE": "offline", "QA_PASSWORD": self.password, "QA_ROUTES": json.dumps(routes),
            "ATLAS_SECURE_COOKIE": "0", "ATLAS_BOOTSTRAP_SCHEMA": "1", "ATLAS_DATA_DIR": str(self.root / name),
            "ATLAS_SERVICES_JSON": json.dumps(services), "ATLAS_PEERS_JSON": json.dumps(peers),
        }
        if name in self.processes:
            env.update(QA_RECOVER="1")
        if name == "atlas-harness":
            env.update(HARNESS_PROVIDER="gateway", OPENAI_MODEL="atlas-auto")
        if name == "atlas-coach" and "atlas-gateway" in self.names:
            env.update(COACH_MODEL_MODE="gateway")
        log = self.stack.enter_context((self.root / (name + ".log")).open("w"))
        proc = subprocess.Popen([sys.executable, str(HERE / "worker.py")], cwd=self.root, env=env,
                                stdout=log, stderr=subprocess.STDOUT)
        self.stack.callback(stop, proc)
        self.processes[name] = proc
        return proc

    def wait_ready(self, name: str) -> None:
        """按仓名等待本机探针成功。参数为仓名字符串，无返回值，启动失败抛 RuntimeError。"""
        health = self.connect(name)
        deadline = time.monotonic() + 50
        while time.monotonic() < deadline and self.processes[name].poll() is None:
            try:
                if health.get("/health", timeout=1).json().get("service") == name:
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.1)
        raise RuntimeError(name + " 无法启动 " + (self.root / (name + ".log")).read_text()[-2200:])

    def restart(self, number: int) -> None:
        """以原隔离库重启本场景的指定仓。参数为仓号整数，无返回值，启动失败抛 RuntimeError。"""
        name = REPOS[number]
        stop(self.processes[name])
        self.start(name)
        self.wait_ready(name)

    def connect(self, name: str) -> httpx.Client:
        """为仓名字符串创建无代理的本地客户端，返回 Client，初始化异常由 HTTP 库抛出。"""
        transport = httpx.HTTPTransport(uds=str(self.root / (name + ".sock")), trust_env=False)
        return self.stack.enter_context(httpx.Client(base_url=f"http://{name}.test", timeout=40,
                                                      transport=transport, trust_env=False))

    def user(self, number: int, username: str = "admin-a") -> httpx.Client:
        """按仓号和用户名取得已登录客户端，返回 Client，登录异常抛 HTTPStatusError。"""
        key = (number, username)
        if key not in self.users:
            client = self.connect(REPOS[number])
            client.post("/api/auth/login", json={"username": username, "password": self.password}).raise_for_status()
            self.users[key] = client
        return self.users[key]

    def evidence(self, number: int, file: str = "calls") -> list[str]:
        """读取仓号对应的文件名指定的脱敏证据，返回字符串列表，文件缺失抛 FileNotFoundError。"""
        return (self.root / REPOS[number] / file).read_text().splitlines()


def stop(proc: subprocess.Popen) -> None:
    """关闭本场景创建的子进程。参数为进程对象，无返回值，系统错误抛 OSError。"""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


@contextmanager
def cluster(*numbers: int) -> Iterator[Lab]:
    """按整数仓号列表启动独立场景，迭代返回 Lab，启动失败抛 RuntimeError，退出回收全部子进程。"""
    tmp = Path(tempfile.gettempdir())
    tmp.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=tmp, prefix="qa-") as root, ExitStack() as stack:
        lab = Lab(Path(root), numbers, stack)
        for name in lab.names:
            lab.start(name)
        for name in lab.names:
            lab.wait_ready(name)
        yield lab
