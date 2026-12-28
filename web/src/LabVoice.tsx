import { useEffect, useRef, useState, type FormEvent } from 'react'
import { AudioLines, Square } from 'lucide-react'
import { api } from './api'
import { errorText, requestId, type Turn } from './AdvisorKit'

type Props = {
  session: string; sku: string; busy: boolean; lock: (busy: boolean) => void
  remember: (id: string) => void; receive: (result: Turn) => void
  started: (request: string) => void; playing: (request: string) => void
}

/** 在本机解码合成 WAV，统一转换成 16 kHz 单声道浮点样本。参数为浏览器文件，返回音频数组 Promise，格式或时长异常抛出错误。 */
async function samples(file: File) {
  if (!file.name.toLowerCase().endsWith('.wav') || !file.size || file.size > 6000000) throw new Error('请选择不超过 6 MB 的合成 WAV。')
  const decoder = new OfflineAudioContext(1,1,16000)
  const data = await decoder.decodeAudioData(await file.arrayBuffer())
  if (data.numberOfChannels !== 1 || data.length < 3200 || data.length > 480000) throw new Error('仅接受 0.2 至 30 秒单声道合成 WAV。')
  return data.getChannelData(0)
}

/** 编排一个带大端序号的二进制消息。参数为帧类型、起始序号及 PCM 字节，返回二进制包，非法长度抛出范围异常。 */
function packet(kind: number, sequence: number, bytes: Uint8Array) {
  const buffer = new ArrayBuffer(643)
  const view = new DataView(buffer)
  view.setUint8(0,kind); view.setUint16(1,sequence,false)
  new Uint8Array(buffer,3).set(bytes)
  return buffer
}

/** 等待本机 RTC 候选收集，不配置第三方中继。参数为连接对象和取消信号，返回 Promise<void>，取消时抛出异常。 */
async function gather(peer: RTCPeerConnection, signal: AbortSignal) {
  for (let index=0; index<60 && peer.iceGatheringState !== 'complete'; index++) {
    signal.throwIfAborted()
    /** 延迟读取候选状态。参数为定时完成回调，无返回值和异常。 */
    function wait(done: () => void) { window.setTimeout(done,50) }
    await new Promise<void>(wait)
  }
}

/** 以固定的二十毫秒节奏发送合成帧，接收已审核文字和语音。参数为通道、采样、取消信号及文字回调，返回 WAV 二进制 Promise，协议错误或断开时抛出异常。 */
function communicate(channel: RTCDataChannel, data: Float32Array, signal: AbortSignal, receive: (turn: Turn) => void) {
  /** 绑定单次连接的事件。参数为成功和失败回调，无返回值，异步异常交给拒绝回调。 */
  function connect(resolve: (blob: Blob) => void, reject: (error: Error) => void) {
    let sequence = 0
    const count = Math.ceil(data.length / 320)
    const chunks: ArrayBuffer[] = []
    const parity = new Uint8Array(640)
    let timer = 0
    let clock = 0
    let received = false
    let length = 0
    /** 移除定时器和事件，防止关闭后继续传输。无参数、返回值和异常。 */
    function cleanup() {
      window.clearTimeout(timer)
      signal.removeEventListener('abort', fail)
      channel.onopen = channel.onclose = channel.onmessage = channel.onerror = null
    }
    /** 上报真实通道错误，保留文本入口。无参数、返回值和异常。 */
    function fail() { cleanup(); reject(new Error(received ? '已收到文字答复，语音播放不可用。' : '语音中断，请继续使用文字。')) }
    /** 发送有序音频块，每四帧附加一帧纠错数据。无参数、返回值，通道异常由失败分支处理。 */
    function send() {
      if (channel.readyState !== 'open' || signal.aborted) { fail(); return }
      try {
        if (sequence === count) { channel.send(JSON.stringify({ frames:count })); return }
        const pcm = new Uint8Array(640)
        const view = new DataView(pcm.buffer)
        for (let index=0; index<320; index++) {
          const value = Math.max(-1,Math.min(1,data[sequence*320+index] ?? 0))
          view.setInt16(2*index,Math.round(value*(value < 0 ? 32768 : 32767)),true)
        }
        channel.send(packet(0,sequence,pcm))
        for (let i=0; i<640; i++) parity[i] ^= pcm[i]
        if (sequence % 4 === 3) { channel.send(packet(1,sequence-3,parity)); parity.fill(0) }
        sequence++
        // 按绝对时钟排下一帧，避免连续计时器把主线程调度开销累积成音频抖动。
        timer = window.setTimeout(send,Math.max(0,clock + sequence*20 - performance.now()))
      } catch { fail() }
    }
    /** 通道开放后开始推送。无参数、返回值和异常。 */
    function ready() { clock = performance.now(); send() }
    /** 解析受检文本和二进制语音。参数为数据通道消息，无返回值，越界或解析错误转入失败分支。 */
    function message(event: MessageEvent) {
      try {
        if (event.data instanceof ArrayBuffer) {
          length += event.data.byteLength
          if (!received || length > 4000000) { fail(); return }
          chunks.push(event.data); return
        }
        const envelope = JSON.parse(event.data)
        if (envelope.type === 'text' && !received) { receive(envelope.turn); received = true }
        else if (envelope.type === 'done' && received && length) { cleanup(); resolve(new Blob(chunks,{ type:'audio/wav' })) }
        else fail()
      } catch { fail() }
    }
    signal.addEventListener('abort',fail,{ once:true })
    channel.binaryType = 'arraybuffer'; channel.onclose = fail; channel.onerror = fail; channel.onmessage = message; channel.onopen = ready
    if (signal.aborted) fail()
  }
  return new Promise<Blob>(connect)
}

/** 使用明确授权的合成音频进行单轮 WebRTC 联调。参数为会话、商品、锁和回读回调，返回实验入口，协商失败时保留文字通道。 */
export function LabVoice({ session, sku, busy, lock, receive, remember, started, playing }: Props) {
  const [running,setRunning] = useState(false)
  const [note,setNote] = useState('')
  const [audio,setAudio] = useState('')
  const operation = useRef<AbortController | null>(null)
  const player = useRef<HTMLAudioElement>(null)
  const request = useRef('')
  /** 终止当前连接。无参数、返回值和异常。 */
  function stop() { operation.current?.abort() }
  /** 卸载时停止通道。无参数，返回释放方法，无异常。 */
  function release() { return stop }
  useEffect(release,[])
  /** 释放已使用的音频地址。无参数，返回清理函数，无异常。 */
  function audioLifetime() {
    /** 浏览器释放本轮二进制。无参数、返回值和异常。 */
    return function revoke() { if (audio) URL.revokeObjectURL(audio) }
  }
  useEffect(audioLifetime,[audio])
  /** 跟踪设备实际开始播放，不把下载完成等同于听到声音。无参数、返回值和异常。 */
  function play() { playing(request.current) }
  /** 发起单轮实验。参数为表单事件，返回 Promise<void>，所有错误转为可见提示并释放本轮资源。 */
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const file = form.get('audio')
    if (!(file instanceof File) || !form.has('consent') || busy || operation.current) return
    const abort = new AbortController()
    operation.current = abort
    const timeout = window.setTimeout(stop,60000)
    let peer: RTCPeerConnection | undefined
    let delivered = false
    setAudio(''); setRunning(true); lock(true); setNote('正在建立受信语音通道…')
    try {
      const data = await samples(file)
      abort.signal.throwIfAborted()
      peer = new RTCPeerConnection({ iceServers:[] })
      const channel = peer.createDataChannel('advisor-pcm-v1',{ ordered:true })
      await peer.setLocalDescription(await peer.createOffer())
      await gather(peer,abort.signal)
      const id = requestId()
      request.current = id
      const offer = { type:'offer', sdp:peer.localDescription?.sdp, consent:'synthetic', request_id:id, session_id:session || undefined, product_id:sku }
      const answer = await api<RTCSessionDescriptionInit>('/api/voice/offer',{ method:'POST', body:JSON.stringify(offer), signal:abort.signal })
      abort.signal.throwIfAborted()
      /** 接收属于当前咨询的答复。参数为后端完整轮次，无返回值，标识不匹配时抛出异常。 */
      function text(turn: Turn) {
        if (turn.request_id !== id || turn.product_id !== sku) throw new Error('语音答复与请求不匹配。')
        delivered = true; receive(turn); setNote('已收到文字，正在接收合成语音。')
      }
      await peer.setRemoteDescription(answer)
      setNote('正在传输合成语音…'); remember(id); started(id)
      const result = await communicate(channel,data,abort.signal,text)
      const url = URL.createObjectURL(result)
      setAudio(url); setNote('已收到本轮语音。')
      if (player.current) {
        player.current.src = url
        try { await player.current.play() } catch { setNote('请点击播放器试听。') }
      }
    } catch (reason) {
      setNote(abort.signal.aborted ? '语音连接已结束，可继续文字咨询。' : errorText(reason))
      if (delivered) remember('')
    } finally {
      window.clearTimeout(timeout); peer?.close(); operation.current = null; setRunning(false); lock(false)
    }
  }
  return <details className="panel voice-lab"><summary><AudioLines size={16}/> 合成语音联调</summary>
    <form className="stack" onSubmit={submit}>
      <label>单声道 WAV · 0.2 至 30 秒<input type="file" name="audio" accept=".wav,audio/wav" required disabled={busy}/></label>
      <label className="check"><input type="checkbox" required name="consent" disabled={busy}/>仅使用获授权的合成声音，允许发送至本店配置的语音服务。</label>
      {running ? <button type="button" onClick={stop}><Square/>结束语音</button> : <button disabled={busy || !sku}>发起 WebRTC 咨询</button>}
      {note && <p role="status">{note}</p>}<audio ref={player} hidden={!audio} controls onPlaying={play} src={audio || undefined}/>
    </form></details>
}
