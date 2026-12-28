import { useEffect, useRef, useState } from 'react'
import { Mic, Square } from 'lucide-react'
import { errorText } from './AdvisorKit'

/** 管理由用户逐次允许的浏览器麦克风。参数为时长上限秒数、禁用状态、上下文锁和录音回调，返回录音控制，设备异常显示于原处。 */
export function VoiceRecorder({ seconds, disabled, lock, recorded }: {
  seconds: number; disabled: boolean; lock: (value: boolean) => void; recorded: (audio: Blob) => void
}) {
  const [permission,setPermission] = useState(false)
  const [state,setState] = useState<'idle' | 'waiting' | 'recording'>('idle')
  const [error,setError] = useState('')
  const recorder = useRef<MediaRecorder | null>(null)
  const attempt = useRef(0)
  const timer = useRef(0)
  const supported = window.isSecureContext && !!navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== 'undefined'
  /** 关闭设备上的所有音轨。参数为媒体流，无返回值和异常。 */
  function stopTracks(stream: MediaStream) { for (const track of stream.getTracks()) track.stop() }
  /** 使旧请求失效，关闭设备并释放计时器。无参数、返回值和异常。 */
  function cleanup() {
    attempt.current++
    window.clearTimeout(timer.current)
    const active = recorder.current
    recorder.current = null
    if (active) {
      active.onstop = active.ondataavailable = active.onerror = null
      if (active.state !== 'inactive') active.stop()
      stopTracks(active.stream)
    }
  }
  /** 卸载时即使权限仍在等待也禁止迟到录音。无参数，返回回收函数，无异常。 */
  function release() { return cleanup }
  useEffect(release,[])
  /** 放弃这次采集，不向语音服务发送。无参数、返回值和异常。 */
  function cancel() { cleanup(); setState('idle'); setPermission(false); lock(false) }
  /** 结束录制，等待浏览器交付最后一段音频。无参数、返回值和异常。 */
  function finish() {
    const active = recorder.current
    if (active && active.state !== 'inactive') { active.stop(); stopTracks(active.stream) }
  }
  /** 申请单次麦克风权限，原声音频仅留在当前页面。无参数，返回 Promise<void>，设备和权限错误保留文字通道。 */
  async function start() {
    if (!permission || disabled || state !== 'idle') return
    const key = ++attempt.current
    setError(''); setState('waiting'); lock(true)
    let stream: MediaStream | undefined
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio:{ channelCount:{ideal:1}, echoCancellation:true }, video:false })
      // 浏览器权限框无法由应用取消，晚到的流必须立即关闭，不能在新会话开始采集。
      if (key !== attempt.current) { stopTracks(stream); return }
      const device = new MediaRecorder(stream)
      recorder.current = device
      const chunks: Blob[] = []
      /** 收集设备产生的二进制音频。参数为分片事件，无返回值和异常。 */
      function chunk(event: BlobEvent) { if (event.data.size) chunks.push(event.data) }
      /** 设备断开时丢弃残缺音频。无参数、返回值和异常。 */
      function fail() { cancel(); setError('录音设备异常，请检查权限或改用文字。') }
      /** 回收音轨后仅向本地确认区交付录音。无参数、返回值和异常。 */
      function done() {
        if (key !== attempt.current) return
        const raw = new Blob(chunks,{type:device.mimeType})
        cancel()
        if (raw.size) recorded(raw)
        else setError('未采集到声音，请重试。')
      }
      device.ondataavailable = chunk; device.onstop = done; device.onerror = fail
      // 用户授权仅覆盖当前一次采集，设备断开后沿用浏览器的停止回调释放权限。
      device.start()
      setState('recording')
      // 留出编码尾帧的时长，后台标签页若被系统延迟，发送前仍会严格核验总样本数。
      timer.current = window.setTimeout(finish,seconds*1000 - 350)
    } catch (reason) {
      if (stream) stopTracks(stream)
      if (key !== attempt.current) return
      cancel(); setError(reason instanceof DOMException ? '无法使用麦克风，请检查设备权限或改用文字。' : errorText(reason))
    }
  }
  /** 单次明确授权，录制结束自动撤销。无参数、返回值和异常。 */
  function toggle() { setPermission(!permission) }
  if (!supported) return <small>使用麦克风需要启用安全连接及浏览器录音权限。</small>
  return <div className="stack">
    {state === 'idle' ? <><label className="check"><input type="checkbox" checked={permission} onChange={toggle} disabled={disabled}/>
      我已获得本次声音的录制和发送授权，同意由本店配置的服务识别。</label>
      <button type="button" disabled={!permission || disabled} onClick={start}><Mic/>开始录音</button></> :
      <><span role="status">{state === 'waiting' ? '等待设备授权…' : '正在录音，最长 ' + seconds + ' 秒'}</span>
        {state === 'recording' && <button type="button" onClick={finish}><Square/>结束录音</button>}
        <button type="button" onClick={cancel}>取消录音</button></>}
    {error && <small role="alert">{error}</small>}
  </div>
}
