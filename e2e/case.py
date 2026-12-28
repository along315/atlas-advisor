"""通过远行服务包咨询，检查证据和结构化报价，再登记一笔测试购买意向。"""

from collections.abc import Callable

from playwright.sync_api import Page, expect


def submit_intent(page: Page, shot: Callable[[str], None]) -> str:
    """在 Page 的模拟意向窗口中核对金额再提交，通过 shot(str) 保存结果，返回意向单号。

    价格变化、非模拟场景或回读失败时抛 AssertionError，操作超时抛 TimeoutError；
    截图回调异常原样传递。
    """
    checkout = page.get_by_role("dialog", name="确认意向单")
    # 限定只在合成商品的模拟意向单操作，不自动同意意外出现的替代报价。
    expect(checkout.get_by_text("模拟下单", exact=True)).to_be_visible()
    expect(checkout.get_by_text("远行服务包", exact=True)).to_be_visible()
    expect(checkout.get_by_text("仅登记购买意向，不会扣款。")).to_be_visible()
    price = checkout.locator(".price").inner_text()
    assert price.startswith("USD "), "模拟商品未显示结构化美元报价"
    page.wait_for_timeout(1_600)
    checkout.get_by_role("button", name="确认提交", exact=True).click()
    receipt = page.get_by_role("dialog", name="意向单已提交")
    expect(receipt.get_by_text("已核对意向单记录", exact=False)).to_be_visible()
    expect(receipt.locator(".price")).to_have_text(price)
    code = receipt.locator("p.mono").inner_text().split("·")[-1].strip()
    assert code, "未展示本次意向单编号"
    page.wait_for_timeout(1_100)
    shot("result")
    page.wait_for_timeout(1_500)
    receipt.get_by_role("button", name="查看意向单").click()
    return code


def run(page: Page, shot: Callable[[str], None]) -> None:
    """在 Page 上录制图文咨询、追踪、核价和模拟意向单，通过 shot(str) 提交截图，无返回值。

    缺失素材、报价或模拟回执时抛 AssertionError；点击或等待超时抛 TimeoutError，
    截图回调异常原样传递。
    """
    expect(page.get_by_role("heading", name="商品咨询", exact=True)).to_be_visible()
    page.get_by_role("button", name="新会话", exact=True).click()
    page.locator(".sku-list button").filter(has_text="TRAVEL-01").click()
    composer = page.get_by_label("咨询内容", exact=True)
    page.get_by_role("button", name="了解服务内容", exact=True).click()
    expect(composer).to_have_value("里面有几份指南？能看看图和讲解视频吗？今天多少钱？")
    page.wait_for_timeout(800)
    page.get_by_role("button", name="发送", exact=True).click()
    answer = page.locator(".messages .message.assistant").last
    expect(answer.locator(".quote .price")).to_be_visible(timeout=35_000)
    expect(answer.locator(".sources summary").first).to_be_visible()
    expect(answer.locator(".media-grid img").first).to_be_visible()
    expect(answer.locator(".media-grid img").first).not_to_have_js_property("naturalWidth", 0)
    expect(answer.locator(".media-grid video").first).to_be_visible()
    page.wait_for_timeout(1_200)
    shot("overview")

    # 追踪窗口展示服务端记录的动作与报价版本，不能依据回复正文推定工具已运行。
    answer.get_by_role("button", name="咨询追踪", exact=True).click()
    trace = page.get_by_role("dialog", name="咨询追踪")
    expect(trace.locator(".timeline li").first).to_be_visible()
    expect(trace.get_by_text("报价快照", exact=True)).to_be_visible()
    page.wait_for_timeout(1_800)
    trace.get_by_role("button", name="关闭", exact=True).click()
    answer.get_by_role("button", name="确认意向", exact=True).click()
    code = submit_intent(page, shot)
    expect(page.get_by_role("heading", name="意向单", exact=True)).to_be_visible()
    expect(page.get_by_text(code, exact=True)).to_be_visible()
    page.wait_for_timeout(1_700)
