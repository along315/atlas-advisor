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
  const [session, setSession] = useState('')
  const [sku, setSku] = useState('')
  const [ticketId, setTicket] = useState('')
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
    setPage(title); setTicket('')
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
  return <Workspace user={user} name="智能商品顾问" slug="advisor" icon={Compass} menu={menu} page={page} navigate={navigate}
    mode={catalog.data && (local ? '本地模式' : '联动模式')}>
    <Reading state={catalog}/>
    {page === '商品咨询' && catalog.data && (items.length ?
      <Consultation items={items} userId={user.user_id} sku={sku || items[0].id} setSku={setSku} session={session} setSession={setSession} ticket={ticket} orders={orders}/> :
      <div className="panel empty">本店暂无可咨询商品。
        <div className="actions">{operate && <button className="primary" onClick={openCatalog}><Package/>登记首件商品</button>}
          <button onClick={catalog.refresh}>重新读取</button></div>
      </div>)}
    {page === '意向单' && <Orders items={items} chat={chat}/>}
    {page === '人工工单' && <Tickets items={items} rights={rights} initial={ticketId}/>}
    {manage && page === '商品与定价' && <Pricing items={items} operate={operate} reload={catalog.refresh} loading={catalog.loading}/>}
    {manage && page === '知识与媒体' && catalog.data && <Library items={items} rights={rights} local={local}/>}
    {manage && page === '反馈与版本' && catalog.data && <Quality review={review} local={local}/>}
    {manage && page === '实验与指标' && <Experiments items={items}/>}
  </Workspace>
}
