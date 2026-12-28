"""短时独立 CPU 推理进程。固定模型格式和二进制管道，不记录用户音频、转写或服务密钥。"""

import io
import json
import sys
import wave
from pathlib import Path

import numpy as np
import sherpa_onnx as sherpa


def recognize(folder: Path, raw: bytes) -> bytes:
    """读取 Path 下的本地识别模型和 16kHz PCM 字节，返回转写及情绪 JSON 字节，模型错误抛 RuntimeError。"""
    recognizer = sherpa.OfflineRecognizer.from_sense_voice(
        model=str(folder / "model.int8.onnx"), tokens=str(folder / "tokens.txt"),
        num_threads=2, language="auto", use_itn=True, provider="cpu",
    )
    stream = recognizer.create_stream()
    stream.accept_waveform(16000, np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768)
    recognizer.decode_stream(stream)
    result = stream.result
    return json.dumps({"text": result.text, "emotion": getattr(result, "emotion", ""),
                       "event": getattr(result, "event", "")}, ensure_ascii=False).encode()


def speak(folder: Path, text: str, calm: bool) -> bytes:
    """用 Path 内的授权 VITS 模型合成已审文本 str，按 calm 布尔值调语速，返回 WAV 字节，配置错误抛 ValueError。"""
    config = sherpa.OfflineTtsConfig(
        model=sherpa.OfflineTtsModelConfig(
            vits=sherpa.OfflineTtsVitsModelConfig(model=str(folder / "model.onnx"),
                lexicon=str(folder / "lexicon.txt"), tokens=str(folder / "tokens.txt")),
            num_threads=2, provider="cpu",
        ),
        rule_fsts=str(folder / "number.fst") if (folder / "number.fst").is_file() else "",
    )
    if not config.validate():
        raise ValueError("本地合成配置不可用")
    # 语音角色由部署的权重固定，访客无法要求复刻某个人的声音。
    audio = sherpa.OfflineTts(config).generate(text, sid=0, speed=.91 if calm else 1.0)
    samples = np.asarray(audio.samples, dtype=np.float32)
    if not 0 < len(samples) <= 60 * audio.sample_rate or not np.isfinite(samples).all():
        raise ValueError("本地音频长度异常")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as output:
        output.setparams((1, 2, audio.sample_rate, 0, "NONE", ""))
        output.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return buffer.getvalue()


def main() -> None:
    """从标准输入和固定的进程参数接收字节与模式字符串，结果写标准输出，无返回，协议或推理异常以非零退出码上报。"""
    action, path = sys.argv[1:]
    data = sys.stdin.buffer.read(960001)
    if not data or len(data) > 960000 or action not in ("asr", "tts", "calm"):
        raise ValueError("错误的语音任务")
    result = recognize(Path(path), data) if action == "asr" else speak(Path(path), data.decode(), action == "calm")
    sys.stdout.buffer.write(result)


if __name__ == "__main__":
    main()
