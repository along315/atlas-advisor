import { useEffect, useRef, useState, type ChangeEvent, type FormEvent, type KeyboardEvent } from 'react'
import { ArrowUpRight, BookOpen, Check, CircleStop, Compass, CornerDownLeft, Headset, History, ImagePlay, MessageSquare, MessagesSquare, Package, Plus, RefreshCw, Send, Ticket, Trash2, X } from 'lucide-react'
import { api, ApiError } from './api'
import { answerMode, date, money, Modal, post, productName, Reading, requestId, useAction, useResource, type Goods, type List, type Media, type Session, type Quote, type Turn, type Citation } from './AdvisorKit'
import { Checkout, MediaCard, Reference, TurnActions } from './Evidence'
import { LabVoice, type Capabilities } from './LabVoice'
import { AnswerAudio, type Playback } from './AnswerAudio'
import { Dictation, Speak } from './Voice'

type Props = {
  items: Goods[]; sku: string; session: string; userId: string
  setSession: (id: string) => void; setSku: (id: string) => void; ticket: (id: string) => void; orders: () => void
}
// 演示问法仅能填入输入框，不参与选品、检索、回答或报价。
const sample = { icon: BookOpen, title: '了解服务内容', text: '里面有几份指南？能看看图和讲解视频吗？今天多少钱？' }
const examples = [
  { icon: BookOpen, title: '了解商品详情', text: '这款商品有哪些特点，如何使用？' },
  { icon: ImagePlay, title: '看看图和讲解', text: '我想看看介绍图和讲解视频。' },
  { icon: Ticket, title: '查询今日报价', text: '这款商品现在多少钱？' },
]

/** 根据请求标识恢复已提交结果，仅接收服务端标为完成的整轮。参数为请求编号字符串，返回答复 Promise，未完成或解析异常向上传递。 */
async function recover(id: string) {
  const body = await api<string>('/api/chat/' + encodeURIComponent(id) + '/events')
  for (const block of body.split(/\r?\n\r?\n/)) {
    if (/^event: cancelled$/m.test(block)) throw new Error('这次咨询已取消，请重新提问。')
    if (!/^event: done$/m.test(block)) continue
    const json = /^data: (.+)$/m.exec(block)?.[1]
    if (json) {
      const result: Turn = JSON.parse(json)
      if (result.request_id === id) return result
    }
  }
  throw new Error('答复尚未生成，请稍后恢复或用原问题重试。')
}

/** 咨询入口的旅行路线插画。无参数，返回纯装饰矢量元素，无异常。 */
function Journey() {
  return <svg className="journey" viewBox="0 0 240 130" fill="none" aria-hidden="true">
    <circle cx="168" cy="54" r="36" fill="#f6cc8a"/>
    <path d="M4 101 59 45l28 23 29-33 75 66" fill="#b4ddd4"/>
    <path d="M87 68l29-33 18 22-19-6-8 12-9-2Z" fill="#f6fbfa"/>
    <path d="M14 102c59-19 86-4 119-24s66-9 93 18l-34 15H36Z" fill="#68b1a8"/>
    <path d="M40 106c50-45 95-25 138-3l32 10H66Z" fill="#287d78"/>
    <path d="M22 79C2 40 91-4 156 21s-7 63 41 68" stroke="#286e6e" strokeWidth="1.7" strokeLinecap="round" strokeDasharray="3 5"/>
    <path d="m148 23 36 2-22 13-3-10Z" fill="#124d55"/><path d="m159 28 25-3-20 6Z" fill="#d1eeee"/>
    <path d="M193 61c0-16 24-16 24 0 0 8-12 20-12 20s-12-12-12-20Z" fill="#ee9959"/><circle cx="205" cy="60" r="4" fill="white"/>
  </svg>
}

/** 展示会话中的独立一轮，旧商品的报价保持只读。参数为问答、商品、引用与导航动作，返回消息双行，无异常。 */
function Exchange({ turn, name, active, checkout, ask, ticket, refresh, tts, automatic, playing, locked }: {
  locked: boolean;
  tts: boolean; automatic?: Playback; playing: (request: string) => void
  turn: Turn; name: string; active: boolean; checkout: (quote: Quote) => void; ask: (media: Media) => void
  ticket: (id: string) => void; refresh: () => void
}) {
  const card = turn.quote
  // 历史来源已撤回时禁止重播旧语音，即使浏览器内仍保留此前收到的 RTC 音频。
  const withdrawn = turn.answer_mode === 'handoff' && !turn.ticket_id
  /** 打开对应报价确认页。无参数、返回值和异常。 */
  function start() { if (card) checkout(card) }
  /** 查看人工处理进度。无参数、返回值和异常。 */
  function open() { if (turn.ticket_id) ticket(turn.ticket_id) }
  /** 渲染媒体缩略图。参数为媒体对象，返回媒体控件，无异常。 */
  function media(item: Media) { return <MediaCard key={item.id} item={item} ask={active && !locked ? ask : undefined}/> }
  /** 渲染版本引用。参数为来源和序号，返回可展开元素，无异常。 */
  function source(item: Citation, index: number) { return <Reference item={item} key={item.id + index}/> }
  return <>
    <article className="message user"><small>{name} · {date(turn.created_at)}{turn.channel === 'voice' && ' · 语音'}</small><p>{turn.message}</p></article>
    <article className="message assistant">
      <div className="between"><strong><Compass size={17}/> 商品顾问</strong>{active && !withdrawn && (tts ? <AnswerAudio key={turn.id + ':' + turn.answer} turn={turn} automatic={automatic} playing={playing}/> : <Speak answer={turn.answer}/>)}</div><p>{turn.answer}</p>
      {turn.answer_mode && <small className="answer-origin">{withdrawn ? '原来源已失效' : answerMode(turn.answer_mode)}</small>}
      {!!turn.sources.length && <div className="sources">{turn.sources.map(source)}</div>}
      {!!turn.media.length && <div className="media-grid">{turn.media.map(media)}</div>}
      {card && <section className="quote"><div className="between"><strong>{name}</strong><small>报价 v{card.version}</small></div>
        <div className="between"><span className="price">{money(card.price_cents,card.currency)}</span>
          {active ? <button className="primary" disabled={locked} onClick={start}>确认意向<ArrowUpRight/></button> : <span className="badge neutral">历史快照</span>}</div>
        <small>有效至 {date(card.expires_at)} · 提交时重新核价</small></section>}
      {turn.ticket_id && <button className="link" onClick={open}><Headset/>查看人工工单</button>}
      <TurnActions turn={turn} refresh={refresh}/>
    </article>
  </>
}

/** 多轮咨询工作区。参数为当前会话、商品列表、用户标识及页面回调，返回对话与商品侧栏，异常转为可恢复提示。 */
export function Consultation({ items, sku: chosen, session, setSession, setSku, userId, ticket, orders }: Props) {
  const sessions = useResource<List<Session>>('/api/sessions')
  const history = useResource<List<Turn>>(session ? '/api/sessions/' + encodeURIComponent(session) + '/messages' : '')
  const [text, setText] = useState('')
  const config = useResource<Capabilities>('/api/voice/capabilities')
  const [automatic,play] = useState<Playback>()
  const [voiceNote, note] = useState('')
  const [attachment, attach] = useState<Media>()
  const [quote, checkout] = useState<Quote>()
  const [remove, setRemove] = useState<Session>()
  const [instant, setInstant] = useState<Turn>()
  const [pending, setPending] = useState('')
  const [recoverable, setRecoverable] = useState('')
  const [feedback, setFeedback] = useState('')
  const [readied, setReadied] = useState(false)
  const [expanded, setExpanded] = useState(false)
  const request = useRef({ fingerprint: '', id: '' })
  const input = useRef<HTMLTextAreaElement>(null)
  const messages = useRef<HTMLDivElement>(null)
  const action = useAction()
  const cancel = useAction()
  const deletion = useAction()
  const storageKey = 'advisor.pending.' + userId
  const list = history.data?.items ?? []
  const recent = sessions.data?.items ?? []
  const last = list.at(-1)
  /** 恢复会话只选服务端仍然可见的商品。参数为会话对象，返回是否当前会话，无异常。 */
  function current(item: Session) { return item.id === session }
  const preferred = chosen || (session ? recent.find(current)?.product_id ?? last?.product_id : items[0].id)
  /** 拒绝沿用不在当前商品目录里的旧标识。参数为商品对象，返回匹配布尔值，无异常。 */
  function visible(item: Goods) { return item.id === preferred }
  const sku = items.find(visible)?.id ?? ''
  const title = productName(items, sku)
  /** 初始选择一旦确定就固定商品，避免上新后目录排序改变而误发。无参数、返回值和异常。 */
  function pin() { if (sku && !chosen) setSku(sku) }
  useEffect(pin,[chosen,sku,setSku])
  /** 避免并发写入后将已回读过的首包追加到新一轮后面。参数为答复，返回匹配布尔值，无异常。 */
  function same(item: Turn) { return item.id === instant?.id }
  const found = !!instant && list.some(same)
  const turns = instant && instant.session_id === session && !found && !history.error ? [...list,instant] : list
  const lastId = turns.at(-1)?.id
  const [voiceBusy,lockVoice] = useState(false)
  const busy = action.busy || cancel.busy || voiceBusy || deletion.busy
  const writable = !!sku && (!session || (!history.error && !!history.data && !history.loading))
  const mounted = useRef(true)
  /** 退出当前页面后旧请求只能由恢复入口认领，不能劫持新会话。无参数，返回卸载函数，无异常。 */
  function lifetime() {
    mounted.current = true
    /** 标记旧页面已失效。无参数、返回值和异常。 */
    return function leave() { mounted.current = false }
  }
  useEffect(lifetime,[])
  const timing = useRef<{ request: string; started: number; id?: string; text?: number; audio?: number; uploaded?: Promise<void> } | undefined>(undefined)
  /** 新请求建立独立单调时钟，避免把历史恢复算入性能。参数为请求号，无返回值和异常。 */
  function started(id: string) {
    play(undefined)
    // 同一请求重试可能直接命中服务端已有答复，不能把重放耗时冒充首次推理时延。
    timing.current = id === recoverable ? undefined : { request:id, started:performance.now() }
  }
  /** 上报实测时间，不重放已提交的业务咨询。无参数，返回 Promise<void>，上报失败仅提示状态。 */
  async function report() {
    const sample = timing.current
    if (!sample?.id || !sample.text || sample.text > 300000) return
    try {
      // 服务端拒绝覆盖历史值。音频迟到时串行追加，保留相同的文字观测。
      await sample.uploaded
      sample.uploaded = post('/api/messages/' + encodeURIComponent(sample.id) + '/timing', {
        first_text_ms:sample.text, complete_ms:sample.text, first_audio_ms:sample.audio,
      })
      await sample.uploaded
    } catch { setFeedback('答复已收到，客户端计时未能保存。') }
  }
  /** 仅记录语音通道实际首次播放。参数为请求号，无返回值和异常。 */
  function playing(id: string) {
    const sample = timing.current
    if (sample?.request === id && !sample.audio) {
      const elapsed = performance.now() - sample.started
      if (elapsed <= 300000) { sample.audio = elapsed; void report() }
    }
  }
  /** 使用两帧间隔确认完整文字已经绘制，不将加载提示或后台恢复计为首字。无参数，返回可选回收函数，无异常。 */
  function measure() {
    const sample = timing.current
    const result = turns.at(-1)
    if (!sample || !result?.answer || result.request_id !== sample.request || sample.text || document.hidden) return
    let frame = 0
    /** 在文字真正进入当前视口后收集样本。无参数、返回值和异常。 */
    function painted() {
      const blocks = messages.current?.querySelectorAll<HTMLElement>('.message.assistant > p')
      const rect = blocks?.[blocks.length-1]?.getBoundingClientRect()
      if (!rect || rect.bottom <= 0 || rect.top >= innerHeight || document.hidden || sample !== timing.current || !sample || !result) return
      // 当前接口整轮返回，第一段正文和完整答复在一次渲染里出现，不能人为拆出流式首字。
      sample.id = result.id; sample.text = performance.now() - sample.started
      void report()
    }
    /** 排到下一帧绘制后。无参数、返回值和异常。 */
    function next() { frame = requestAnimationFrame(painted) }
    frame = requestAnimationFrame(next)
    /** 切换会话后不再上报旧样本。无参数、返回值和异常。 */
    return function cancelFrame() { cancelAnimationFrame(frame) }
  }
  useEffect(measure,[lastId])
  /** 在页面恢复时仅查找当前用户的待确认请求号，不存储问题或报价。无参数、返回值，存储禁用时静默回退。 */
  function restoreKey() {
    try { setRecoverable(sessionStorage.getItem(storageKey) ?? '') } catch { /* 浏览器隐私模式仍可用内存重试。 */ }
    setReadied(true)
  }
  useEffect(restoreKey, [storageKey])
  /** 保存或清除待恢复编号。参数为标识字符串，无返回值，浏览器存储错误使用当前页面状态。 */
  function remember(id: string) {
    setRecoverable(id)
    try {
      if (id) sessionStorage.setItem(storageKey,id)
      else sessionStorage.removeItem(storageKey)
    } catch { /* 不为恢复功能阻断正常咨询。 */ }
  }
  /** 新消息到达后将本轮顶部放入视区。无参数、返回值和异常。 */
  function scroll() {
    const pane = messages.current
    if (!pane || !lastId) return
    const question = pane.querySelectorAll<HTMLElement>('.message.assistant')
    const latest = question[question.length-1]
    if (latest) {
      const top = latest.getBoundingClientRect().top - pane.getBoundingClientRect().top
      const height = latest.getBoundingClientRect().height
      pane.scrollTop += top - Math.max(10, Math.min(112,pane.clientHeight - height - 12))
    }
  }
  useEffect(scroll, [lastId, session])
  /** 回读到当前轮后释放首次响应，避免后续发布与撤回仍显示旧资料。无参数、返回值和异常。 */
  function synced() { if (found || history.error) setInstant(undefined) }
  useEffect(synced,[found,history.error])
  /** 移除媒体引用。无参数、返回值和异常。 */
  function clearMedia() { attach(undefined) }
  /** 清空当前的输入与提醒。无参数、返回值和异常。 */
  function reset() { setText(''); play(undefined); note(''); clearMedia(); action.clear(); cancel.clear(); setFeedback('') }
  /** 新建空白会话，首次发送后才持久化。无参数、返回值和异常。 */
  function fresh() { reset(); setSession(''); if (!sku) setSku(items[0].id); setInstant(undefined); input.current?.focus() }
  /** 同步成功写入后的会话和历史。参数为持久化答复对象，无返回值和异常。 */
  function accept(result: Turn) {
    if (!mounted.current) return
    reset(); setInstant(result); setSession(result.session_id); setSku(result.product_id)
    remember(''); request.current = { fingerprint:'', id:'' }
    sessions.refresh(); history.refresh()
  }
  /** 以相同请求标识拉取已经完成的事件。无参数，返回 Promise<void>，未完成时抛出可见提示。 */
  async function replay() { timing.current = undefined; accept(await recover(recoverable)) }
  /** 恢复答复入口。无参数、返回值和异常。 */
  function resume() { void action.run(replay) }
  /** 用户确认放弃单次恢复标识。无参数、返回值和异常。 */
  function dismiss() { remember(''); request.current = { fingerprint:'', id:'' }; action.clear() }
  // 设备听写的用户校对稿与键入内容一样走文字请求，不生成服务端识别的虚假计时样本。
  const payload = { message:text.trim(), product_id:sku, session_id:session || undefined, channel:'text', media_id:attachment?.id }
  const fingerprint = JSON.stringify(payload)
  const mayRetry = !recoverable || (request.current.id === recoverable && request.current.fingerprint === fingerprint)
  /** 发送仅含业务引用的咨询，网络失败按原始负载重放。无参数，返回 Promise<void>，接口异常保留输入。 */
  async function send() {
    if (request.current.fingerprint !== fingerprint) request.current = { fingerprint, id: requestId() }
    const id = request.current.id
    started(id); setPending(id); remember(id); cancel.clear(); setFeedback('')
    try {
      const result = await post<Turn>('/api/chat', { ...payload, request_id: id })
      if (result.request_id !== id || result.product_id !== sku || (session && result.session_id !== session)) throw new Error('答复与当前咨询不匹配，请重新读取。')
      if (request.current.id === id) accept(result)
    } catch (reason) {
      if (request.current.id === id && mounted.current) {
        if (reason instanceof ApiError && [400,403,404,422].includes(reason.status)) dismiss()
        throw reason
      }
    } finally { setPending('') }
  }
  /** 校验后启动一次提交。参数为表单事件，无返回值，异步异常转为可见操作状态。 */
  function submit(event: FormEvent) { event.preventDefault(); if (text.trim() && writable && !busy && readied && mayRetry) void action.run(send) }
  /** 兼容中文输入法和组合换行快捷键。参数为文本域键盘事件，无返回值和异常。 */
  function keyboard(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && event.keyCode !== 229) {
      event.preventDefault(); event.currentTarget.form?.requestSubmit()
    }
  }
  /** 取消当前服务端轮次。无参数，返回 Promise<void>，任务已结束时抛出接口提示。 */
  async function interrupt() {
    await post('/api/chat/' + encodeURIComponent(pending) + '/cancel')
    dismiss(); setFeedback('咨询已取消，原问题已保留。'); sessions.refresh()
  }
  /** 发起中断。无参数、返回值和异常。 */
  function stop() { void cancel.run(interrupt) }
  /** 切换输入。参数为文本域事件，无返回值和异常。 */
  function edit(event: ChangeEvent<HTMLTextAreaElement>) { setText(event.target.value) }
  /** 使用听写结果，保留发送前校对。参数为文字字符串，无返回值和异常。 */
  function dictate(value: string) { setText(value.slice(0,1000)); note('已转为文字，请核对后发送。'); input.current?.focus() }
  /** 引用服务端可见媒体。参数为媒体对象，无返回值和异常。 */
  function ask(item: Media) { attach(item); input.current?.focus() }
  /** 填写转人工问题，保留编辑机会。无参数、返回值和异常。 */
  function handoff() { note(''); setText('请转人工客服。' + text.slice(0,980)); input.current?.focus() }
  /** 渲染欢迎问题。参数为示例对象，返回可点击建议，无异常。 */
  function example(item: typeof examples[number]) {
    /** 仅填入输入框，等待用户确认。无参数、返回值和异常。 */
    function use() { note(''); setText(item.text); input.current?.focus() }
    return <button key={item.title} type="button" onClick={use}><item.icon/>{item.title}<ArrowUpRight/></button>
  }
  /** 选择商品。参数为商品编号字符串，无返回值和异常。 */
  function choose(id: string) { setSku(id); clearMedia(); play(undefined); note(''); action.clear() }
  /** 从小屏选择器切换商品。参数为下拉事件，无返回值和异常。 */
  function change(event: ChangeEvent<HTMLSelectElement>) { choose(event.target.value) }
  /** 展示商品。参数为商品对象，返回选择按钮，无异常。 */
  function product(item: Goods) {
    /** 切换至该商品。无参数、返回值和异常。 */
    function pick() { choose(item.id) }
    return <button className="list-item row" key={item.id} aria-pressed={item.id === sku} disabled={busy} onClick={pick}>
      <span className="sku-icon"><Package/></span><span><strong>{item.name}</strong><small className="mono">{item.id}</small></span>{item.id === sku && <Check/>}</button>
  }
  /** 显示移动端商品选项。参数为商品对象，返回选项，无异常。 */
  function option(item: Goods) { return <option key={item.id} value={item.id}>{item.name} · {item.id}</option> }
  /** 切换历史长度。无参数、返回值和异常。 */
  function toggle() { setExpanded(!expanded) }
  /** 读取会话列表和当前轮次。无参数、返回值和异常。 */
  function reload() { sessions.refresh(); history.refresh() }
  /** 打开历史记录或删除确认。参数为会话对象，返回操作行，无异常。 */
  function recentItem(item: Session) {
    /** 定位历史商品及会话。无参数、返回值和异常。 */
    function read() { reset(); setInstant(undefined); setSession(item.id); setSku(item.product_id); history.refresh() }
    /** 进入删除确认。无参数、返回值和异常。 */
    function erase() { deletion.clear(); setRemove(item) }
    return <div className="session-line" key={item.id}><button className="ghost" aria-current={session === item.id} disabled={busy} onClick={read}><MessageSquare/>
      <span>{productName(items,item.product_id)}<small>{date(item.updated_at)} · {item.id.slice(0,6)}</small></span></button>
      <button className="icon-btn" aria-label={'删除会话 ' + item.id.slice(0,6)} onClick={erase} disabled={busy}><Trash2/></button></div>
  }
  /** 关闭删除确认。无参数、返回值和异常。 */
  function keep() { setRemove(undefined) }
  /** 删除已选择的会话。无参数，返回 Promise<void>，失败保留目标并显示接口异常。 */
  async function forget() {
    if (!remove) return
    await api('/api/sessions/' + encodeURIComponent(remove.id), { method:'DELETE' })
    if (remove.id === session) fresh()
    keep(); sessions.refresh()
  }
  /** 执行删除。无参数、返回值和异常。 */
  function erase() { void deletion.run(forget) }
  /** 关闭意向确认。无参数、返回值和异常。 */
  function close() { checkout(undefined) }
  // 同会话切换商品后再切回时，之前的报价仍是历史快照，不能重新激活。
  let boundary = turns.length
  while (boundary > 0 && turns[boundary-1].product_id === sku) boundary--
  /** 将每一轮绑定到发起时的商品。参数为答复及序号，返回交流元素，无异常。 */
  function exchange(turn: Turn, index: number) {
    return <Exchange key={turn.id} turn={turn} name={productName(items,turn.product_id)} active={index >= boundary && !history.error} tts={!!config.data?.tts && !config.error}
      automatic={automatic?.id === turn.id ? automatic : undefined} playing={playing} locked={busy || !writable}
      checkout={checkout} ask={ask} ticket={ticket} refresh={history.refresh}/>
  }
  return <div className="advisor-layout">
    <section className="chat">
      <div className="panel-head"><h1><MessagesSquare/> 商品咨询</h1>
        <select className="mobile-sku" aria-label="当前商品" value={sku} onChange={change} disabled={busy}>{!sku && <option value="" disabled>选择商品</option>}{items.map(option)}</select>
        <button className="small" disabled={busy} onClick={fresh}><Plus/>新会话</button></div>
      <div className="messages" ref={messages} role="log" aria-label="咨询记录">
        {!sku && !history.loading && !sessions.loading && <div className="notice warning">请重新选择本店商品。</div>}
        {sku && !turns.length && !history.loading && !history.error && !pending && <div className="welcome">
          <Journey/><h2>想了解{title}的哪些细节？</h2><p>选择一个问题开始，也可以直接输入。</p>
          <div className="prompts">{examples.map(example)}</div>
          <div className="sample-prompt"><small>指南问法示例</small>{example(sample)}</div></div>}
        {(!instant || history.error) && <Reading state={history}/>}
        {turns.map(exchange)}
        {pending && <div role="status" className="notice info between">正在核对商品资料…<button className="small" disabled={cancel.busy} onClick={stop}><CircleStop/>取消咨询</button></div>}
      </div>
      <form className="composer" onSubmit={submit}>
        {feedback && <small role="status">{feedback}</small>}{action.notice}{cancel.notice}
        {recoverable && !busy && <div className="notice warning between"><span>上次请求尚未确认。</span><div className="actions"><button type="button" className="small" onClick={resume}>恢复答复</button>
          <button className="link" type="button" onClick={dismiss}>忽略</button></div></div>}
        {attachment && <div className="row"><span className="tag">引用 · {attachment.text}</span><button type="button" className="icon-btn" onClick={clearMedia} aria-label="移除引用"><X/></button></div>}
        <textarea ref={input} rows={2} maxLength={1000} aria-label="咨询内容" disabled={busy || !writable} placeholder={'询问' + title + '的内容、价格或使用方式…'}
          onKeyDown={keyboard} value={text} onChange={edit}/>
        {voiceNote && <small role="status">{voiceNote}</small>}
        <div className="between"><div className="actions">
          <Dictation key={session + sku} fill={dictate} disabled={busy || !writable} message={note}/>
          <button type="button" className="ghost" disabled={busy} onClick={handoff}><Headset/>转人工</button></div>
          <div className="actions"><small><CornerDownLeft size={13}/> 发送 · Shift + Enter 换行</small>
            <button className="primary" disabled={!readied || !writable || !mayRetry || !text.trim() || busy}><Send/>发送</button></div></div>
      </form>
    </section>
    <aside className="stack">
      <section className="panel stack sku-list"><div className="panel-head"><h2><Package/>咨询商品</h2></div><div className="list">{items.map(product)}</div></section>
      <section className="panel stack"><div className="panel-head"><h2><History/>最近会话</h2><button className="icon-btn" onClick={reload} aria-label="刷新会话" disabled={busy || history.loading}><RefreshCw/></button></div>
        <Reading state={sessions}/>{sessions.data && !recent.length && <p className="muted">发送第一条消息后，您可以在这里继续咨询。</p>}
        <div className="session-list">{recent.slice(0,expanded ? 100 : 5).map(recentItem)}</div>
        {recent.length > 5 && <button className="link" onClick={toggle}>{expanded ? '收起' : '全部会话 · ' + recent.length}</button>}
      </section>
      <LabVoice session={session} sku={sku} busy={busy || !writable || !readied} lock={lockVoice} receive={accept} remember={remember}
        started={started} play={play} config={config} pending={recoverable}/>
    </aside>
    {quote && <Checkout initial={quote} name={productName(items,quote.product_id)} close={close} orders={orders}/>}
    {remove && <Modal title="删除会话" close={keep} busy={deletion.busy}><p>确认删除 {date(remove.updated_at)} 的「{productName(items,remove.product_id)}」会话及消息？</p>
      {deletion.notice}<div className="form-actions"><button disabled={deletion.busy} onClick={keep}>保留</button><button className="primary danger" onClick={erase} disabled={deletion.busy}>确认删除</button></div></Modal>}
  </div>
}
