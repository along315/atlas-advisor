import { useEffect, useRef, useState } from 'react'
import { Mic, MicOff, Volume2 } from 'lucide-react'

type Recognition = {
  lang: string; processLocally: boolean; start: () => void; abort: () => void
  onresult: ((event: { results: SpeechRecognitionResultList }) => void) | null
  onerror: (() => void) | null; onend: (() => void) | null
}
type SpeechBrowser = typeof window & { SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition }

/** 只允许设备端识别，结果需确认后发送。参数为文本回填函数、错误提示函数和禁用状态，返回语音按钮，失败回退文字输入。 */
export function Dictation({ fill, message, disabled }: { fill: (text: string) => void; message: (text: string) => void; disabled: boolean }) {
  const active = useRef<Recognition | null>(null)
  const [listening, setListening] = useState(false)
  /** 解绑事件后停止录音，避免页面切换后的迟到识别改变新会话。无参数、返回值和异常。 */
  function stop() {
    const recognition = active.current
    if (!recognition) return
    recognition.onend = recognition.onresult = recognition.onerror = null
    active.current = null
    recognition.abort()
  }
  /** 组件切换时回收拾音。无参数，返回清理函数，无异常。 */
  function release() { return stop }
  useEffect(release, [])
  /** 提交和切换操作期间终止设备听写，防止过期结果覆盖新输入。无参数、返回值和异常。 */
  function suspend() { if (disabled) { stop(); setListening(false) } }
  useEffect(suspend,[disabled])
  /** 清除收音状态。无参数、返回值和异常。 */
  function finish() { setListening(false); active.current = null }
  /** 识别不可用时提示。无参数、返回值和异常。 */
  function fail() { message('设备端中文识别不可用，请检查语言包和麦克风权限，或改用文字。'); finish() }
  /** 提取首条识别候选。参数为浏览器识别事件，无返回值和异常。 */
  function receive(event: { results: SpeechRecognitionResultList }) {
    const value = event.results[0]?.[0]?.transcript
    if (value) fill(value)
    else fail()
  }
  /** 在用户主动点击后切换本机语音。无参数、返回值，设备异常转为明确提示。 */
  function toggle() {
    if (active.current) { stop(); finish(); return }
    message('')
    const browser = window as SpeechBrowser
    const Engine = browser.SpeechRecognition ?? browser.webkitSpeechRecognition
    try {
      // 无设备端能力时不调用默认识别服务，避免语音离开设备。
      if (!Engine) { fail(); return }
      const recognition = new Engine()
      if (!('processLocally' in recognition)) { fail(); return }
      recognition.processLocally = true
      recognition.lang = 'zh-CN'
      recognition.onresult = receive; recognition.onerror = fail; recognition.onend = finish
      active.current = recognition
      recognition.start()
      setListening(true)
    } catch { fail() }
  }
  return <button type="button" className="ghost" disabled={disabled && !listening} aria-pressed={listening} onClick={toggle}>
    {listening ? <><MicOff/>停止听写</> : <><Mic/>本机听写</>}</button>
}

/** 通过本地中文音色朗读已核准答复。参数为答复字符串，返回播放按钮，设备异常保留文字。 */
export function Speak({ answer }: { answer: string }) {
  const [note, setNote] = useState('')
  const [playing, setPlaying] = useState(false)
  const own = useRef<SpeechSynthesisUtterance | null>(null)
  /** 停止本条朗读。无参数、返回值和异常。 */
  function stop() { if (own.current) { window.speechSynthesis.cancel(); own.current = null } }
  /** 离开会话时停止语音。无参数，返回释放函数，无异常。 */
  function release() { return stop }
  useEffect(release, [])
  /** 匹配本机中文语音。参数为浏览器语音对象，返回布尔值，无异常。 */
  function local(voice: SpeechSynthesisVoice) { return voice.localService && /^zh/i.test(voice.lang) }
  /** 同步朗读状态。无参数、返回值和异常。 */
  function end() { setPlaying(false); own.current = null }
  /** 播报故障回退。无参数、返回值和异常。 */
  function fail() { setNote('本机中文朗读不可用。'); end() }
  /** 切换朗读和停止。无参数、返回值，异常由界面展示。 */
  function read() {
    if (playing) { stop(); end(); return }
    try {
      const voice = window.speechSynthesis?.getVoices().find(local)
      if (!voice) { fail(); return }
      setNote('')
      const utterance = new SpeechSynthesisUtterance(answer)
      utterance.voice = voice; utterance.lang = voice.lang; utterance.onend = end; utterance.onerror = fail
      own.current = utterance
      window.speechSynthesis.speak(utterance); setPlaying(true)
    } catch { fail() }
  }
  return <span><button className="small ghost" onClick={read}><Volume2/>{playing ? '停止' : '本机朗读'}</button>{note && <small role="status">{note}</small>}</span>
}
