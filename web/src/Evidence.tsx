import { useRef, useState, type FormEvent, type SyntheticEvent } from 'react'
import { ArrowUpRight, CheckCircle2, FileText, MessageCirclePlus, Play, RefreshCw, ScanSearch, ThumbsDown, ThumbsUp, ZoomIn } from 'lucide-react'
import { answerMode, date, money, Modal, post, Reading, useAction, useResource, type Citation, type List, type Media, type Order, type Quote, type Turn } from './AdvisorKit'

/** 将媒体锚点转为分秒。参数为秒数，返回可读时间码，无异常。 */
function timecode(seconds: number) {
  return String(Math.floor(seconds / 60)).padStart(2,'0') + ':' + String(Math.floor(seconds % 60)).padStart(2,'0')
}

/** 渲染受权媒体、失败恢复和锚点操作。参数为媒体及可选追问函数，返回媒体元素，播放失败转为用户提示。 */
export function MediaCard({ item, ask }: { item: Media; ask?: (item: Media) => void }) {
  const [expanded, setExpanded] = useState(false)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const player = useRef<HTMLVideoElement>(null)
  // 仅允许同源媒体代理，避免图片或视频向第三方发送访问请求。
  const valid = /^\/api\/media\/(local|peer)\/[a-zA-Z0-9_.:-]+(?:#t=\d+(?:\.\d+)?)?$/.test(item.url)
  const anchor = item.start_seconds ?? 0
  /** 显示预览。无参数、返回值和异常。 */
  function expand() { setExpanded(true) }
  /** 退出预览。无参数、返回值和异常。 */
  function close() { setExpanded(false) }
  /** 标记媒体不可用。无参数、返回值和异常。 */
  function unavailable() { setFailed(true) }
  /** 重新挂载媒体节点以重新鉴权。无参数、返回值和异常。 */
  function retry() { setAttempt(attempt + 1); setFailed(false) }
  /** 按服务端给出的锚点定位，防止浏览器忽略媒体片段。参数为元数据事件，无返回值，定位错误显示重试。 */
  function position(event: SyntheticEvent<HTMLVideoElement>) {
    const video = event.currentTarget
    if (anchor >= video.duration) { unavailable(); return }
    try { video.currentTime = anchor } catch { unavailable() }
  }
  /** 从讲解起点播放。无参数，返回 Promise<void>，异常切换至可恢复状态。 */
  async function play() {
    try {
      if (player.current) { player.current.currentTime = anchor; await player.current.play() }
    } catch { unavailable() }
  }
  /** 将当前已审媒体加入下一轮咨询。无参数、返回值和异常。 */
  function reference() { ask?.(item) }
  return <figure className="evidence-media">
    {!valid || failed ? <div className="inset">媒体暂不可用。{valid && <button className="link" onClick={retry}><RefreshCw/>重试</button>}</div> :
      item.kind === 'image' ? <button className="image-link" key={attempt} aria-label="放大图片" onClick={expand}><img src={item.url} alt={item.text} onError={unavailable}/><ZoomIn/></button> :
      <video key={attempt} ref={player} controls playsInline preload="metadata" onLoadedMetadata={position} onError={unavailable} src={item.url} aria-label={item.text}/>}
    <figcaption><span>{item.text}</span>
      {valid && !failed && <div className="actions">{item.kind === 'video' && <button className="link" onClick={play}><Play/>从 {timecode(anchor)} 播放</button>}
        {ask && <button className="link" onClick={reference}><MessageCirclePlus/>引用追问</button>}</div>}</figcaption>
    {expanded && <Modal title="图片预览" close={close}><img src={item.url} alt={item.text}/><p>{item.text}</p><small>媒体编号 · {item.id}</small></Modal>}
  </figure>
}

type Confirmation = { status: 'reconfirm'; quote: Quote } | { status: 'confirmed'; order: Order }

/** 展示意向确认并严格区分价格变化和网络重试。参数为报价、名称和导航回调，返回确认窗口，业务异常显示在窗口内。 */
export function Checkout({ initial, name, close, orders }: { initial: Quote; name: string; close: () => void; orders: () => void }) {
  const [quote, setQuote] = useState(initial)
  const [order, setOrder] = useState<Order>()
  const action = useAction()
  const saved = useResource<List<Order>>(order ? '/api/orders' : '')
  /** 从订单列表复核落库结果。参数为意向单，返回布尔值，无异常。 */
  function same(item: Order) { return item.id === order?.id && item.quote_id === order.quote_id }
  const verified = saved.data?.items.find(same)
  /** 核价与提交共用同一权威接口。无参数，返回 Promise<void>，请求失败抛出接口异常并保留原去重键。 */
  async function purchase() {
    // 每个报价本身具有唯一标识。同一报价从不同标签页或刷新后确认仍用相同键，新报价必须由用户重新确认。
    const result = await post<Confirmation>('/api/orders/confirm', { quote_id: quote.id, request_id: 'intent.' + quote.id })
    // 只有用户决定接受替代报价时才会开始新请求，不能自动接受价格变化。
    if (result.status === 'reconfirm') { setQuote(result.quote) }
    else setOrder(result.order)
  }
  /** 发起一次核价。无参数、返回值和异常。 */
  function confirm() { void action.run(purchase) }
  return <Modal title={order ? '意向单已提交' : '确认意向单'} close={close} busy={action.busy}>
    {!order && quote.id !== initial.id && <div className="notice warning" role="alert">原报价 {money(initial.price_cents,initial.currency)} 已失效，请核对最新报价后重新确认。</div>}
    <div className="quote"><div className="between"><h3>{name}</h3><span className="badge info">模拟下单</span></div>
      <strong className="price">{money(quote.price_cents,quote.currency)}</strong><small>报价 v{quote.version} · 有效至 {date(quote.expires_at)}</small></div>
    <p className="muted">仅登记购买意向，不会扣款。</p>
    {order && <><Reading state={saved}/><p className="mono">意向单号 · {order.id}</p>
      {verified ? <div className="notice success"><CheckCircle2 size={16}/> 已核对意向单记录 · {date(verified.created_at)}</div> :
        saved.data && <button onClick={saved.refresh}>重新核对意向单</button>}</>}
    {action.notice}<div className="form-actions"><button onClick={close} disabled={action.busy}>返回咨询</button>
      {order ? <button className="primary" onClick={orders}>查看意向单</button> :
        <button className="primary" disabled={action.busy} onClick={confirm}>{action.busy ? '正在核价…' : quote.id !== initial.id ? '按新报价确认' : '确认提交'}</button>}</div>
  </Modal>
}

/** 呈现来源、工具执行与授权。参数为追踪编号和关闭方法，返回追踪窗口，读取失败支持重试。 */
export function Trace({ id, close }: { id: string; close: () => void }) {
  const trace = useResource<Turn>('/api/traces/' + encodeURIComponent(id))
  const data = trace.data
  const metrics = data?.metrics
  const sources: Record<string,string> = { offline:'离线适配器', cli:'本机模型', appkey:'外部模型', gateway:'模型网关', p11:'精调模型' }
  const status: Record<string,string> = { ok:'成功', unavailable:'不可用', empty:'无匹配', denied:'已拒绝', extractive:'引用原文', skipped:'已跳过' }
  /** 展示一个工具步骤。参数为步骤对象与下标，返回列表项，无异常。 */
  function step(item: Turn['steps'][number], index: number) {
    return <li key={index} className={item.status === 'ok' ? 'success' : 'warning'}><div className="between"><strong>{item.name}</strong>
      <small>{status[item.status] ?? item.status} · {item.ms} ms</small></div>
      {item.request_id && <small>{item.name === '独立核价' ? '核价请求' : '授权请求'} · {item.request_id}</small>}{item.run_id && <small>运行 · {item.run_id}</small>}</li>
  }
  /** 展示检索依据。参数为引用记录和序号，返回说明块，无异常。 */
  function cite(item: Citation, index: number) {
    return <div key={index} className="inset"><strong>{item.source} · v{item.version}</strong><p>{item.text}</p>
      <small>{item.id}{item.updated_at && ' · ' + date(item.updated_at)}{item.score != null && ' · 相关度 ' + item.score.toFixed(3)}</small></div>
  }
  /** 提供媒体标识供核查。参数为媒体对象，返回说明元素，无异常。 */
  function media(item: Media) { return <p className="mono" key={item.id}>{item.kind === 'image' ? '图片' : '视频'} · {item.id}</p> }
  return <Modal title="咨询追踪" close={close}><Reading state={trace}/>{data && <>
    <dl className="kv"><dt>追踪编号</dt><dd className="mono">{id}</dd><dt>商品</dt><dd>{data.product_id}</dd>
      <dt>模型 / 提示</dt><dd>{data.model === 'none' ? '未调用' : data.model === 'unavailable' ? '不可用' : data.model} · v{data.prompt_version}</dd>
      {data.answer_mode && <><dt>答复方式</dt><dd>{answerMode(data.answer_mode)}</dd></>}
      {typeof metrics?.model_source === 'string' && <><dt>模型来源</dt><dd>{sources[metrics.model_source] ?? metrics.model_source}</dd></>}
      {typeof metrics?.server_ms === 'number' && <><dt>服务耗时</dt><dd>{metrics.server_ms} ms</dd></>}
      {typeof metrics?.fallback === 'string' && <><dt>转交原因</dt><dd>{metrics.fallback}</dd></>}
      {typeof metrics?.model_error === 'string' && <><dt>异常</dt><dd>{metrics.model_error}</dd></>}
      {data.quote && <><dt>报价快照</dt><dd>{data.quote.id} · v{data.quote.version}</dd></>}</dl>
    <ol className="timeline">{data.steps.map(step)}</ol>
    {data.sources.map(cite)}{data.media.map(media)}
    {!!data.citations?.length && <details><summary>逐段引用信息</summary><pre>{JSON.stringify(data.citations,null,2)}</pre></details>}
    {data.metrics && <details><summary>请求指标</summary><pre>{JSON.stringify(data.metrics,null,2)}</pre></details>}
  </>}</Modal>
}

/** 提交满意度或纠错说明。参数为咨询记录和历史刷新方法，返回反馈与追踪入口，失败保留输入。 */
export function TurnActions({ turn, refresh }: { turn: Turn; refresh: () => void }) {
  const [trace, setTrace] = useState(false)
  const [rating, setRating] = useState<'good' | 'bad'>()
  const [submitted, setSubmitted] = useState('')
  const action = useAction()
  /** 查看追踪。无参数、返回值和异常。 */
  function inspect() { setTrace(true) }
  /** 关闭追踪。无参数、返回值和异常。 */
  function close() { setTrace(false) }
  /** 标记有帮助。无参数、返回值和异常。 */
  function good() { setRating('good'); action.clear() }
  /** 标记需改进。无参数、返回值和异常。 */
  function bad() { setRating('bad'); action.clear() }
  /** 放弃未发送的反馈。无参数、返回值和异常。 */
  function cancel() { setRating(undefined); action.clear() }
  /** 收集反馈文字。参数为表单事件，无返回值，接口错误由操作栏捕获。 */
  function feedback(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const comment = String(new FormData(event.currentTarget).get('comment') ?? '').trim()
    /** 按回复标识反馈并重读消息。无参数，返回 Promise<void>，失败抛出接口异常。 */
    async function send() {
      const result = await post<{rating:string}>('/api/messages/' + encodeURIComponent(turn.id) + '/feedback', { rating, comment })
      setSubmitted(result.rating); setRating(undefined); refresh()
    }
    void action.run(send)
  }
  return <div className="turn-actions">
    <div className="between"><button className="link" onClick={inspect}><ScanSearch/>咨询追踪<ArrowUpRight/></button>
      {submitted ? <small role="status">已反馈 · {submitted === 'good' ? '有帮助' : '需改进'}</small> :
        <div className="actions"><button className="ghost small" onClick={good} aria-pressed={rating === 'good'}><ThumbsUp/>有帮助</button>
          <button className="ghost small" onClick={bad} aria-pressed={rating === 'bad'}><ThumbsDown/>需改进</button></div>}</div>
    {rating && <form className="stack" onSubmit={feedback}><label>反馈说明{rating === 'bad' && '（请填写期望答复）'}<textarea name="comment" rows={2} maxLength={400} required={rating === 'bad'} placeholder="请描述具体原因，避免填写联系方式或金额"/></label>{action.notice}
      <div className="form-actions"><button type="button" onClick={cancel} disabled={action.busy}>取消</button><button className="primary" disabled={action.busy}>提交反馈</button></div></form>}
    {trace && <Trace id={turn.trace_id} close={close}/>}
  </div>
}

/** 展开核对每条依据。参数为知识引用对象，返回可折叠的出处元素，无异常。 */
export function Reference({ item }: { item: Citation }) {
  return <details><summary><FileText size={14}/> {item.source} · v{item.version}</summary><p>{item.text}</p><small className="mono">{item.id}</small></details>
}
