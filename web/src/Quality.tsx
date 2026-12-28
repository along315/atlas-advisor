import { useState, type ChangeEvent, type FormEvent } from 'react'
import { CheckCircle2, ClipboardList, FlaskConical, GitBranch, MessageSquareText, Plus, RefreshCw, Send } from 'lucide-react'
import { date, post, Reading, useAction, useResource, type Goods, type List } from './AdvisorKit'
import { ProductFilter } from './Workbench'

type Feedback = { product_id?: string; id: string; message_id: string; rating: string; comment: string; status: string; external_id?: string; created_at: string }
type Evaluation = { id?: string; product_id?: string; score?: number; passed?: boolean; reason?: string; cases?: { passed: boolean; reason: string; channel?: string; product_id: string; model?: string; source_versions?: { id: string; version: number }[] }[]; tested_at?: string }
type Scope = { items: Goods[]; initial: string; openCatalog: () => void }
type Prompt = { id: string; instruction: string; model: string; status: string; version: number; feedback_id?: string; evaluation: Evaluation; created_at: string }
const states: Record<string,string> = { pending:'待送审', revision:'待修订', sending:'发送中', uncertain:'结果待核查', sent:'已送达', draft:'草稿', failed:'复测失败', tested:'复测通过', active:'使用中', retired:'历史版本' }

/** 管理反馈与版本发布，保留可复核的评测详情。参数为审核权限、本地模式、本店商品、初始编码和目录导航，返回质量工作台，错误提示支持重试。 */
export function Quality({ review, local, items, initial, openCatalog }: Scope & { review: boolean; local: boolean }) {
  const [sku,setSku] = useState(initial)
  const feedback = useResource<List<Feedback>>('/api/feedback')
  const prompts = useResource<List<Prompt>>('/api/prompts')
  const [filter,setFilter] = useState('')
  const [selected,select] = useState('')
  const [instruction,setInstruction] = useState('')
  const [routeOverride,setModel] = useState<string>()
  const [pilot,setPilot] = useState('')
  const [choice,setChoice] = useState('')
  const action = useAction()
  const notify = useAction()
  /** 过滤反馈类型。参数为反馈记录，返回布尔值，无异常。 */
  function match(item: Feedback) { return !filter || item.rating === filter }
  /** 查找待纠错反馈。参数为反馈对象，返回布尔值，无异常。 */
  function chosen(item: Feedback) { return item.id === selected }
  /** 查找所选提示版本。参数为版本，返回布尔值，无异常。 */
  function current(item: Prompt) { return item.id === choice }
  const rows = feedback.data?.items.filter(match) ?? []
  const linked = feedback.data?.items.find(chosen)
  const versions = prompts.data?.items ?? []
  /** 根据后端实际生效的版本选择路由。参数为提示版本，返回是否生效的布尔值，无异常。 */
  function live(item: Prompt) { return item.status === 'active' }
  const model = routeOverride ?? versions.find(live)?.model ?? ''
  const candidate = choice ? versions.find(current) : versions[0]
  const locked = action.busy || prompts.loading || !!prompts.error
  /** 关联反馈由服务端从原始消息确定商品，避免筛选项覆盖原证据。参数为反馈记录，返回是否属于当前候选，无异常。 */
  function associated(item: Feedback) { return candidate?.feedback_id === item.id }
  const original = feedback.data?.items.find(associated)?.product_id ?? candidate?.evaluation?.product_id
  /** 选择复测对象，清除前一商品的操作提示。参数为商品编码字符串，无返回值和异常。 */
  function target(id: string) { setSku(id); action.clear() }
  /** 重读两类记录。无参数、返回值和异常。 */
  function refresh() { feedback.refresh(); prompts.refresh() }
  /** 修改提示。参数为文本输入事件，无返回值和异常。 */
  function edit(event: ChangeEvent<HTMLTextAreaElement>) { setInstruction(event.target.value) }
  /** 修改模型路由。参数为文本输入事件，无返回值和异常。 */
  function route(event: ChangeEvent<HTMLInputElement>) { setModel(event.target.value) }
  /** 填写独立外部版本号。参数为输入事件，无返回值和异常。 */
  function editPilot(event: ChangeEvent<HTMLInputElement>) { setPilot(event.target.value) }
  /** 修改反馈范围。参数为下拉事件，无返回值和异常。 */
  function change(event: ChangeEvent<HTMLSelectElement>) { setFilter(event.target.value) }
  /** 解除候选的失败案例关联。无参数、返回值和异常。 */
  function unlink() { select('') }
  /** 新增候选。无参数，返回 Promise<void>，接口失败抛出异常并保留内容。 */
  async function create() {
    const result = await post<Prompt>('/api/prompts', { model:model.trim(), instruction:instruction.trim(), feedback_id:linked?.id })
    setChoice(result.id); setInstruction(''); unlink(); prompts.refresh()
  }
  /** 从本店已绑定的外部任务导入指定草稿。无参数，返回 Promise<void>，配置不全或接口失败时抛出异常。 */
  async function fetchDraft() {
    const result = await post<Prompt>('/api/prompts/import/pilot', { version:pilot.trim(), model:model.trim() })
    setPilot(''); setChoice(result.id); prompts.refresh()
  }
  /** 只有手动提交才会读取外部任务。参数为表单事件，无返回值，异常由操作提示处理。 */
  function importDraft(event: FormEvent) { event.preventDefault(); void action.run(fetchDraft,'已导入新草稿，尚未上线。') }
  /** 创建草稿。参数为表单事件，无返回值，异步异常由操作栏处理。 */
  function submit(event: FormEvent) { event.preventDefault(); void action.run(create,'已创建候选版本。') }
  /** 复测或切换指定版本。参数为动作字符串，无返回值，异常留在当前面板。 */
  function mutate(operation: 'test' | 'activate') {
    /** 提交服务端状态转换，复测失败仍需回读评测报告。无参数，返回 Promise<void>，错误向上传递。 */
    async function save() {
      if (!candidate || locked) return
      // 关联反馈的版本交由服务端锁定原咨询商品，避免把另一个商品的通过结果用于发布。
      const query = operation === 'test' && !candidate.feedback_id ? '?product_id=' + encodeURIComponent(sku) : ''
      try { await post('/api/prompts/' + encodeURIComponent(candidate.id) + '/' + operation + query, {}) }
      finally { prompts.refresh() }
    }
    void action.run(save)
  }
  /** 执行复测。无参数、返回值和异常。 */
  function test() { mutate('test') }
  /** 审核上线或回退。无参数、返回值和异常。 */
  function activate() { mutate('activate') }
  /** 从当前版本派生编辑内容。无参数、返回值和异常。 */
  function copy() { if (!candidate) return; setModel(candidate.model); setInstruction(candidate.instruction); select(candidate.feedback_id ?? ''); document.getElementById('instruction')?.focus() }
  /** 渲染一条可操作反馈。参数为反馈记录，返回反馈卡片，无异常。 */
  function row(item: Feedback) {
    const good = item.rating === 'good'
    /** 将纠错与新版本关联。无参数、返回值和异常。 */
    function link() { select(item.id); document.getElementById('instruction')?.focus() }
    /** 从失败样本生成受控草稿。无参数，返回 Promise<void>，失败抛出接口异常。 */
    async function derive() {
      const draft = await post<Prompt>('/api/feedback/' + encodeURIComponent(item.id) + '/candidate')
      setChoice(draft.id); prompts.refresh(); feedback.refresh()
    }
    /** 仅创建候选，发布仍需独立操作。无参数、返回值和异常。 */
    function suggest() { void action.run(derive, '已生成修订草稿，请核对指令和复测结果。') }
    /** 反馈送审，模糊回执时重新拉取状态以限制重放。无参数，返回 Promise<void>，接口异常向上传递。 */
    async function send() { try { await post('/api/feedback/' + encodeURIComponent(item.id) + '/send') } finally { feedback.refresh() } }
    /** 由审核员发起外部回流。无参数、返回值和异常。 */
    function exportItem() { void notify.run(send, '已收到外部回执。') }
    return <article className={'list-item stack' + (linked === item ? ' active' : '')} key={item.id}><div className="between">
      <span className={'badge ' + (good ? 'success' : 'warning')}>{good ? '有帮助' : '需改进'}</span><small>{date(item.created_at)}</small></div>
      <p>{item.comment || '未填写评语'}</p>{item.product_id && <small>商品 · {item.product_id}</small>}<small>消息 · {item.message_id}</small>
      <span>{states[item.status] ?? item.status}</span>{item.external_id && <small>回执 · {item.external_id}</small>}
      <div className="actions">{!good && <><button className="small" disabled={locked || feedback.loading} onClick={suggest}>生成修订草稿</button>
        <button className="small" disabled={locked} onClick={link}>关联修订</button></>}
        {review && ['pending','revision'].includes(item.status) && (good || !!item.comment) && <button className="small" onClick={exportItem} disabled={notify.busy || feedback.loading}><Send/>{good ? '送知识审核' : '送自动评测'}</button>}</div>
    </article>
  }
  /** 渲染可直接定位的版本。参数为版本对象，返回按钮，无异常。 */
  function version(item: Prompt) {
    /** 切到此版本。无参数、返回值和异常。 */
    function pick() {
      setChoice(item.id); action.clear()
      if (item.evaluation?.product_id) setSku(item.evaluation.product_id)
    }
    return <button className="small" key={item.id} aria-pressed={candidate === item} disabled={action.busy} onClick={pick}>v{item.version} · {states[item.status] ?? item.status}</button>
  }
  /** 展示复测单项。参数为用例及序号，返回结果行，无异常。 */
  function result(item: NonNullable<Evaluation['cases']>[number], index: number) {
    /** 显示本次引用的实际知识版本。参数为引用标识与版本对象，返回版本文本，无异常。 */
    function source(row: { id: string; version: number }) { return row.id + ' · v' + row.version }
    return <div className="inset" key={index}><div className="between"><span>{item.channel === 'voice' ? '语音 · ' : item.channel === 'text' ? '文字 · ' : ''}{item.reason}</span>
      <span className={'badge ' + (item.passed ? 'success' : 'danger')}>{item.passed ? '通过' : '失败'}</span></div>
      <small>{item.product_id}{item.model && ' · ' + item.model}</small>
      {!!item.source_versions?.length && <p className="mono">知识来源 · {item.source_versions.map(source).join('、')}</p>}</div>
  }
  return <><div className="page-head"><div><h1>反馈与版本</h1><p>将纠错关联到候选版本，复测后由审核人员决定是否上线。</p></div><button onClick={refresh}><RefreshCw/>刷新</button></div>
    {!items.length && <div className="notice info between">请先登记商品并准备本店知识。<button onClick={openCatalog}>查看商品与定价</button></div>}
    <div className="split left-narrow"><section className="panel stack"><div className="panel-head"><h2><MessageSquareText/>咨询反馈</h2>
      <select aria-label="反馈类型" value={filter} onChange={change}><option value="">全部</option><option value="good">有帮助</option><option value="bad">需改进</option></select></div>
      <Reading state={feedback}/>{notify.notice}<div className="list work-list">{rows.map(row)}</div>{feedback.data && !rows.length && <p className="muted">暂无匹配反馈。</p>}</section>
      <div className="stack"><form className="panel stack" onSubmit={submit}><h2><Plus size={17}/> 新建候选</h2>
        {linked && <div className="notice info between"><span>纠错 · {linked.comment || linked.id}</span><button type="button" className="small" onClick={unlink}>解除关联</button></div>}
        <label>提示指令<textarea id="instruction" value={instruction} onChange={edit} rows={2} required maxLength={400} placeholder="说明答复的语气与结构"/></label>
        <label>模型路由<input placeholder="填写实际部署的模型路由" value={model} onChange={route} required maxLength={96} pattern="[A-Za-z0-9_.:\-]+" list="known-models"/></label>
        <datalist id="known-models"><option value="atlas-auto"/>{local ? <><option value="local-brief"/><option value="local-extractive"/></> : <><option value="atlas-lite"/><option value="atlas-pro"/><option value="p11"/></>}</datalist>
        <div className="form-actions"><button disabled={locked || !items.length || !instruction.trim() || !model.trim() || (!!selected && !linked)} className="primary">创建草稿</button></div></form>
        <details className="panel"><summary>从 PromptPilot 导入草稿</summary>
          <form className="stack" onSubmit={importDraft}><label>外部提示版本<input value={pilot} onChange={editPilot} required maxLength={64} placeholder="输入本店绑定任务的版本号"/></label>
            <div className="between"><small>使用上方模型路由 · {model}</small><button disabled={locked || !items.length || !pilot.trim() || !model.trim()}>读取外部版本并创建草稿</button></div></form>
        </details>
        {action.notice}<Reading state={prompts}/>
        {!candidate && prompts.data && !prompts.loading && <p className="notice warning">{choice ? '当前版本不在返回的记录中，请重新选择。' : '尚无提示版本。'}</p>}
        {!candidate && !!versions.length && <div className="actions versions">{versions.map(version)}</div>}
        {candidate && <section className="panel stack"><div className="panel-head"><h2><GitBranch/>版本历史</h2><button className="small" onClick={copy}>复制到候选</button></div>
          <div className="actions versions">{versions.map(version)}</div>
          <div className="inset"><div className="between"><strong>v{candidate.version} · {candidate.model}</strong><small>{date(candidate.created_at)}</small></div><p>{candidate.instruction}</p>
            {candidate.feedback_id && <small>关联反馈 · {candidate.feedback_id}</small>}</div>
          {candidate.evaluation?.id && <><div className="between"><h3>复测报告</h3>{candidate.evaluation.score != null && <strong>得分 {candidate.evaluation.score}</strong>}</div>
            {candidate.evaluation.tested_at && <small>复测时间 · {date(candidate.evaluation.tested_at)}</small>}
            {candidate.evaluation.product_id && <small>本次报告商品 · {candidate.evaluation.product_id}</small>}{candidate.evaluation.reason && <p className="notice warning">{candidate.evaluation.reason}</p>}
            {candidate.evaluation.cases?.map(result)}<details><summary>原始评测证据</summary><pre>{JSON.stringify(candidate.evaluation,null,2)}</pre></details></>}
          {candidate.status !== 'active' && (candidate.feedback_id ? <p className="muted">复测商品 · {original || '按原反馈锁定'}</p> :
            <fieldset className="bare" disabled={locked}><label>复测商品<ProductFilter items={items} value={sku} change={target} all={false}/></label></fieldset>)}
          <div className="form-actions">{['draft','failed','tested','retired'].includes(candidate.status) && <button onClick={test} disabled={locked || !items.length || (!candidate.feedback_id && !sku)}><FlaskConical/>执行复测</button>}
            {review && ['tested','retired'].includes(candidate.status) && <button className="primary" onClick={activate} disabled={locked || candidate.evaluation?.passed === false || (!candidate.feedback_id && !!candidate.evaluation?.product_id && candidate.evaluation.product_id !== sku)}><CheckCircle2/>{candidate.status === 'tested' ? '审核上线' : '回退至此版'}</button>}</div>
        </section>}</div>
    </div></>
}

type Network = {
  frames: number; lost: number; actual_loss: number; burst: boolean; fec: boolean; adaptive: boolean; seed: number
  missing: number; recovered: number; stalls: number; stall_ms: number; integrity: number; rtt_ms: number; duration_ms: number
}
type Budget = { samples: number; prompt_version: number; budget_95: boolean; mean: Record<string, number> }
type Percentile = { p50: number | null; p95: number | null; p99: number | null }
type Metrics = {
  total: number; voice: number; budget_samples: number; budget_covered: number; budget_coverage: number | null
  index_hits: number; prefix_hits: number; provider_hits: number; provider_observations: number
  latency_ms: Record<string, Percentile>; cache_ms: Record<string, Percentile>
}
type Benchmark = { queries: number; repeats: number; k: number; items: {
  name: string; dimensions: number; candidates: number; dense_weight: number; rerank: boolean; int8: boolean
  latency_ms: Percentile; index_bytes: number; total_bytes: number; accuracy: number; recall_at_2: number
}[] }
const metricNames: Record<string,string> = { server_ms:'服务端', first_text_ms:'首个可见文本', complete_ms:'完整答复', first_audio_ms:'首段语音', cold:'索引冷缓存', warm:'索引暖缓存' }

/** 对有分母的比例显示百分比。参数为可空数值，返回格式化字符串，缺样本返回未测，无异常。 */
function percentage(value: number | null) { return value == null ? '未测' : (value * 100).toFixed(1) + '%' }

/** 展示实验与真实样本指标。参数为商品列表、初始编码与目录导航，返回分位统计与独立实验区，执行错误可重试。 */
export function Experiments({ items, initial, openCatalog }: Scope) {
  const metrics = useResource<Metrics>('/api/metrics')
  const value = metrics.data
  const [sku,setSku] = useState(initial)
  const [benchmark,setBenchmark] = useState<Benchmark>()
  const [network,setNetwork] = useState<Network>()
  const [prior,setPrior] = useState<Network>()
  const [budget,setBudget] = useState<Budget>()
  const retrieval = useAction()
  const simulation = useAction()
  /** 选择实验商品并淘汰其他商品的结果。参数为商品编号字符串，无返回值和异常。 */
  function choose(id: string) { setSku(id); setBenchmark(undefined); setBudget(undefined); retrieval.clear() }
  /** 执行请求对应的快照实验。无参数，返回 Promise<void>，失败向上传递。 */
  async function run() { setBenchmark(undefined); setBenchmark(await post<Benchmark>('/api/experiments/retrieval?product_id=' + encodeURIComponent(sku),{})) }
  /** 单独启动检索对照。无参数、返回值和异常。 */
  function compare() { void retrieval.run(run) }
  /** 使用所选商品的批准知识检验提示预算。无参数，返回 Promise<void>，失败抛出接口异常。 */
  async function estimate() { setBudget(undefined); setBudget(await post<Budget>('/api/experiments/prompt?product_id=' + encodeURIComponent(sku),{})) }
  /** 发起预算对照。无参数、返回值和异常。 */
  function compareBudget() { void retrieval.run(estimate) }
  /** 发起弱网模拟。参数为表单提交事件，无返回值，异常在面板内提示。 */
  function experiment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    /** 将百分数转换为后端比例，固定随机种子可供复测。无参数，返回 Promise<void>，异常向上传递。 */
    async function measure() {
      const next = await post<Network>('/api/experiments/network', {
        loss:Number(data.get('loss'))/100, burst:data.has('burst'), fec:data.has('fec'), seed:Number(data.get('seed')),
        adaptive:data.has('adaptive'), frames:Number(data.get('frames')), one_way_ms:Number(data.get('delay')), jitter_ms:Number(data.get('jitter')),
      })
      setPrior(network); setNetwork(next)
    }
    void simulation.run(measure)
  }
  /** 比较相邻两次模拟的真实收帧与恢复结果。参数为网络报告和行标题，返回表格行，无异常。 */
  function networkRow(row: Network, label: string) {
    return <tr><td>{label} · {row.seed}</td><td>{row.burst ? '突发' : '随机'} · {row.fec ? '开' : '关'} / {row.adaptive ? '开' : '关'}</td>
      <td>{row.duration_ms} / {row.rtt_ms}</td><td>{percentage(row.actual_loss)}</td><td>{row.recovered} / {row.missing}</td>
      <td>{row.stalls} / {row.stall_ms}</td><td>{percentage(row.integrity)}</td></tr>
  }
  /** 展示各延迟分位，无观测时保持未测。参数为指标与分位元组，返回表格行，无异常。 */
  function percentile([key,row]: [string,Percentile]) {
    return <tr key={key}><td>{metricNames[key] ?? key}</td><td>{row.p50 ?? '未测'}</td><td>{row.p95 ?? '未测'}</td><td>{row.p99 ?? '未测'}</td></tr>
  }
  /** 渲染检索变体的指标和参数。参数为对照结果，返回表格行，无异常。 */
  function variant(row: Benchmark['items'][number]) {
    return <tr key={row.name}><td>{row.name}</td><td>{row.dimensions} / {row.candidates} / {row.dense_weight}</td>
      <td>{percentage(row.accuracy)}</td><td>{percentage(row.recall_at_2)}</td><td>{row.latency_ms.p95 ?? '未测'}</td><td>{row.index_bytes} / {row.total_bytes}</td></tr>
  }
  return <><div className="page-head"><div><h1>实验与指标</h1><p>本店已完成的咨询样本。实验结果与线上观测独立展示。</p></div>
    <button onClick={metrics.refresh}><RefreshCw/>刷新指标</button></div><Reading state={metrics}/>
    {value && <><div className="stats">
      <div className="stat"><span>咨询轮次</span><strong>{value.total}</strong><small>语音通道 {value.voice} 轮</small></div>
      <div className="stat"><span>预算覆盖率</span><strong>{percentage(value.budget_coverage)}</strong><small>{value.budget_covered} / {value.budget_samples} 轮有预算记录</small></div>
      <div className="stat"><span>索引命中次数</span><strong>{value.index_hits}</strong><small>前缀命中 {value.prefix_hits} 次</small></div>
      <div className="stat"><span>模型缓存命中</span><strong>{value.provider_observations ? value.provider_hits : '未测'}</strong><small>可观测 {value.provider_observations} 轮</small></div></div>
      <section className="panel stack"><h2>响应耗时（毫秒）</h2><div className="table-wrap"><table><thead><tr><th>阶段</th><th>P50</th><th>P95</th><th>P99</th></tr></thead>
        <tbody>{Object.entries(value.latency_ms).map(percentile)}{Object.entries(value.cache_ms).map(percentile)}</tbody></table></div></section></>}
    <section className="panel stack"><div className="panel-head"><h2><ClipboardList/>检索与提示预算</h2><div className="actions">
      <fieldset disabled={retrieval.busy} className="bare"><ProductFilter items={items} value={sku} change={choose} all={false}/></fieldset>
      <button className="primary" onClick={compare} disabled={retrieval.busy || !sku}><FlaskConical/>运行检索对照</button><button onClick={compareBudget} disabled={retrieval.busy || !sku}>运行预算对照</button></div></div>{retrieval.notice}
      {!items.length && <div className="notice info between">运行对照需要商品和已发布知识。<button onClick={openCatalog}>查看商品与定价</button></div>}
      {budget && <><h3>本地估算 · 提示 v{budget.prompt_version} · {budget.samples} 个样本</h3>
        <dl className="kv"><dt>固定 / 分级预算覆盖</dt><dd>{percentage(budget.mean.fixed_fit)} / {percentage(budget.mean.tiered_fit)}</dd>
          <dt>正序 / 逆序覆盖</dt><dd>{percentage(budget.mean.ordered_fit)} / {percentage(budget.mean.reverse_fit)}</dd>
          <dt>合并 / 拆分 Token</dt><dd>{budget.mean.merged.toFixed(1)} / {budget.mean.split.toFixed(1)}</dd>
          <dt>前缀缓存命中</dt><dd>{percentage(budget.mean.prefix_hit)}</dd></dl>
        <details><summary>预算样本明细</summary><pre>{JSON.stringify(budget,null,2)}</pre></details></>}
      {benchmark && <><p>同一批准快照 · {benchmark.queries} 个问题 · 各执行 {benchmark.repeats} 次</p>
        <div className="table-wrap"><table><thead><tr><th>方案</th><th>维度 / 候选 / 稠密权重</th><th>准确率</th><th>召回率@{benchmark.k}</th><th>P95（毫秒）</th><th>索引 / 总字节</th></tr></thead>
          <tbody>{benchmark.items.map(variant)}</tbody></table></div><details><summary>展开逐题结果</summary><pre>{JSON.stringify(benchmark,null,2)}</pre></details></>}
    </section>
    <form className="panel stack" onSubmit={experiment}><h2>弱网模拟</h2><p className="muted">使用合成数据模拟丢包与恢复，设备通话质量需另行实测。</p>
      <div className="form-grid"><label>丢包率（%）<input type="number" name="loss" min={0} max={100} defaultValue={50} required/></label>
        <label>随机种子<input type="number" name="seed" min={0} max={2147483647} defaultValue={42} required/></label>
        <label>单向延迟（毫秒）<input type="number" name="delay" min={0} max={500} defaultValue={40} required/></label>
        <label>抖动范围（毫秒）<input type="number" name="jitter" min={0} max={250} defaultValue={30} required/></label>
        <label>帧数（每帧 20 毫秒）<input type="number" name="frames" step={4} min={20} max={1500} defaultValue={500} required/></label>
        <label className="check"><input type="checkbox" name="adaptive" defaultChecked/>自适应抖动缓冲</label>
        <label className="check"><input type="checkbox" name="burst"/>突发丢包</label><label className="check"><input type="checkbox" name="fec" defaultChecked/>前向纠错（FEC）</label></div>
      {simulation.notice}<div className="form-actions"><button disabled={simulation.busy}><FlaskConical/>运行弱网模拟</button></div>
      {network && <><div className="table-wrap"><table><thead><tr><th>实验 / 种子</th><th>丢包 · 纠错 / 缓冲</th><th>时长 / 往返（毫秒）</th><th>实测丢包</th>
        <th>恢复 / 缺失帧</th><th>中断次数 / 毫秒</th><th>完整帧占比</th></tr></thead><tbody>{networkRow(network,'本次')}{prior && networkRow(prior,'上次')}</tbody></table></div>
        <details><summary>合成信号实验明细</summary><pre>{JSON.stringify({ current:network, previous:prior },null,2)}</pre></details></>}
    </form></>
}
