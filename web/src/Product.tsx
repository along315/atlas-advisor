import { useState } from 'react'
import { BookOpen, ChartNoAxesCombined, Compass, Headset, MessagesSquare, NotebookTabs, Package, ShoppingBag } from 'lucide-react'
import type { User } from './api'
import { Reading, Workspace, useResource, type Catalog, type MenuItem } from './AdvisorKit'
import { Consultation } from './Consultation'
import { Library, Orders, Pricing, Tickets } from './Workbench'
import { Quality, Experiments } from './Quality'
import './atlas.css'
import './product.css'

/** 智能商品顾问入口。参数为当前登录用户，返回按用户与店铺权限分组的应用，读取失败可在原页重试。 */
export default function Product({ user }: { user: User }) {
  const [page, setPage] = useState('商品咨询')
  const sessionKey = 'advisor.session.' + user.shop_id + '.' + user.user_id
  /** 恢复当前标签下最后的会话指针。无参数，返回会话标识字符串，存储不可用时返回空串。 */
  function restore() {
    try { return sessionStorage.getItem(sessionKey) ?? '' } catch { return '' }
  }
  const [session, updateSession] = useState(restore)
  /** 仅存本人会话编号，重载时重新检查权限和最新商品。参数为字符串，无返回值，存储不可用时只保留内存状态。 */
  function setSession(id: string) {
    updateSession(id)
    try {
      if (id) sessionStorage.setItem(sessionKey,id)
      else sessionStorage.removeItem(sessionKey)
    } catch { /* 设备禁用存储时仍允许继续咨询。 */ }
  }
  const [sku, setSku] = useState('')
  const [ticketId, setTicket] = useState('')
  const [librarySku, setLibrarySku] = useState('')
  const catalog = useResource<Catalog>('/api/products')
  const items = catalog.data?.items ?? []
  const local = catalog.data?.mode === 'local'
  const admin = user.role === 'admin'
  const operate = admin || user.role === 'operator'
  const review = admin || user.role === 'reviewer'
  const reply = operate || user.role === 'agent'
  const manage = operate || review
  const rights = { operate, review, reply, manage, staff: reply || review }
  const menu: MenuItem[] = [
    { title:'商品咨询', icon:MessagesSquare, group:'咨询服务' },
    { title:'意向单', icon:ShoppingBag },
    { title:'人工工单', icon:Headset },
  ]
  if (manage) menu.push(
    { title:'商品与定价', icon:Package, group:'店铺运营' },
    { title:'知识与媒体', icon:BookOpen },
    { title:'反馈与版本', icon:NotebookTabs, group:'质量管理' },
    { title:'实验与指标', icon:ChartNoAxesCombined },
  )
  /** 保留会话定位，进入定价页时主动核对版本。参数为页面标题字符串，无返回值和异常。 */
  function navigate(title: string) {
    setPage(title); setTicket(''); setLibrarySku('')
    if (title === '商品与定价' || title === '商品咨询') catalog.refresh()
  }
  /** 从消息进入对应工单。参数为工单标识字符串，无返回值和异常。 */
  function ticket(id: string) { setTicket(id); setPage('人工工单') }
  /** 从确认窗口进入本人意向列表。无参数、返回值和异常。 */
  function orders() { navigate('意向单') }
  /** 从意向单回到咨询。无参数、返回值和异常。 */
  function chat() { navigate('商品咨询') }
  /** 从空店入口打开本店商品登记页。无参数、无返回值，导航不抛异常。 */
  function openCatalog() { navigate('商品与定价') }
  /** 从指定商品卡进入资料维护。参数为商品编码字符串，无返回值和异常。 */
  function materials(id: string) { navigate('知识与媒体'); setLibrarySku(id) }
  /** 在新会话中试用所选商品，避免无意改变历史咨询。参数为商品编码字符串，无返回值和异常。 */
  function consult(id: string) { setSku(id); setSession(''); chat() }
  /** 选取当前咨询商品作为实验的初始范围。参数为本店商品对象，返回是否匹配的布尔值，无异常。 */
  function selected(item: Catalog['items'][number]) { return item.id === sku }
  const target = items.find(selected)?.id ?? items[0]?.id ?? ''
  return <Workspace user={user} name="智能商品顾问" slug="advisor" icon={Compass} menu={menu} page={page} navigate={navigate}
    mode={catalog.data && (local ? '本地模式' : '联动模式')}>
    <Reading state={catalog}/>
    {page === '商品咨询' && catalog.data && (items.length ?
      <Consultation items={items} userId={user.user_id} sku={sku} setSku={setSku} session={session} setSession={setSession} ticket={ticket} orders={orders}/> :
      <div className="panel empty">本店暂无可咨询商品。
        <div className="actions">{operate && <button className="primary" onClick={openCatalog}><Package/>登记首件商品</button>}
          <button onClick={catalog.refresh}>重新读取</button></div>
      </div>)}
    {page === '意向单' && <Orders items={items} chat={chat}/>}
    {page === '人工工单' && <Tickets items={items} rights={rights} initial={ticketId}/>}
    {manage && page === '商品与定价' && <Pricing items={items} operate={operate} reload={catalog.refresh} loading={catalog.loading} materials={materials} consult={consult}/>}
    {manage && page === '知识与媒体' && catalog.data && <Library items={items} rights={rights} local={local} initial={librarySku} consult={consult} openCatalog={openCatalog}/>}
    {manage && page === '反馈与版本' && catalog.data && <Quality review={review} local={local} items={items} initial={target} openCatalog={openCatalog}/>}
    {manage && page === '实验与指标' && catalog.data && <Experiments items={items} initial={target} openCatalog={openCatalog}/>}
  </Workspace>
}
