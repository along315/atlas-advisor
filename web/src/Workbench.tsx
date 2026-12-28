import { useState, type ChangeEvent, type FormEvent } from 'react'
import { BookOpen, Check, ClipboardCheck, FileCheck2, Images, Package, RefreshCw, Save, Search, ShoppingBag, UserCheck, X } from 'lucide-react'
import { date, money, post, productName, Reading, useAction, useResource, type Goods, type List, type Media, type Order, type Rights } from './AdvisorKit'
import { MediaCard } from './Evidence'

type Ticket = { id: string; question: string; answer: string; product_id: string; reason: string; status: string; version: number; claimed: boolean; trace_id: string; created_at: string }
type Article = { id: string; product_id: string; version: number; published: number; draft: string | null; text: string; question: string; source: string; updated_at: string }
const ticketStatus: Record<string, string> = { open: '待处理', pending: '待审核', approved: '已通过', rejected: '已退回' }

/** 展示可选商品范围。参数为商品、当前值和切换回调，返回选择器，无异常。 */
export function ProductFilter({ items, value, change, all = true }: { items: Goods[]; value: string; change: (value: string) => void; all?: boolean }) {
  /** 渲染商品。参数为商品对象，返回选项，无异常。 */
  function option(item: Goods) { return <option key={item.id} value={item.id}>{item.name} · {item.id}</option> }
  /** 分发商品选择。参数为选择器事件，无返回值和异常。 */
  function select(event: ChangeEvent<HTMLSelectElement>) { change(event.target.value) }
  return <select aria-label="筛选商品" value={value} onChange={select}>{all && <option value="">全部商品</option>}{items.map(option)}</select>
}

/** 回读用户自己的模拟意向。参数为商品列表和返回咨询函数，返回订单列表，读取异常支持重试。 */
export function Orders({ items, chat }: { items: Goods[]; chat: () => void }) {
  const list = useResource<List<Order>>('/api/orders')
  const [sku, setSku] = useState('')
  /** 过滤当前商品。参数为意向单，返回布尔值，无异常。 */
  function match(item: Order) { return !sku || sku === item.product_id }
  /** 显示确认快照。参数为意向单，返回卡片，无异常。 */
  function row(item: Order) {
    return <article key={item.id} className="panel stack"><div className="between"><h2>{productName(items,item.product_id)}</h2><span className="badge success"><Check/>已登记</span></div>
      <strong className="price">{money(item.price_cents,item.currency)}</strong><dl className="kv"><dt>确认时间</dt><dd>{date(item.created_at)}</dd>
        <dt>意向单号</dt><dd className="mono">{item.id}</dd><dt>原报价号</dt><dd className="mono">{item.quote_id}</dd></dl></article>
  }
  const results = list.data?.items.filter(match) ?? []
  return <><div className="page-head"><div><h1>意向单</h1><p>仅展示本人已确认的购买意向，金额以提交时的报价为准。</p></div>
    <div className="actions"><ProductFilter items={items} value={sku} change={setSku}/><button onClick={list.refresh}><RefreshCw/>刷新</button></div></div>
    <Reading state={list}/>{list.data && (results.length ? <div className="grid-2">{results.map(row)}</div> :
      <div className="empty panel"><ShoppingBag/>暂无符合条件的意向单。<button onClick={chat}>去咨询商品</button></div>)}</>
}

type ProductLinks = { consult: (id: string) => void; materials: (id: string) => void }

/** 在服务端当前版本上调价。参数为商品、编辑权限、刷新与加载状态，返回定价表单，异常保留原输入。 */
function PriceCard({ item, operate, reload, loading, consult, materials }: ProductLinks & { item: Goods; operate: boolean; reload: () => void; loading: boolean }) {
  const action = useAction()
  const [amount,setAmount] = useState(item.price_cents == null ? '' : (item.price_cents / 100).toFixed(2))
  const [available,setAvailable] = useState(!!item.available)
  /** 更新输入的十进制字符串。参数为输入事件，无返回值和异常。 */
  function edit(event: ChangeEvent<HTMLInputElement>) { setAmount(event.target.value) }
  /** 同步服务可用性。参数为勾选事件，无返回值和异常。 */
  function toggle(event: ChangeEvent<HTMLInputElement>) { setAvailable(event.target.checked) }
  const cents = parseAmount(amount)
  const valid = cents !== null
  const dirty = cents !== item.price_cents || available !== item.available
  /** 仅提交整数分和当前配置版本。无参数，返回 Promise<void>，冲突抛出接口错误。 */
  async function save() {
    await post('/api/products/' + encodeURIComponent(item.id) + '/price', { price_cents:cents, available, version:item.version })
    reload()
  }
  /** 校验价格并提交。参数为表单事件，无返回值，失败由操作栏提示。 */
  function submit(event: FormEvent) { event.preventDefault(); if (dirty && valid && operate) void action.run(save) }
  /** 携带本卡商品进入资料维护。无参数、返回值和异常。 */
  function library() { materials(item.id) }
  /** 新开本商品的咨询。无参数、返回值和异常。 */
  function tryChat() { consult(item.id) }
  return <form className="panel stack" onSubmit={submit}><div className="between"><h2><Package size={19}/> {item.name}</h2>
    <span className={'badge ' + (item.available ? 'success' : 'warning')}>{item.available ? '可报价' : '已暂停报价'}</span></div>
    <small className="mono">{item.id} · v{item.version}</small>
    {item.price_cents != null && item.currency && <strong className="price">{money(item.price_cents,item.currency)}</strong>}
    {operate && <><label>报价金额（{item.currency}）<input inputMode="decimal" aria-invalid={!valid} required value={amount} onChange={edit}/></label>
      {!valid && <p className="error">请输入 0.01 至 20,000,000 的金额，最多两位小数。</p>}
      <label className="check"><input type="checkbox" checked={available} onChange={toggle}/>启用定价服务</label>
      {action.notice}<button className="primary" disabled={action.busy || loading || !valid || !dirty}><Save/>保存定价</button></>}
    <div className="between"><button type="button" className="link" onClick={library}><BookOpen/>查看商品资料</button>
      <button type="button" className="small" onClick={tryChat}>试问此商品</button></div>
  </form>
}

/** 展示本店定价配置。参数为商品列表、运营权限、重读函数及加载状态，返回配置页，无异常。 */
export function Pricing({ items, operate, reload, loading, materials, consult }: ProductLinks & { items: Goods[]; operate: boolean; reload: () => void; loading: boolean }) {
  const [registered, setRegistered] = useState('')
  /** 按接口返回编码回读登记商品。参数为商品编码字符串，无返回值和异常。 */
  function created(id: string) { setRegistered(id); reload() }
  /** 优先展示刚刚登记的商品。参数为两个商品对象，返回排序比较值，无异常。 */
  function recent(a: Goods,b: Goods) { return Number(b.id === registered) - Number(a.id === registered) }
  /** 确认登记结果在当前目录可见。参数为商品对象，返回布尔值，无异常。 */
  function found(item: Goods) { return item.id === registered }
  /** 以版本作为编辑边界。参数为商品，返回定价卡片，无异常。 */
  function card(item: Goods) { return <PriceCard key={item.id + '-' + item.version} item={item} operate={operate} reload={reload} loading={loading} materials={materials} consult={consult}/> }
  return <><div className="page-head"><div><h1>商品与定价</h1><p>更改仅作用于本店。历史报价保留快照，提交意向时重新核价。</p></div>
    <button onClick={reload} disabled={loading}><RefreshCw/>重新读取</button></div>
    {operate && <Register reload={created}/>}
    {registered && !loading && <p className="notice" role="status">{items.some(found) ? '已从本店目录核对登记结果 · ' : '登记请求已完成，当前目录中未找到该商品 · '}{registered}</p>}
    <div className="grid-2">{[...items].sort(recent).map(card)}</div>{!items.length && !loading && <div className="empty">本店暂无商品。</div>}</>
}

/** 展示工单状态。参数为状态代码，返回标签，无异常。 */
function TicketBadge({ value }: { value: string }) {
  return <span className={'badge ' + (value === 'approved' ? 'success' : value === 'open' ? 'info' : 'warning')}>{ticketStatus[value] ?? value}</span>
}

/** 处理所选工单的领取、回复和审核。参数为工单、角色权限及重读方法，返回详情，异常保留原答复。 */
function Resolve({ item, rights, reload }: { item: Ticket; rights: Rights; reload: () => void }) {
  const action = useAction()
  const [answer,setAnswer] = useState(item.answer)
  const writable = ['open','rejected'].includes(item.status) && rights.reply
  /** 更新工单。参数为操作字符串与附加字段，无返回值，写入异常显示在详情内。 */
  function update(path: string, payload: object = {}) {
    /** 按工单版本防止并发覆盖。无参数，返回 Promise<void>，失败抛出接口异常。 */
    async function execute() {
      await post('/api/tickets/' + encodeURIComponent(item.id) + '/' + path, { ...payload, version:item.version })
      reload()
    }
    void action.run(execute)
  }
  /** 修改答复。参数为文本域事件，无返回值和异常。 */
  function edit(event: ChangeEvent<HTMLTextAreaElement>) { setAnswer(event.target.value) }
  /** 领取工单。无参数、返回值和异常。 */
  function claim() { update('claim') }
  /** 提交人工答复。无参数、返回值和异常。 */
  function reply() { update('reply', { answer:answer.trim() }) }
  /** 批准答复。无参数、返回值和异常。 */
  function approve() { update('review',{ approve:true }) }
  /** 退回答复。无参数、返回值和异常。 */
  function reject() { update('review',{ approve:false }) }
  return <section className="panel stack"><div className="between"><h2>{item.question}</h2><TicketBadge value={item.status}/></div>
    <dl className="kv"><dt>转交原因</dt><dd>{item.reason}</dd><dt>商品</dt><dd>{item.product_id}</dd><dt>创建时间</dt><dd>{date(item.created_at)}</dd>
      <dt>工单编号</dt><dd className="mono">{item.id}</dd><dt>追踪编号</dt><dd className="mono">{item.trace_id}</dd></dl>
    {writable ? <>
      <div className="between"><strong>专家答复</strong>{item.claimed ? <span className="badge info">已领取</span> :
        <button className="small" disabled={action.busy} onClick={claim}><UserCheck/>领取工单</button>}</div>
      <textarea rows={5} aria-label="专家答复" maxLength={1000} value={answer} onChange={edit} placeholder="填写可核实的说明，提交后等待审核"/>
      <div className="form-actions"><button className="primary" disabled={!answer.trim() || action.busy} onClick={reply}><ClipboardCheck/>提交审核</button></div>
    </> : item.answer ? <div className="inset"><strong>专家答复</strong><p className="prose">{item.answer}</p></div> :
      <p className="inset">工单正在处理，答复审核通过后会在这里显示。</p>}
    {rights.review && item.status === 'pending' && <div className="form-actions"><button className="danger" disabled={action.busy} onClick={reject}><X/>退回</button>
      <button className="primary" disabled={action.busy} onClick={approve}><Check/>审核通过</button></div>}
    {action.notice}</section>
}

/** 分角色筛选本人或本店工单。参数为商品列表、权限及可选定位编号，返回队列与详情，读取异常可重试。 */
export function Tickets({ items, rights, initial }: { items: Goods[]; rights: Rights; initial: string }) {
  const tickets = useResource<List<Ticket>>('/api/tickets')
  const [sku,setSku] = useState('')
  const [chosen,setChosen] = useState(initial)
  const [status,setStatus] = useState('')
  const [query,setQuery] = useState('')
  /** 匹配筛选条件。参数为工单对象，返回布尔值，无异常。 */
  function match(item: Ticket) {
    return (!sku || item.product_id === sku) && (!status || item.status === status) && [item.question,item.id,item.trace_id,item.reason].join(' ').includes(query.trim())
  }
  /** 定位所选工单。参数为工单，返回布尔值，无异常。 */
  function selected(item: Ticket) { return item.id === chosen }
  const rows = tickets.data?.items.filter(match) ?? []
  // 从历史消息定位时若工单滚出后端窗口，必须提示缺失，不能代选另一单。
  const missing = !!initial && initial === chosen && tickets.data && !tickets.data.items.some(selected)
  const current = missing ? undefined : rows.find(selected) ?? rows[0]
  /** 放弃定位，查看可见队列。无参数、返回值和异常。 */
  function viewAll() { setChosen('') }
  /** 选择状态。参数为下拉事件，无返回值和异常。 */
  function filter(event: ChangeEvent<HTMLSelectElement>) { setStatus(event.target.value) }
  /** 更新检索词。参数为输入事件，无返回值和异常。 */
  function search(event: ChangeEvent<HTMLInputElement>) { setQuery(event.target.value) }
  /** 展示状态。参数为状态映射元组，返回选项，无异常。 */
  function option([key,label]: [string,string]) { return <option key={key} value={key}>{label}</option> }
  /** 显示队列项目。参数为工单对象，返回按钮，无异常。 */
  function row(item: Ticket) {
    /** 选择工单。无参数、返回值和异常。 */
    function choose() { setChosen(item.id) }
    return <button key={item.id} className="list-item stack" aria-current={item === current} onClick={choose}>
      <span className="between"><TicketBadge value={item.status}/><small>{date(item.created_at)}</small></span><strong>{item.question}</strong><small>{item.reason} · {item.product_id}</small></button>
  }
  return <><div className="page-head"><div><h1>人工工单</h1><p>{rights.staff ? '查看本店转交原因、承办状态和专家答复。' : '查看您提交的咨询及已审核的人工回复。'}</p></div>
    <button onClick={tickets.refresh}><RefreshCw/>刷新工单</button></div>
    <div className="toolbar"><label className="search"><Search/><input aria-label="查找工单" value={query} onChange={search} placeholder="问题、原因、追踪编号"/></label>
      <ProductFilter items={items} value={sku} change={setSku}/><select aria-label="工单状态" value={status} onChange={filter}><option value="">全部状态</option>{Object.entries(ticketStatus).map(option)}</select></div>
    <Reading state={tickets}/>{missing ? <div className="notice warning between">目标工单不在最近返回的记录中。<button onClick={viewAll}>查看工单队列</button></div> : current ? <div className="split left-narrow"><div className="list work-list">{rows.map(row)}</div>
      <Resolve key={current.id + current.version} item={current} rights={rights} reload={tickets.refresh}/></div> : tickets.data && <div className="empty panel">暂无匹配的工单。</div>}</>
}

/** 将已发布的事实与编辑草稿分开展示。参数为知识、权限及重读方法，返回知识编辑卡，错误可恢复。 */
function ArticleCard({ item, rights, reload }: { item: Article; rights: Rights; reload: () => void }) {
  const [draft,setDraft] = useState(item.draft ?? item.text)
  const modified = draft.trim() !== (item.draft ?? item.text)
  const action = useAction()
  const path = '/api/knowledge/' + encodeURIComponent(item.id)
  /** 维护草稿内容。参数为文本域事件，无返回值和异常。 */
  function change(event: ChangeEvent<HTMLTextAreaElement>) { setDraft(event.target.value) }
  /** 独立提交草稿或发布已保存内容。参数为是否发布的布尔值，无返回值，异常由操作提示呈现。 */
  function update(publish: boolean) {
    /** 使用工作版本校验，发布时不发送未经保存的文本。无参数，返回 Promise<void>，错误向上抛出。 */
    async function save() { await post(path + (publish ? '/publish' : ''), { version:item.version, text:publish ? undefined : draft.trim() }); reload() }
    void action.run(save)
  }
  /** 保存草稿。无参数、返回值和异常。 */
  function save() { update(false) }
  /** 发布已保存的草稿。无参数、返回值和异常。 */
  function publish() { update(true) }
  return <article className="panel stack"><div className="between"><h2>{item.question}</h2>
    <span className={'badge ' + (item.draft ? 'warning' : 'success')}>{item.draft ? '有待发布草稿' : '已发布'}</span></div>
    <small>{item.product_id} · {item.source} · {date(item.updated_at)} · {item.id}</small>
    <div className="inset"><small>{item.published ? '线上 v' + item.published : '尚未发布'}</small><p>{item.text}</p></div>
    {rights.operate ? <label className="field">编辑草稿<textarea rows={3} maxLength={1000} value={draft} onChange={change}/></label> :
      item.draft && <div className="inset"><small>待发布草稿</small><p>{item.draft}</p></div>}
    {action.notice}<div className="form-actions">
      {rights.operate && <button onClick={save} disabled={!modified || !draft.trim() || action.busy}><Save/>保存草稿</button>}
      {rights.review && item.draft && <button className="primary" disabled={modified || action.busy} onClick={publish}><FileCheck2/>审核发布</button>}</div>
  </article>
}

/** 控制本地素材的可见性。参数为媒体、编辑权限和重读方法，返回媒体卡片，异常留在当前项目。 */
function Asset({ item, operate, reload }: { item: Media; operate: boolean; reload: () => void }) {
  const action = useAction()
  /** 按版本变更公开状态。无参数，返回 Promise<void>，接口异常向上传递。 */
  async function save() { await post('/api/media/' + encodeURIComponent(item.id), { active:!item.active, version:item.version }); reload() }
  /** 触发撤下或恢复。无参数、返回值和异常。 */
  function toggle() { void action.run(save) }
  return <article className="panel stack"><div className="between"><h2>{item.text}</h2><span className={'badge ' + (item.active ? 'success' : 'neutral')}>{item.active ? '使用中' : '已撤下'}</span></div>
    <small>{item.product_id} · v{item.version} · {item.id}</small>
    {item.active && <MediaCard item={item}/>}
    {action.notice}{operate && <button disabled={action.busy} onClick={toggle}>{item.active ? '撤下' : '恢复'}{item.kind === 'video' ? '视频' : '图片'}</button>}</article>
}

/** 管理本地知识和媒体，联动模式显示真实维护入口名称。参数为商品、角色与模式，返回资料页，无异常。 */
export function Library({ items, rights, local, initial, consult, openCatalog }: { items: Goods[]; rights: Rights; local: boolean; initial: string; consult: (id: string) => void; openCatalog: () => void }) {
  const [media,setMedia] = useState(false)
  const [sku,setSku] = useState(initial)
  /** 试问当前筛选商品。无参数、返回值和异常。 */
  function ask() { if (sku) consult(sku) }
  const [query,setQuery] = useState('')
  const list = useResource<List<Article | Media>>(local ? media ? '/api/media' : '/api/knowledge' : '')
  /** 转到媒体。无参数、返回值和异常。 */
  function assets() { setMedia(true); setQuery('') }
  /** 转到知识。无参数、返回值和异常。 */
  function knowledge() { setMedia(false); setQuery('') }
  /** 更新检索词。参数为输入事件，无返回值和异常。 */
  function search(event: ChangeEvent<HTMLInputElement>) { setQuery(event.target.value) }
  /** 匹配商品、文本和问题。参数为知识或媒体对象，返回布尔值，无异常。 */
  function match(item: Article | Media) { return (!sku || item.product_id === sku) && [item.id,item.text,'question' in item ? item.question : ''].join(' ').includes(query.trim()) }
  /** 创建独立版本卡片。参数为知识或媒体对象，返回元素，无异常。 */
  function card(item: Article | Media) {
    const key = item.id + item.version
    return 'kind' in item ? <Asset key={key} item={item} operate={rights.operate} reload={list.refresh}/> :
      <ArticleCard key={key} item={item} rights={rights} reload={list.refresh}/>
  }
  /** 创建后在该商品范围回读，避免旧搜索词隐藏新资料。参数为商品标识字符串，无返回值和异常。 */
  function created(id: string) { setSku(id); setQuery(''); list.refresh() }
  const results = list.data?.items.filter(match) ?? []
  return <><div className="page-head"><div><h1>知识与媒体</h1><p>咨询仅引用已发布说明和当前可用的媒体。</p></div>
    <div className="actions">{sku && <button className="primary" onClick={ask}>试问此商品</button>}
      {local && <button onClick={list.refresh}><RefreshCw/>重新读取</button>}</div></div>
    {!items.length && <div className="notice info between">本店还没有可关联商品。<button onClick={openCatalog}>查看商品与定价</button></div>}
    {!local ? <p className="notice info">联动模式已启用。请在对话数据工坊审核知识，在多模态素材库管理媒体。</p> : <>
      <div className="between"><div className="tabs"><button className={!media ? 'active' : ''} onClick={knowledge}><BookOpen/>商品知识</button>
        <button className={media ? 'active' : ''} onClick={assets}><Images/>商品媒体</button></div>
        <div className="toolbar"><label className="search"><Search/><input aria-label="搜索资料" value={query} onChange={search} placeholder="问题、内容或编号"/></label>
          <ProductFilter items={items} value={sku} change={setSku}/></div></div>
      {rights.operate && !media && !!items.length && <NewArticle items={items} sku={sku} created={created}/>}
      <Reading state={list}/>{list.data && (results.length ? <div className="grid-2 library">{results.map(card)}</div> : <div className="empty panel">未找到匹配资料。</div>)}</>}
  </>
}

/** 按十进制拆分为整数分，避免直接乘浮点数产生截断误差。参数为金额字符串，返回有效整数或空值，无异常。 */
function parseAmount(amount: string) {
  if (!/^\d{1,8}(?:\.\d{1,2})?$/.test(amount)) return null
  const [whole, fraction = ''] = amount.split('.')
  const cents = Number(whole) * 100 + Number(fraction.padEnd(2,'0'))
  return cents > 0 && cents <= 2_000_000_000 ? cents : null
}

/** 正式空店可由运营登记商品。参数为提交后回读函数，返回商品登记表单，接口失败时保留内容。 */
function Register({ reload }: { reload: (id: string) => void }) {
  const action = useAction()
  /** 收集商品信息。参数为表单事件，无返回值，输入与接口错误由操作栏显示。 */
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    /** 根据选择建立本店商品和基线提示。无参数，返回 Promise<void>，金额无效或接口失败抛出异常。 */
    async function register() {
      const cents = parseAmount(String(data.get('amount')).trim())
      if (!cents) throw new Error('请输入 0.01 至 20,000,000 的金额，最多两位小数。')
      const product = await post<Goods>('/api/products', { id:String(data.get('id')).trim(), name:String(data.get('name')).trim(), currency:data.get('currency'),
        price_cents:cents, available:data.has('available') })
      form.reset(); reload(product.id)
    }
    void action.run(register)
  }
  return <details className="panel"><summary>登记新商品</summary>
    <form className="form-grid" onSubmit={submit}><label>商品编码<input name="id" required maxLength={64} pattern="[A-Za-z0-9][A-Za-z0-9_\-]*"/></label>
      <label>展示名称<input name="name" maxLength={100} required/></label><label>初始金额<input name="amount" inputMode="decimal" required/></label>
      <label>币种<select name="currency"><option>USD</option><option>EUR</option><option>CNY</option></select></label>
      <label className="check"><input type="checkbox" name="available"/>允许报价</label>{action.notice}
      <div className="form-actions"><button disabled={action.busy} className="primary">登记商品</button></div>
    </form></details>
}

/** 新增本地待审知识。参数为商品、当前筛选和定位方法，返回草稿表单，请求异常由提示栏处理。 */
function NewArticle({ items, sku, created }: { items: Goods[]; sku: string; created: (id: string) => void }) {
  const action = useAction()
  /** 保存待审草稿。参数为表单事件，无返回值，错误进入可恢复状态。 */
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    /** 成功后重读当前商品知识。无参数，返回 Promise<void>，拒绝或写入失败抛出接口异常。 */
    async function save() {
      const product_id = String(data.get('product_id'))
      await post('/api/knowledge', { product_id, question:String(data.get('question')).trim(), text:String(data.get('text')).trim() })
      form.reset(); created(product_id)
    }
    void action.run(save,'已生成待审核的知识草稿。')
  }
  /** 渲染可维护商品。参数为商品对象，返回选项，无异常。 */
  function option(item: Goods) { return <option key={item.id} value={item.id}>{item.name} · {item.id}</option> }
  return <details className="panel"><summary>新增商品知识</summary>
    <form className="form-grid" onSubmit={submit}><label>关联商品<select name="product_id" key={sku} defaultValue={sku || items[0].id}>{items.map(option)}</select></label>
      <label>知识问题<input name="question" maxLength={300} required/></label><label className="full">待审说明<textarea rows={3} required maxLength={1000} name="text"/></label>
      {action.notice}<div className="form-actions"><button disabled={action.busy} className="primary">创建知识草稿</button></div>
    </form></details>
}
