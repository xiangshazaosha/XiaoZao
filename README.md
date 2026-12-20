<div align="center">

# 小造 XiaoZao

**想造就造出品的 AI 生活助手**

生活琐事，交给小造。

[离线体验](#离线体验) · [购物比价](shopping/WORKFLOW.md) · [外卖核价](takeout/README.md) · [小爱音箱](xiao_bridge/README.md) · [非商业许可](LICENSING.md)

</div>

---

> “这台相机现在买划算吗？再等几天能不能更便宜？”

小造把同款商品的优惠、运费和结算金额放在一起比，再用有出处的历史好价帮你判断买点。遇到新客专享、需要拼团或当面开机的低价，它会把条件单独列出来。

**询价只读。当前版本不会自动提交订单或付款。**

## 小造能帮你做什么？

| 你想知道 | 小造怎么查 |
| --- | --- |
| 同一款商品，哪家实际付得少？ | 按型号、套装、数量和配送范围核对淘宝／天猫、京东、拼多多。分开展示参考价和已核实的应付金额。 |
| 领券、凑单到底省不省？ | 先算单买用券价，再把凑单商品、运费和其他费用一起算进去，比较整单支出。 |
| 现在买，还是等活动？ | 对照同款历史好价和近期活动。只看到 618、双11、双12 等日历节点时，不承诺会降价。 |
| 同一家店的午饭，哪边更便宜、哪边更快？ | 在同一分店、菜品、规格和地址下，分别比较含配送费、打包费的总价与预计送达时间。 |
| 不想打开电脑看结果？ | 由小爱音箱接收购物口令，电脑核价，音箱播报结果。 |

## 离线体验

准备好 Git 和 Python 3.12–3.14。在终端运行以下命令即可试用模拟数据，无需登录商城、连接音箱或提供个人资料。

```powershell
git clone https://github.com/xiangshazaosha/XiaoZao.git
cd XiaoZao
python -m shopping plan examples/plan.fixture.json
```

**这份示例怎么看？**

> 订单预览应付 **2,099 元**。同条件历史好价 **1,899 元**，相差 **200 元**。另有一条 1,699 元的新客价，不拿它算差价。样例日期距双12还有 5 天，不急可以在活动前再比一次。

上面是对[模拟数据](examples/plan.fixture.json)的解读。命令输出 JSON，金额单位为分；示例日期与价格不代表实时行情。

```powershell
# 比较三家商城的报价，查看哪些价格尚未核实
python -m shopping compare examples/compare.fixture.json

# 比较两份外卖订单的总价和送达时间
python -m takeout compare examples/takeout.fixture.json

# 在终端模拟一次语音识别、购物转交和结果播报
python -m xiao_bridge demo
```

## 接入真实场景

### 购物比价

1. **边搜边比。** 桌面助手用内置联网搜索查优惠站、历史价和近期活动，把线索直接归入三家商城的候选。相同活动的转载只记一次，不同优惠入口分别保留。
2. **沿原入口核价。** Kimi WebBridge 只进入商城，核对实选规格、库存、券资格和整单应付。一条优惠失效就换下一条。仅在明确要求购买、权限允许且没有附加义务时，才可领取必要的免费券。

本地规划器本身不联网，也不操作账户。真实核价需要支持相关工具的桌面助手和浏览器环境。未核实的价格不能当作结算价，订单预览也不是已下单。

[购物执行技能](.agents/skills/shopping-executor/SKILL.md) · [浏览器执行流程](shopping/WORKFLOW.md) · [优惠规划与买点建议](shopping/PLANNING.md)

### 外卖核价

支持美团外卖与淘宝闪购的报价比较和订单预览复核。目前可通过浏览器读取淘宝闪购的附近商家和菜单；美团网页菜单尚未打通，可用已有报价进行比较。外卖模块暂未接入音箱。

[外卖模块使用说明](takeout/README.md)

### 小爱音箱

配置好电脑端桥接后，可以这样问：

> 小爱同学，生活助手购物，帮我查一下大疆 Action 6 标准套装。

「小造」是项目名，音箱仍使用原有唤醒词。单条购物口令之外，还可以说「进入生活助手」，开启 45 秒对话模式。受限语音执行器只能使用本次商城回执，不能独立查站外历史价。

[设备与登录配置](xiao_bridge/README.md) · [后台对话模式](xiao_bridge/README.md#4-后台独占语音模式) · [语音依赖](requirements-xiao.txt)

## 开发与接入

<details>
<summary>查看报价数据格式、优惠试算与预览校验</summary>

- 助理从自然语言或商品页整理 `request`；按 [样例](examples/compare.fixture.json) 填写 `offers`、`checks`。货币一律用整数分；价格、运费或配送状态未知用 `null`，不填 0。金额明细使用同一件数和同一价格口径，避免已含直减的商品小计再扣一次。
- 本地命令输出 `{"ok":true,"data":...}`；输入不合法时输出 `{"ok":false,"error":...}` 并退出非零。真实观测用 `data_source: "browser"`，Unix 秒时间戳按机器当前时间核验；`fixture` 必须带固定 `now`，不能作为真实结果。
- 可直接调用 `shopping.compare.compare(request, offers, checks=...)`。排名基于当前已证实的总额；若并列，返回多个 ID；没有可核实报价时不编造推荐。报价有效期沿用主项目两分钟规则。
- 需核验已经打开的预览时，用 `verify_handoff(request, selected, preview)` 或 `python -m shopping verify-handoff <观察数据.json>`。`selected` 是用户已认可的核实报价，`preview` 为新读取的官方订单预览。规格、店铺、数量、地址、优惠或金额发生变化时退回核对。只有通过才返回 `prepared`；不通过返回 `handoff`。两者的 `ordered` 均为 `false`。比价阶段另用 `compared`，不要映射为主项目的「已下单」。
- `python -m shopping plan-deal <方案.json>` 只试算同店、同款且明确兼容的优惠组合。试算不会领取优惠券或修改购物车。

</details>

安装[音箱模块依赖](xiao_bridge/README.md#1-实听验收电脑与音箱均需联网)后，在对应 Python 环境运行完整测试：

```powershell
python -m unittest discover -s tests -v
```

请勿提交 `.xiao-local/`、账号凭据、设备标识、真实订单、收货信息或语音记录。反馈问题时请使用脱敏样例。

## 许可与署名

**想造就造出品 · [笑爷维护](https://github.com/xiangshazaosha) · 源码公开，仅限非商业用途**

本项目自有代码、技能、模板和文档采用《笑爷非商业同许可源码公开许可 2.0》。允许非商业使用与修改；对外分发或提供网络服务时，须按许可保留署名并以同一许可提供对应源码。企业业务使用、收费部署、商业代购、带佣导购等须事先另获书面授权。第三方内容遵循各自许可。

[完整许可（中英双语）](LICENSE) · [使用示例与商业授权](LICENSING.md)
