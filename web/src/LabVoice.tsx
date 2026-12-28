import { useEffect, useRef, useState, type FormEvent } from 'react'
import { AudioLines, RefreshCw, Square } from 'lucide-react'
import { api, ApiError } from './api'
import { errorText, Reading, requestId, type Turn, type useResource } from './AdvisorKit'
import { VoiceRecorder } from './VoiceRecorder'
import type { Playback } from './AnswerAudio'

export type Capabilities = { asr: boolean; tts: boolean; rtc: boolean; authorized: boolean; mode: string; sample_rate: number; max_seconds: number }
type Props = {
  session: string; sku: string; busy: boolean; lock: (busy: boolean) => void; pending: string
  remember: (id: string) => void; receive: (result: Turn) => void; started: (request: string) => void
  play: (data: Playback) => void; config: ReturnType<typeof useResource<Capabilities>>
}
type Job = { id: string; session: string; sku: string; data: ArrayBuffer; consent: 'synthetic' | 'authorized'; rtc: boolean; speak: boolean }
const names: Record<string,string> = { disabled:'未配置', local:'本地模型', http:'远程服务', mixed:'混合部署' }

/** 为 HTTP 和 RTC 生成同一份小端单声道数据。参数为本地音频对象与时长上限秒数，返回完整帧的二进制 Promise，解码或长度非法时抛错。 */
async function samples(source: Blob, seconds: number) {
  if (!source.size || source.size > 6000000) throw new Error('音频为空或超过 6 MB。')
  const decoder = new OfflineAudioContext(1,1,16000)
  let data: AudioBuffer
  try { data = await decoder.decodeAudioData(await source.arrayBuffer()) }
  catch { throw new Error('设备无法解码本次音频，请检查音频格式。') }
  if (data.numberOfChannels !== 1 || data.length < 3200 || data.length > seconds*16000) throw new Error('需要 0.2 至 ' + seconds + ' 秒的单声道声音。')
  const input = data.getChannelData(0)
  // 每帧有 320 个采样，末帧不足部分保持零值，重试时重用这份二进制，避免音频摘要发生变化。
  const buffer = new ArrayBuffer(Math.ceil(data.length / 320) * 640)
  const view = new DataView(buffer)
  for (let index=0; index<input.length; index++) {
    const value = Math.max(-1,Math.min(1,input[index]))
    view.setInt16(index*2,Math.round(value*(value < 0 ? 32768 : 32767)),true)
  }
  return buffer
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
function communicate(channel: RTCDataChannel, data: ArrayBuffer, signal: AbortSignal, receive: (turn: Turn) => void) {
  /** 绑定单次连接的事件。参数为成功和失败回调，无返回值，异步异常交给拒绝回调。 */
  function connect(resolve: (blob: Blob) => void, reject: (error: Error) => void) {
    let sequence = 0
    const count = data.byteLength / 640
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
        const pcm = new Uint8Array(data,sequence*640,640)
        channel.send(packet(0,sequence,pcm))
        for (let i=0; i<640; i++) parity[i] ^= pcm[i]
        if (sequence % 4 === 3) { channel.send(packet(1,sequence-3,parity)); parity.fill(0) }
        sequence++
        // 按绝对时钟排下一帧，避免连续计时器把主线程调度开销累积成音频抖动。
        timer = window.setTimeout(send,Math.max(0,clock + sequence*20 - performance.now()))
      } catch { fail() }
    }
    /** 通道开放后开始推送。无参数、返回值和异常。 */
    function ready() { if (!clock) { clock = performance.now(); send() } }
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
    else if (channel.readyState === 'open') ready()
  }
  return new Promise<Blob>(connect)
}

/** 组织真实识别、咨询和播报。参数为授权能力、关联商品和会话、忙碌状态、恢复和播报回调，返回语音面板，失败允许重试或回到文字。 */
export function LabVoice({ session, sku, busy, lock, receive, remember, started, play, config, pending }: Props) {
  const [running,setRunning] = useState(false)
  const [note,setNote] = useState('')
  const [retry,setRetry] = useState<Job>()
  const [recording,setRecording] = useState<Blob>()
  const [mic,setMic] = useState(false)
  const [rtc,setRtc] = useState(false)
  const [speak,setSpeak] = useState(true)
  const operation = useRef<AbortController | null>(null)
  const options = config.error ? undefined : config.data
  const disabled = busy || !sku || config.loading || !!pending
  const canRecord = !!options?.authorized && mic
  const canRtc = !!options?.rtc && typeof RTCPeerConnection !== 'undefined'
  /** 终止本轮传输。无参数、返回值和异常。 */
  function stop() { operation.current?.abort() }
  /** 卸载时停止通道。无参数，返回释放方法，无异常。 */
  function release() { return stop }
  useEffect(release,[])
  /** 切换商品或会话时丢弃尚未发送的声音，防止误发。无参数、返回值和异常。 */
  function clearAudio() { setRecording(undefined); setRetry(undefined); setNote('') }
  useEffect(clearAudio,[session,sku])
  /** 放弃或成功恢复时清除原始音频。无参数、返回值和异常。 */
  function resolved() { if (!pending) { setRetry(undefined); setRecording(undefined) } }
  useEffect(resolved,[pending])
  /** 保存本地录音供单独确认。参数为录音二进制对象，无返回值和异常。 */
  function captured(data: Blob) { setRecording(data); setNote('录音已结束，尚未发送。') }
  /** 改用另一种明确授权的输入方式。无参数、返回值和异常。 */
  function source() { setMic(!mic); clearAudio() }
  /** 更新传输方式。无参数、返回值和异常。 */
  function transport() { setRtc(!rtc) }
  /** 更新接收本轮答复后是否自动播报。无参数、返回值和异常。 */
  function toggleSpeech() { setSpeak(!speak) }
  /** 上传当前确认的声音或同编号重试。参数为本地音频对象或已编码任务，返回 Promise<void>，所有错误显示于当前面板。 */
  async function run(input: Blob | Job) {
    if (busy || !options?.asr || !sku || operation.current || config.loading) return
    const abort = new AbortController()
    operation.current = abort
    const timeout = window.setTimeout(stop,90000)
    let peer: RTCPeerConnection | undefined
    let job: Job | undefined
    let delivered: Turn | undefined
    let submitted = false
    setRunning(true); lock(true); setNote('正在检查本次音频…')
    try {
      job = input instanceof Blob ? {
        data:await samples(input,options.max_seconds), consent:canRecord ? 'authorized' : 'synthetic',
        sku, session, id:requestId(), rtc:rtc && canRtc, speak:speak && options.tts,
      } : input
      const current = job
      abort.signal.throwIfAborted()
      if (current.sku !== sku || current.session !== session || (current.consent === 'authorized' && !options.authorized)) throw new Error('会话或授权已变化，请重新录制。')
      const params = { consent:current.consent, request_id:current.id, product_id:sku, ...(session ? { session_id:session } : {}) }
      /** 校验响应归属再交给文字区。参数为答复对象，无返回值，错配或中止时抛出异常。 */
      function text(turn: Turn) {
        abort.signal.throwIfAborted()
        if (turn.request_id !== current.id || turn.product_id !== sku || turn.channel !== 'voice' || (session && turn.session_id !== session)) throw new Error('语音答复与会话不匹配。')
        delivered = turn; setRetry(undefined); setRecording(undefined); receive(turn)
        if (current.rtc) setNote('已收到文字，正在接收语音。')
      }
      /** 仅在真正开始发送音频前登记恢复编号，协商失败无需恢复咨询。无参数、返回值和异常。 */
      function begin() { submitted = true; remember(current.id); started(current.id); setNote('正在识别并核对商品资料…') }
      if (job.rtc) {
        setNote('正在建立 WebRTC 数据通道…')
        peer = new RTCPeerConnection({ iceServers:[] })
        const channel = peer.createDataChannel('advisor-pcm-v1',{ ordered:true })
        await peer.setLocalDescription(await peer.createOffer())
        await gather(peer,abort.signal)
        const offer = { type:'offer', sdp:peer.localDescription?.sdp, ...params }
        const answer = await api<RTCSessionDescriptionInit>('/api/voice/offer',{ method:'POST', body:JSON.stringify(offer), signal:abort.signal })
        abort.signal.throwIfAborted()
        await peer.setRemoteDescription(answer)
        begin()
        const audio = await communicate(channel,job.data,abort.signal,text)
        if (delivered && current.speak && !abort.signal.aborted) play({id:delivered.id,audio})
      } else {
        begin()
        const turn = await api<Turn>('/api/voice/consult?' + new URLSearchParams(params), {
          method:'POST', headers:{'Content-Type':'application/octet-stream'}, body:job.data, signal:abort.signal,
        })
        text(turn)
        if (current.speak) play({id:turn.id})
      }
      setNote('语音咨询已完成。')
    } catch (reason) {
      const uncertain = !(reason instanceof ApiError) || !reason.status || reason.status >= 500 || [409,429].includes(reason.status)
      // 已收到文字时禁止再提交咨询，播报失败只能按原消息编号重取音频。
      if (submitted && !delivered) {
        if (job && uncertain) setRetry(job)
        else remember('')
      }
      setNote(abort.signal.aborted ? '语音传输已停止，请核对咨询记录。' : errorText(reason))
    } finally {
      window.clearTimeout(timeout); peer?.close(); operation.current = null; setRunning(false); lock(false)
    }
  }
  /** 提交经当前用途确认的输入。参数为表单事件，无返回值，读取异常由上传方法展示。 */
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (disabled) return
    if (canRecord) { if (recording) void run(recording); return }
    const form = new FormData(event.currentTarget)
    const file = form.get('audio')
    if (!(file instanceof File) || !form.has('consent')) return
    if (!file.name.toLowerCase().endsWith('.wav')) { setNote('请选择单声道合成 WAV。'); return }
    void run(file)
  }
  /** 使用原请求编号、会话与音频重试。无参数、返回值和异常。 */
  function resend() { if (retry && retry.id === pending) void run(retry) }
  return <details className="panel voice-lab"><summary><AudioLines size={16}/> 语音咨询</summary>
    <div className="stack"><div className="between"><small>服务配置 · {options ? names[options.mode] ?? options.mode : '待核对'}</small>
      <button className="icon-btn" aria-label="重新检查语音配置" onClick={config.refresh} disabled={busy || config.loading}><RefreshCw/></button></div>
      <Reading state={config}/>
      {options && <small>识别{options.asr ? '已配置' : '未配置'} · 播报{options.tts ? '已配置' : '未配置'}</small>}
      {options && (!options.asr || options.sample_rate !== 16000) && <p>当前无法发起语音咨询，可以直接发送文字。</p>}
      {options?.asr && options.sample_rate === 16000 && <form className="stack" onSubmit={submit}>
        {options.authorized && <div className="actions"><button type="button" aria-pressed={!mic} onClick={source} disabled={!mic || disabled}>合成文件</button>
          <button type="button" aria-pressed={mic} onClick={source} disabled={mic || disabled}>授权录音</button></div>}
        {canRecord ? recording ? <button type="button" onClick={clearAudio} disabled={disabled}>丢弃录音</button> :
          <VoiceRecorder seconds={options.max_seconds} disabled={disabled} lock={lock} recorded={captured}/> :
          <fieldset className="bare stack" key={session + ':' + sku} disabled={disabled}>
            <label>单声道 WAV · 0.2 至 {options.max_seconds} 秒<input type="file" name="audio" accept=".wav,audio/wav" required/></label>
            <label className="check"><input type="checkbox" required name="consent"/>仅发送获授权的合成声音至本店配置的语音服务。</label>
          </fieldset>}
        {canRtc && <label className="check"><input type="checkbox" checked={rtc} onChange={transport} disabled={disabled}/>使用 WebRTC 数据通道</label>}
        {options.tts && <label className="check"><input type="checkbox" onChange={toggleSpeech} checked={speak} disabled={disabled}/>自动播报本轮答复</label>}
        {running ? <button type="button" onClick={stop}><Square/>结束语音</button> :
          retry && retry.id === pending ? <button type="button" onClick={resend} disabled={busy || config.loading}>重试原语音</button> :
          (!canRecord || recording) && <button className="primary" disabled={disabled}>{rtc && canRtc ? '发起 WebRTC 咨询' : '发送语音咨询'}</button>}
      </form>}
      {note && <p role="status">{note}</p>}
    </div></details>
}
