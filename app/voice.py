"""音频丢包对照、客户端观测及限时的兼容语音服务边界。"""

import io
import json
import math
import os
import random
import struct
import subprocess
import sys
import wave
from importlib.util import find_spec
from pathlib import Path
from threading import BoundedSemaphore
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import update

from .core import audit
from .records import Turn, missing
from .retrieval import percentile, safe
from .workbench import DB, Manager, User

router = APIRouter()
FRAME = 640
STEP = 20
BLOCK = 4
MAX_FRAMES = 1500


class Network(BaseModel):
    """网络实验可复现参数。每帧二十毫秒，丢包率限制在闭区间内。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    loss: float = Field(default=.5, ge=0, le=1)
    burst: bool = False
    fec: bool = True
    seed: int = Field(default=42, ge=0, le=2**31 - 1)
    adaptive: bool | None = None
    frames: int = Field(default=500, ge=20, le=MAX_FRAMES, multiple_of=BLOCK)
    one_way_ms: int = Field(default=40, ge=0, le=500)
    jitter_ms: int = Field(default=30, ge=0, le=250)


class Timing(BaseModel):
    """浏览器主动上报用户可见首字、完整显示与可选的音频播放时刻。"""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    first_text_ms: float = Field(gt=0, le=300000)
    complete_ms: float = Field(gt=0, le=300000)
    first_audio_ms: float | None = Field(None, gt=0, le=300000)

    @model_validator(mode="after")
    def chronological(self) -> "Timing":
        """检查本对象的完整答复时长不早于首字，无其他参数，返回自身，时序非法抛 ValueError。"""
        if self.complete_ms < self.first_text_ms:
            raise ValueError("完整回复不能早于首字")
        return self


def parity(frames: list[bytes]) -> bytes:
    """对一组等长 PCM 帧做异或校验，返回 bytes，长度异常抛 ValueError。"""
    checksum = 0
    for frame in frames:
        if len(frame) != FRAME:
            raise ValueError("帧长度错误")
        checksum ^= int.from_bytes(frame, "little")
    return checksum.to_bytes(FRAME, "little")


class Playout:
    """同时供 WebRTC 与实验使用的按序接收缓冲，每组最多纠正一个缺失数据包。"""

    def __init__(self, fec: bool, adaptive: bool, base_ms: int = 40):
        """用纠错和自适应布尔开关及 int 单向时延初始化缓冲，返回 None，无异常。"""
        self.fec = fec
        self.adaptive = adaptive
        self.base_ms = base_ms
        self.arrivals: dict[int, tuple[float, bytes]] = {}
        self.protection: dict[int, tuple[float, bytes]] = {}

    def push(self, seq: int, payload: bytes, arrival: float, protection: bool = False) -> None:
        """加入 int 序号、音频字节、到达毫秒和校验标记，无返回，越界或错长抛 ValueError。"""
        if not 0 <= seq < MAX_FRAMES or len(payload) != FRAME or (protection and seq % BLOCK):
            raise ValueError("非法音频帧")
        target = self.protection if protection else self.arrivals
        # 仅保存最早到达的包，避免乱序重发覆盖可用数据。
        if seq not in target or arrival < target[seq][0]:
            target[seq] = (arrival, payload)

    def drain(self, count: int) -> tuple[bytes, dict]:
        """按 int 帧总数计算截止时间及恢复结果，返回 PCM 与明细元组，无效帧数抛 ValueError。"""
        if not 0 < count <= MAX_FRAMES:
            raise ValueError("音频时长越界")
        delays = []
        recovered = late = stalls = missing = lost = 0
        broken = False
        jitter = 0.
        previous = None
        output = bytearray()
        # 每个判定仅观察播放截止前已到达的包，避免离线回放偷看未来。
        events = sorted((arrival, seq) for seq, (arrival, _) in self.arrivals.items() if seq < count)
        cursor = 0
        deadline = 0.
        for seq in range(count):
            target = min(180., max(20., 20. + 4 * jitter)) if self.adaptive else 20.
            if self.fec:
                target = max(target, 80.)
            deadline = max(deadline, seq * STEP + self.base_ms + target)
            delays.append(target)
            while cursor < len(events) and events[cursor][0] <= deadline:
                arrival, index = events[cursor]
                transit = arrival - index * STEP
                if previous is not None:
                    jitter += (abs(transit - previous) - jitter) / 16
                previous = transit
                cursor += 1
            packet = self.arrivals.get(seq)
            piece = packet[1] if packet and packet[0] <= deadline else None
            if piece is None:
                lost += int(packet is None)
                late += int(packet is not None)
                group = seq - seq % BLOCK
                check = self.protection.get(group)
                if self.fec and check and check[0] <= deadline and group + BLOCK <= count:
                    companions = [self.arrivals.get(i) for i in range(group, group + BLOCK) if i != seq]
                    if all(x is not None and x[0] <= deadline for x in companions):
                        piece = parity([check[1]] + [x[1] for x in companions])
                        recovered += 1
            if piece is None:
                missing += 1
                stalls += int(not broken)
            broken = piece is None
            output.extend(piece if piece is not None else bytes(FRAME))
        return bytes(output), {"frames": count, "duration_ms": count * STEP, "lost": lost,
              "actual_loss": lost / count, "late": late, "missing": missing, "recovered": recovered,
              "stalls": stalls, "stall_ms": missing * STEP, "buffer_ms": percentile(delays),
              "jitter_ms": round(jitter, 3), "integrity": (count - missing) / count, "intelligibility": None}


def simulate(settings: Network) -> dict:
    """对 Network 指定的随机或连续丢包运行合成波形实验，返回可复现字典，帧非法抛 ValueError。"""
    adaptive = settings.adaptive if settings.adaptive is not None else settings.fec
    receiver = Playout(settings.fec, adaptive, settings.one_way_ms)
    rng = random.Random(settings.seed)
    correction = random.Random(settings.seed + 1)
    signal = [struct.pack("<320h", *(int(10000 * math.sin((j + i * 320) * .173)) for j in range(320)))
              for i in range(settings.frames)]
    dropped = False
    for index, chunk in enumerate(signal):
        # 保持开关两侧的原始包丢失序列相同。突发模式以八帧为一组决定丢弃。
        if not settings.burst or index % 8 == 0:
            dropped = rng.random() < settings.loss
        offset = max(0, settings.one_way_ms + rng.uniform(-settings.jitter_ms, settings.jitter_ms))
        if not dropped:
            receiver.push(index, chunk, index * STEP + offset)
        if index % BLOCK == BLOCK - 1 and settings.fec and correction.random() >= settings.loss:
            first = index + 1 - BLOCK
            wait = max(0, settings.one_way_ms + correction.uniform(-settings.jitter_ms, settings.jitter_ms))
            receiver.push(first, parity(signal[first:index+1]), index * STEP + wait, True)
    pcm, metrics = receiver.drain(settings.frames)
    correct = sum(pcm[i * FRAME:(i + 1) * FRAME] == original for i, original in enumerate(signal))
    return {**settings.model_dump(), **metrics, "mode": "synthetic-pcm", "adaptive": adaptive,
            "integrity": correct / settings.frames, "rtt_ms": 2 * settings.one_way_ms,
            "jitter_bound_ms": settings.jitter_ms, "redundancy": .25 if settings.fec else 0}


@router.post("/experiments/network")
def network(body: Network, session: DB, me: Manager) -> dict:
    """接受网络参数、数据库与管理身份，返回本次本地实验字典，数据库异常向上传递。"""
    result = simulate(body)
    audit(session, me, "advisor.network", "synthetic-pcm", result)
    session.commit()
    return result


@router.post("/messages/{key}/timing")
def timing(key: str, body: Timing, session: DB, me: User) -> dict:
    """按本轮号 str、客户端观测、事务和本人身份补充延迟，返回时刻字典，重复篡改抛 HTTPException。"""
    # 客户端可能在文字显示和音频开始时分别回报，同一轮的首次观测不应被竞争写入覆盖。
    row = session.scalar(update(Turn).where(Turn.shop_id == me.shop_id, Turn.id == key,
        Turn.owner == me.user_id, Turn.status == "done").values(status="done").returning(Turn))
    if row is None:
        missing(session, me, "timing")
    supplied = body.model_dump(exclude_none=True)
    if any(row.metrics.get(k, v) != v for k, v in supplied.items()):
        raise HTTPException(409, "不可覆盖已有计时记录")
    row.metrics = {**row.metrics, **supplied, "timing_source": "client"}
    session.commit()
    return supplied


def wav(pcm: bytes) -> bytes:
    """将 16 kHz 单声道有符号 PCM 字节封装为 WAV，返回 bytes，编码失败抛 wave.Error。"""
    data = io.BytesIO()
    with wave.open(data, "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(pcm)
    return data.getvalue()


# 限流按进程计算。原生模型异常退出不会杀死 Web 进程，超时也不会无限持有用户的计算槽。
_slots = BoundedSemaphore(2)


class Transcript(str):
    """与既有文本转写兼容，只额外保留规范化语气及可验证的置信度，不暴露供应商原始字段。"""

    emotion: str
    confidence: float | None


def speech_root() -> str:
    """检查环境中的受托语音根地址，无参数，返回 URL 字符串，配置不安全时抛 HTTPException。"""
    root = os.getenv("ADVISOR_SPEECH_BASE_URL", "").strip().rstrip("/")
    try:
        parts = urlsplit(root)
        local = parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1", "::1"}
        if (not parts.hostname or parts.query or parts.fragment or parts.username is not None
                or parts.password is not None or parts.port == 0 or not (parts.scheme == "https" or local)):
            raise ValueError
    except ValueError as exc:
        raise HTTPException(503, "语音服务未配置或地址不安全，请切换文字") from exc
    return root


def backend(kind: str) -> str:
    """按环节字符串 asr 或 tts 返回已配置的后端名称，权重缺失、依赖或远端地址异常抛 HTTPException。"""
    directory = os.getenv(f"ADVISOR_{kind.upper()}_DIR")
    if directory:
        folder = Path(directory)
        names = ("model.int8.onnx", "tokens.txt") if kind == "asr" else ("model.onnx", "tokens.txt", "lexicon.txt")
        if (not folder.is_absolute() or not find_spec("sherpa_onnx") or not find_spec("numpy")
                or not all((folder / name).is_file() for name in names)):
            raise HTTPException(503, "本地语音依赖或权重不完整")
        return "local"
    speech_root()
    return "http"


def capabilities() -> dict:
    """只检查进程配置与模型文件，无参数，返回能力字典，配置异常按不可用报告，不向外部发送探测。"""
    channels = {}
    for kind in ("asr", "tts"):
        try:
            channels[kind] = backend(kind)
        except HTTPException:
            channels[kind] = None
    available = set(channels.values()) - {None}
    return {"asr": bool(channels["asr"]), "tts": bool(channels["tts"]),
            "mode": "mixed" if len(available) > 1 else next(iter(available), "disabled"),
            "rtc": os.getenv("ADVISOR_RTC") == "1" and bool(channels["asr"]) and find_spec("aiortc") is not None,
            "authorized": os.getenv("ADVISOR_AUTHORIZED_VOICE") == "1",
            "sample_rate": 16000, "max_seconds": MAX_FRAMES * STEP // 1000}


def local_infer(kind: str, payload: bytes) -> bytes:
    """把识别或合成任务名 str 和输入 bytes 送受限子进程，返回结果字节，繁忙、超时或模型异常抛 HTTPException。"""
    if not _slots.acquire(blocking=False):
        raise HTTPException(429, "语音推理繁忙，请稍后重试")
    try:
        folder = os.environ["ADVISOR_ASR_DIR" if kind == "asr" else "ADVISOR_TTS_DIR"]
        # 指令、工作程序和模型目录由部署控制，音频和正文只通过管道传递，不出现在进程参数与系统日志里。
        timeout = os.getenv("ADVISOR_SPEECH_TIMEOUT", "25")
        if not timeout.isdecimal() or len(timeout) > 3 or not 1 <= int(timeout) <= 120:
            raise HTTPException(503, "语音超时配置无效")
        output = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("speech_cpu.py")), kind, folder],
            input=payload, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=int(timeout),
            env={"OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "1", "LANG": "C.UTF-8"})
        return output.stdout
    except (KeyError, OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(503, "本地语音模型执行失败或超时，请切换文字") from exc
    finally:
        _slots.release()


class AudioTransport(httpx.HTTPTransport):
    """限定上游字节数，拒绝压缩响应，防止在调用方检查大小之前读入过大波形。"""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """执行 httpx.Request 并返回有界 Response，非成功状态、压缩或超限抛 HTTPException，传输错误上抛。"""
        response = super().handle_request(request)
        try:
            limit = 65536 if request.url.path.endswith("/transcriptions") else 4_000_000
            if not response.is_success or response.headers.get("content-encoding", "identity") != "identity":
                raise HTTPException(503, "语音服务响应异常，请切换文字")
            content = bytearray()
            for part in response.iter_raw():
                if len(content) + len(part) > limit:
                    raise HTTPException(503, "语音服务响应超限")
                content.extend(part)
            return httpx.Response(response.status_code, content=bytes(content))
        finally:
            response.close()


def speech(path: str, **kwargs) -> httpx.Response:
    """用语音路径字符串和请求选项访问运营配置的兼容端点，返回 HTTP 响应，配置、网络或协议异常抛 HTTPException。"""
    root = speech_root()
    key = os.getenv("ADVISOR_SPEECH_KEY")
    if not _slots.acquire(blocking=False):
        raise HTTPException(429, "语音服务繁忙，请稍后重试")
    try:
        headers = {"Accept-Encoding": "identity"}
        if key:
            headers["Authorization"] = "Bearer " + key
        with httpx.Client(timeout=httpx.Timeout(12, connect=3), trust_env=False, follow_redirects=False,
                          transport=AudioTransport(trust_env=False)) as client:
            response = client.post(root + "/audio/" + path, headers=headers, **kwargs)
            if not response.is_success or len(response.content) > 4_000_000:
                raise HTTPException(503, "语音服务无法响应，请切换文字")
            return response
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        raise HTTPException(503, "语音服务超时或配置异常，请切换文字") from exc
    finally:
        _slots.release()


def transcribe(pcm: bytes) -> str:
    """按本地或远端配置识别授权的 PCM 字节，返回带受控语气的 str，长度、置信度、非语言或协议异常抛 HTTPException。"""
    if not FRAME * 10 <= len(pcm) <= FRAME * MAX_FRAMES or len(pcm) % FRAME:
        raise HTTPException(422, "音频长度无效，请切换文字")
    if backend("asr") == "local":
        content = local_infer("asr", pcm)
    else:
        content = speech("transcriptions", files={"file": ("voice.wav", wav(pcm), "audio/wav")},
                         data={"language": "zh", "model": os.getenv("ADVISOR_ASR_MODEL", "whisper-1")}).content
    try:
        data = json.loads(content)
        text, confidence = data["text"], data.get("confidence")
        event = str(data.get("event", "")).strip("<|>").lower()
        if (not isinstance(text, str) or not 1 <= len(text.strip()) <= 1000 or event not in {"", "speech"}
                or confidence is not None and (type(confidence) not in (int, float) or not .65 <= confidence <= 1)):
            raise ValueError
        output = Transcript(text.strip())
        mood = str(data.get("emotion", "")).strip("<|>").lower()
        output.emotion = mood if mood in {"neutral", "sad", "angry", "happy", "fearful"} else "unknown"
        output.confidence = confidence
        return output
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        raise HTTPException(422, "语音识别不可靠，请切换文字") from exc


def synthesize(text: str, *, calm: bool = False) -> bytes:
    """按核准文本 str 和安抚布尔位生成 WAV 字节，返回完整 PCM 波形，危险文本、超限或音频损坏抛 HTTPException。"""
    if not safe(text) or len(text) > 1500:
        raise HTTPException(422, "该答复不适合语音播报")
    if backend("tts") == "local":
        content = local_infer("calm" if calm else "tts", text.encode())
    else:
        content = speech("speech", json={"model": os.getenv("ADVISOR_TTS_MODEL", "tts-1"),
                         "voice": os.getenv("ADVISOR_VOICE", "alloy"), "input": text,
                         "response_format": "wav", "speed": .91 if calm else 1.0}).content
    try:
        with wave.open(io.BytesIO(content), "rb") as stream:
            rate, channels, total = stream.getframerate(), stream.getnchannels(), stream.getnframes()
            if (not 8000 <= rate <= 48000 or channels not in (1, 2) or not 0 < total <= rate * 60
                    or stream.getsampwidth() != 2 or len(stream.readframes(total)) != total * channels * 2):
                raise wave.Error("音频时长、格式或帧数异常")
            # 重封装去掉上游可能附带的元数据和尾部内容。
            stream.rewind()
            pcm = stream.readframes(total)
        clean = io.BytesIO()
        with wave.open(clean, "wb") as output:
            output.setparams((channels, 2, rate, 0, "NONE", ""))
            output.writeframes(pcm)
        return clean.getvalue()
    except (EOFError, wave.Error, ValueError, struct.error, OverflowError) as exc:
        raise HTTPException(503, "语音服务返回了无效音频") from exc
