<div align="center">

# 小造 XiaoZao

**想造就造出品 · 给本机 AI Agent 使用的生活助手** · [v0.2.2 更新说明](CHANGELOG.md)

生活琐事，交给小造。

[复制给本机 Agent 安装](#本机安装) · [安装 Kimi WebBridge](#安装-kimi-webbridge) · [连接 Dot](#连接-dot) · [复制给 Dot 的规则](#复制给-dot-的购物全局规则) · [外卖核价](#外卖核价) · [小爱音箱](xiao_bridge/README.md)

</div>

> [!IMPORTANT]
> **小造是给本机 Agent（如 Codex）用的项目，不是独立 App。** 把仓库里的文件直接放进电脑上的 **`小造生活助手`** 文件夹，在 Agent 中打开这个文件夹。不要改项目里的文件名，也不要再套一层 `XiaoZao`。
>
> **先把[安装提示](#本机安装)发给本机 Agent，想从手机使用再把[全局规则](#复制给-dot-的购物全局规则)发给 Dot。** 文件夹名方便双方找到同一份项目；Dot 还需要电脑访问授权和实际完整路径，不会凭名字自动连接。
>
> **小爱音箱仍在试验中。** 可能漏唤醒、续听不成功，或与原生小爱抢答。建议先用本机文字或 Dot；不接音箱也能用购物功能。询价只读，目前不会自动提交订单或付款。

## 本机安装

**第一段：复制给电脑上的 Agent。** 选择一台能运行本地命令的电脑。以下以 Windows 的 `E:\小造生活助手` 为例，没有 E 盘就换成其他可写位置，保留最后一级文件夹名。安装提示和 Dot 规则必须使用同一路径。

```text
请在本机为你自己安装小造，作为你的生活助手项目。
仓库：https://github.com/xiangshazaosha/XiaoZao
目标目录：E:\小造生活助手

1. 检查 Git 和 Python 3.12–3.14。目标不存在或为空时，直接克隆到目标目录，
   不再建 XiaoZao 子目录。已有同一项目则复用。路径不可用或内容不明时
   先问我，不覆盖、不搬动已有文件。
2. 进入根目录，先读 AGENTS.md，确认下列文件能直接访问：
   .agents/skills/shopping-executor/SKILL.md 和 shopping/WORKFLOW.md。
   离线自检：python -m shopping plan examples/plan.fixture.json
3. 先读 shopping/WEBBRIDGE.md，按实际系统检查 Kimi，Codex 示例：
   python -m shopping.bridge_check --start --agent Codex
   只按需启动已安装的本地服务，按 state 处理。若确需我复制指令，
   直接给我本系统对应的 Kimi 官网指令框链接，不要只给首页。
   每次只说需要我做的一步。我回复后你接着复查，不重复安装。
   不擅自添加浏览器扩展、升级、重启或改端口。
4. 返回项目入口的完整路径、离线退出码和模拟差价、桥接状态及待办。
   把 README 的 Dot 规则按实际入口路径填好给我复制。
本次只安装和检查，不访问商城、不登录、不购物、不开音箱。
```

安装后用本机 Agent 打开这个项目。例如：

```text
E:\小造生活助手\
├── AGENTS.md                         ← Agent 从这里开始
├── .agents\skills\shopping-executor\SKILL.md
├── shopping\WORKFLOW.md
├── takeout\
└── …                                 ← 其余仓库文件也要保留
```

<details>
<summary>想自己安装？查看 Git 和 ZIP 两种方式</summary>

在 PowerShell 中运行（新安装才执行第一行）：

```powershell
git clone https://github.com/xiangshazaosha/XiaoZao.git "E:\小造生活助手"
Set-Location -LiteralPath "E:\小造生活助手"
python -m shopping plan examples/plan.fixture.json
```

下载 ZIP 时，新建 `小造生活助手`，把压缩包中 **`XiaoZao-main` 里面的全部内容**放进去，包含隐藏的 `.agents`。正确路径是 `小造生活助手\AGENTS.md`，不是 `小造生活助手\XiaoZao-main\AGENTS.md`。已有安装可用指向原项目的同名目录链接，不必重复下载。打开这个目录后再执行上面的自检命令。[看懂模拟结果](#离线体验)

</details>

## 安装 Kimi WebBridge

**装过但没连上？不要先重装。** Kimi WebBridge 现称「Kimi 浏览器扩展」。电脑上的连接程序、浏览器里的扩展、本机 Agent 的技能要分别检查。只做离线试算不用安装。

### 复制给本机 Agent 排查

在本机 Agent 里打开 `小造生活助手`，把下面整段发给它。**Agent 必读：[逐步安装、故障处理与验收](shopping/WEBBRIDGE.md)**。

```text
请在这台电脑上帮我装好并检查 Kimi WebBridge。先读 AGENTS.md 和
shopping/WEBBRIDGE.md。确认是浏览器所在的系统和账户，再检查项目路径、
Python、本地服务、扩展、当前 Agent 技能和 curl。允许按需启动已安装的服务。
先根据自检结果排查，能自己解决的不要让我做。不要从头重装。

如果要我复制官方指令，直接发我当前系统对应的 Kimi 官网指令框链接，
告诉我点哪个「复制代码」、粘贴到哪里。若缺扩展就发对应浏览器的商店直链。
一次只让我做一件事，我回复后从这一步继续。不擅自升级、重启或改端口。
最后复查并告诉我哪些通过、还差什么。不要访问商城、登录账号或购物。
```

### 本人需要操作时

1. **缺电脑上的连接程序**：按本机系统点下表链接，点对应代码框右上角的「复制代码」，把整段粘贴回**本机 Agent 的同一对话**，按官方提示确认。不用自己在终端运行，也不要发给云端 Dot。

   | 电脑系统 | Kimi 官方安装指令直达 | 若没自动定位 |
   | --- | --- | --- |
   | Windows | [定位到 Windows 的 PowerShell 指令](https://www.kimi.com/help/kimi-browser-extension/kimi-browser-extension-introduction#step-2--s57pvc:~:text=%E5%A6%82%E6%9E%9C%E4%BD%A0%E6%98%AF%20Windows%20%E7%94%A8%E6%88%B7) | Ctrl+F 搜「如果你是 Windows 用户」 |
   | macOS | [定位到 macOS 的 Bash 指令](https://www.kimi.com/help/kimi-browser-extension/kimi-browser-extension-introduction#step-2--s57pvc:~:text=%E5%A6%82%E6%9E%9C%E4%BD%A0%E6%98%AF%20macOS%20%E7%94%A8%E6%88%B7) | ⌘F 搜「如果你是 macOS 用户」 |

   两条链接都在官网 Step 2 的「方式二：搭配 Local Agent」。不要复制上方 Kimi Work 的内容或下方示例。已有扩展也能从「设置 → 本地 Agent 远程控制 → 去连接」取得配置指令。
2. **缺浏览器扩展**：在平时登录商城的浏览器中选择 [Chrome 商店的 Kimi](https://chromewebstore.google.com/detail/kimi/fldmhceldgbpfpkbgopacenieobmligc) 或 [Edge 商店的 Kimi](https://microsoftedge.microsoft.com/addons/detail/kimi-webbridge/bnlffdbcfnanfbknnlaflhlhkocccckg)，核对权限后添加。已经有扩展就不用再装。
3. **扩展已装但未连接**：打开 Kimi 侧边栏 → 设置 → 本地 Agent 远程控制 → 去连接。看到「已连接」就回本机 Agent 说「好了」，由它复查。若测试失败，告诉它错误提示，不要发送密码或验证码。

### Agent 如何确认成功

在项目根目录运行（macOS 用 `python3`，其他 Agent 用实际名称，例如 `--agent "Claude Code"`）：

```powershell
python -m shopping.bridge_check --start --agent Codex
```

只查看状态或做最后验收时去掉 `--start`。退出码为 `0`、`state` 为 `ready`，且 `running`、`extension_connected`、`skill_installed`、`curl_available` 都为 `true` 才算通过。**这不代表商城已登录。** 未通过时查[各状态对应的处理方法](shopping/WEBBRIDGE.md#2-看-json-的-state按结果跳转)，不把超时、缺技能或可选更新当成重装理由。

查实时价格还需要能联网搜索的 Agent 和已登录相应商城的浏览器。可在项目里试问：「帮我比一下大疆 Action 6 全新标准套装，只查价，不领券、不加购。」遇到登录、验证码，由本人在官方页面处理。

## 连接 Dot

1. **连接电脑。** 在存放项目的电脑打开 ChatGPT 桌面应用，进入 Dot 个人资料 → 电脑（Computers），找到这台电脑，选择「允许访问」，核对后再次确认。只连接可信电脑，使用期间保持电脑在线、桌面应用打开。[官方连接说明](https://help.openai.com/zh-hans-cn/articles/20001530-getting-started-with-your-dot)
2. **保存全局规则。** 把本机 Agent 填好路径的规则发给 Dot，或复制下面的购物规则，将第一行换成安装时返回的实际路径。可在手机端侧边栏「自定义 → 行为」选择对应的 Dot，检查或手动保存项目路径和规则正文。不要覆盖已有的其他指令。
3. **从手机发起。** 先用下方自检，再提真实需求。让 Dot [在已连接的电脑上启动 Codex 任务](https://developers.openai.com/training/walkthroughs/dots/work-and-codex)，而不是在云端另开仓库。只保存提示词不等于授予电脑访问权限，也不会同步本机的商城登录状态。

### 复制给 Dot 的购物全局规则

```text
本机项目：E:\小造生活助手（xiangshazaosha/XiaoZao）。
请将这个路径和以下规则保存为我的全局自定义指令，保留其他设置。
请复述保存的路径和触发条件。若无法保存，给我手动保存的文本，不声称已生效。
设置规则本身不发起购物。

只有我实际要求商品查价、比价、找券、判断买点或购买时，
才在已连接电脑上打开上述「小造生活助手」目录，交给本地 Codex 执行。
电脑离线、路径缺失或权限不足时请我确认；不猜路径、不在云端另建副本。
保留原话、预算、数量、规格和限制。同一任务只派一次，追问接续原任务。
先读 AGENTS.md、.agents/skills/shopping-executor/SKILL.md、
shopping/display_mode.txt，按 shopping/WORKFLOW.md 使用项目里的工具。
站外优惠和历史价只用内置联网搜索；商城核价按项目规则使用 Kimi WebBridge。
询价不领券、不加购；明确购买也不提交订单、不付款、不改地址、不接受额外义务。
登录和验证码交给本人，不索取凭据，不上传 .xiao-local、订单或语音记录。
报告同款已核实的整单应付、官方入口、优惠条件、未核实项和订单状态。
仅有展示价要明说；有可比历史好价时建议买或等。讨论、配置、测试不启动购物。
```

**保存后另开对话，先发这一句自检：**

> 只验证小造生活助手的本机连接，不购物。请在已连接电脑的项目根目录读取 AGENTS.md，并运行 `python -m shopping plan examples/plan.fixture.json`。告诉我实际目录、退出码、数据来源和模拟差价。不打开浏览器，不能执行就说原因。

正确结果应包含退出码 `0`、`fixture` 和差价 **200 元**（`20000` 分）。这只验证目录和本机 Python，不代表商城已登录。

## 小造能帮你做什么？

> “这台相机现在买划算吗？再等几天能不能更便宜？”

小造把同款商品的优惠、运费和结算金额放在一起比，再用有出处的历史好价帮你判断买点。遇到新客专享、需要拼团或当面开机的低价，它会把条件单独列出来。

| 你想知道 | 小造怎么查 |
| --- | --- |
| 同一款商品，哪家实际付得少？ | 按型号、套装、数量和配送范围核对淘宝／天猫、京东、拼多多。分开展示参考价和已核实的应付金额。 |
| 领券、凑单到底省不省？ | 先算单买用券价，再把凑单商品、运费和其他费用一起算进去，比较整单支出。 |
| 现在买，还是等活动？ | 对照同款历史好价和近期活动。只看到 618、双11、双12 等日历节点时，不承诺会降价。 |
| 同一家店的午饭，哪边更便宜、哪边更快？ | 有两份同店同餐报价时，比较含配送、打包费的实付和预计送达时间。美团需补充报价。 |
| 不想盯着电脑看结果？ | 用 Dot 接收回复，或试用小爱音箱：电脑核价，音箱播报。电脑仍需在线。 |

## 离线体验

**本机安装时的示例怎么看？**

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

**外卖网页也通过 Kimi WebBridge 读取，但目前不能自动跑完两家平台的比价。** 这是独立的只读模块，未接入音箱，不会代点餐、下单或付款。

| 环节 | 已实现 | 还需要什么 |
| --- | --- | --- |
| 淘宝闪购 | 读取官方网页上可见的附近商家、菜单和已打开的规格 | 登录后打开目标店。菜单价不是结算价，仍需核对整单费用。 |
| 美团外卖 | 打开官方消费者入口，识别登录、选城市、页面不可用等状态 | 暂不能自动读菜单。可提供官方 App 里去掉姓名、电话和详细地址的结算明细。 |
| 比较两份报价 | 本机按同一分店、菜品、规格、数量和配送条件，分别比较实付和预计送达时间 | 餐费、打包、配送、其他费用和已生效优惠都要核对。缺一边时不报跨平台最低价。 |

示例：「这两份是同一家店同一份午餐的结算明细，帮我算哪边便宜、哪边更快，不下单。」[看外卖模块使用说明和浏览器命令](takeout/README.md)

### 小爱音箱（实验性）

在电脑端启动[后台对话模式](xiao_bridge/README.md#4-后台独占语音模式)后，只需要打开一次：

> 小爱同学，打开小造。
>
> 帮我查一下大疆 Action 6 标准套装。
>
> 京东那款呢？
>
> 退出小造。

识别成「打开小灶」或使用旧口令「进入生活助手」也有效。默认空闲 **45 秒**退出，每次有效提问重新计时，窗口内不必反复说「打开小造」。LX06 会尝试在播报后续听；没亮灯时再喊「小爱同学」接问题即可，超时后再打开。也能一句说完：「小爱同学，打开小造，帮我查一下相机价格。」

这不是自定义硬件唤醒词，也不是持续录音。受限语音执行器只用本单商城回执，无法独立查站外历史价；完整比价优先用本机或 Dot。单条只读模式仍用「生活助手购物」前缀，与后台对话模式二选一。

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
