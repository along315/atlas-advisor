import { useEffect, useRef, useState } from 'react'
import { AudioLines, Square } from 'lucide-react'
import { api } from './api'
import { errorText, type Turn } from './AdvisorKit'

export type Playback = { id: string; audio?: Blob }

/** 按服务端授权过的答复编号播放一次语音。参数为答复、可选的自动播报指令和实播计时回调，返回播放器，失败保持文字可读。 */
export function AnswerAudio({ turn, automatic, playing }: { turn: Turn; automatic?: Playback; playing: (id: string) => void }) {
  const [src,setSrc] = useState('')
  const [note,setNote] = useState('')
  const [loading,setLoading] = useState(false)
  const operation = useRef<AbortController | null>(null)
  const player = useRef<HTMLAudioElement>(null)
  const observed = useRef(false)
  const address = useRef('')
  /** 取消下载，停止播放并回收本地音频。无参数、返回值和异常。 */
  function dispose() {
    operation.current?.abort()
    operation.current = null
    player.current?.pause()
    if (address.current) URL.revokeObjectURL(address.current)
    address.current = ''
  }
  /** 主动关闭本条音频。无参数、返回值和异常。 */
  function stop() { dispose(); setSrc(''); setLoading(false); setNote(''); observed.current = false }
  /** 以本店消息编号申请合成或播放本轮收到的 RTC 音频。参数为可选自动播放对象，返回 Promise<void>，合成、播放故障可重试。 */
  async function load(request?: Playback) {
    if (operation.current) return
    stop()
    const controller = new AbortController()
    operation.current = controller
    setLoading(true)
    /** 限制合成等待时间，防止设备端一直处于加载状态。无参数、返回值和异常。 */
    function expire() { controller.abort() }
    const timer = window.setTimeout(expire,45000)
    try {
      // 服务端重新校验会话归属和引用版本。绝不允许前端把问题、报价或任意文本拼到合成请求。
      const data = request?.audio ?? await api<Blob>('/api/messages/' + encodeURIComponent(turn.id) + '/speech', { method:'POST', signal:controller.signal })
      if (!(data instanceof Blob) || data.size < 44 || data.size > 4000000) throw new Error('未收到有效的语音文件。')
      const view = new DataView(await data.slice(0,12).arrayBuffer())
      if (view.getUint32(0) !== 0x52494646 || view.getUint32(8) !== 0x57415645) throw new Error('播报音频格式异常。')
      controller.signal.throwIfAborted()
      if (!player.current || operation.current !== controller) return
      const url = URL.createObjectURL(data)
      address.current = url; setSrc(url)
      observed.current = !!request
      player.current.src = url
      try { await player.current.play() }
      catch {
        if (operation.current === controller) { observed.current = false; setNote('请点击播放器播放。') }
      }
    } catch (reason) {
      if (operation.current === controller) setNote((controller.signal.aborted ? '合成超时。' : errorText(reason)) + ' 可保留文字答复。')
    } finally {
      window.clearTimeout(timer)
      if (operation.current === controller) { operation.current = null; setLoading(false) }
    }
  }
  /** 在明确选择语音答复时触发一次播放。无参数，返回清理函数，播放异常由加载方法展示。 */
  function autoPlay() {
    if (automatic?.id === turn.id) void load(automatic)
    else stop()
    return dispose
  }
  useEffect(autoPlay,[automatic,turn.id])
  /** 手动播报不计入自动语音链路时延。无参数、返回值和异常。 */
  function read() { void load() }
  /** 浏览器确实开始播放才记录首音。无参数、返回值和异常。 */
  function audible() {
    if (observed.current) { observed.current = false; playing(turn.request_id) }
  }
  /** 显示设备无法解码的声音。无参数、返回值和异常。 */
  function failed() { stop(); setNote('设备不能播放此音频，可重试播报。') }
  return <div className="answer-audio">
    {src || loading ? <button className="small ghost" onClick={stop}><Square/>{loading ? '取消播报' : '关闭播报'}</button> :
      <button className="small ghost" onClick={read}><AudioLines/>{note ? '重新播报' : '语音播报'}</button>}
    <audio ref={player} controls hidden={!src} aria-label="本轮语音答复" onPlaying={audible} onError={failed}/>
    {note && <small role="status">{note}</small>}
  </div>
}
