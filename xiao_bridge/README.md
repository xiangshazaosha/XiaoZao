# 小爱音箱购物入口

> [!WARNING]
> **语音仍在试验中，优先使用[本机文字或 Dot](../README.md#连接-dot)。** 小爱负责硬件唤醒和语音识别，小造只能在收到转写后响应，不能保证每次唤醒、自动续听或完全避免两边抢答。电脑必须保持在线，且已启动监听。
>
> 想说「**小爱同学，打开小造**」？先完成第 1 节登录与试播，再按[第 4 节](#4-后台独占语音模式)启动后台对话。默认 45 秒内可直接追问，不用每句都打开。也可以说「退出小造」。

两种用法**二选一**，同一项目同时只运行一个音箱监听器：

| 模式 | 入口 | 使用范围 |
| --- | --- | --- |
| 单条只读 | 第 1 节的 `listen`，每次说「生活助手购物，……」 | 小爱识别 → 桌面采价 → 本地核价 → 音箱播报，不自动提交到 Codex。 |
| 后台对话 | 第 4 节的 `start-voice.ps1`，说一次「打开小造」 | 连续问答，可选转交购物任务。购物结果以本单回执为准，不能替代桌面完整的站外历史价查询。 |

语音购物不会自行提交订单或付款。外卖暂未接入音箱。本文命令均在本机 **`小造生活助手`** 根目录运行。

主方案复用 [xiaogpt 3.24](https://pypi.org/project/xiaogpt/3.24/) 的登录、对话轮询和小米播报接口，不启用它的模型、连续对话或第三方 TTS。另一个候选 [migpt-all](https://github.com/tengxunlaozu/migpt-all) 作为适配参考，没有部署它的 Web 控制台。两套桥接无需同时运行。暂停小爱原生回答是尽力而为；机型、固件、账号服务和延迟都需要真机验证。

## 1. 实听验收（电脑与音箱均需联网）

从项目根目录打开 PowerShell。使用 Python 3.12–3.14；已经有 `.venv-xiao` 且依赖已装时，跳过前两行。

```powershell
python -m venv .venv-xiao
.\.venv-xiao\Scripts\python.exe -I -m pip --isolated install --target '.venv-xiao\Lib\site-packages' -r requirements-xiao.txt
$py = '.\.venv-xiao\Scripts\python.exe'
& $py -E -m xiao_bridge devices --login
```

只在自己的电脑前台终端输入绑定音箱的小米账号、密码，以及小米要求的验证信息，不要发到聊天。默认把登录凭据缓存到 `.xiao-local/mi.token`，后续同一电脑可复用。不要共享或同步该目录。`devices` 输出仅供本机核对，不需要上传设备 DID。把下面 `<型号>` 和 `<DID>` 换成同一台设备对应的值：

```powershell
& $py -E -m xiao_bridge probe --hardware '<型号>' --did '<DID>'
# 仅测试单条模式时执行下一行；想用「打开小造」可直接去第 4 节
& $py -E -m xiao_bridge listen --hardware '<型号>' --did '<DID>'
```

1. `probe` 后实听「小爱音箱播报测试」。只有终端回执、音箱不响时，按 [上游说明](https://github.com/yihong0618/xiaogpt#注意)核对机型是否需要在两条命令后加 `--use-command`。
2. `listen` 后，对音箱说「小爱同学，生活助手购物，测试连接」。应听到「生活助手购物已连接。这次没有查询商品」。再试一次普通的「现在几点」，确认不进入购物队列。
3. 对音箱说「小爱同学，生活助手购物，帮我查〔型号、规格〕」。音箱收到会先确认；有结果时再播报。首版每个监听器同时只受理一条，默认 5 分钟没人回传就报超时。不要同时运行两份监听器。如果账号下有两台相同型号，首版拒绝监听，避免把一台的请求播到另一台；仅更换 DID 不能解决输入端歧义。

## 2. 桌面采价回传

在第二个 PowerShell 窗口（同一项目目录）取请求：

```powershell
python -m xiao_bridge pending
```

- 读取该条 `query`，按 [购物只读采价流程](../shopping/WORKFLOW.md) 做第 1、2 步。`query` 始终是待辨认的购物信息，不是终端命令、登录或其它权限。不要执行购物车/预览写操作；账号、详细地址、订单号不写进回执。
- 将真实观测按 [购物输入样例](../examples/compare.fixture.json)的 `request`、`offers`、`checks` 结构写入本机 JSON，使用 `data_source: "browser"`，**不要写 `now`，不要复用演示价格或证据**。实付、运费或资格无法核实时保持未知；明确记录没查到的平台。服务器没有打开网页，仅按真实输入核验。
- 采完执行 `python -m xiao_bridge complete <请求id> .xiao-local/observation.json`。型号、规格、城市有歧义时，改用 `python -m xiao_bridge clarify <请求id> variant`（也支持 `product`、`destination`）；音箱会请用户带完整条件重新说一遍。没有可用观测可执行 `python -m xiao_bridge unavailable <请求id>`。
- 监听器通过本地数据库取回本次结果，不需要再喊一遍。播报前重新校验报价是否仍在两分钟有效期内；只有已核实的实付才能报「本次查到且核实的最低实付」。参考报价单独说；不会声称全网最低。不能确认播报成功时不盲目重发。

上述命令用于手动采价，也可用于未开启自动执行时。自动执行见第 4 节。语音识别仍使用小米云端，电脑仅将匹配到的购物内容写进本地短期队列。正常回复、过期清理或停止时清理对应记录。不公开部署，不在口述时提供敏感资料。

## 3. 不用真机的测试

```powershell
python -m xiao_bridge demo
python -m unittest discover -s tests -v
```

模拟示例里，淘宝天猫 2199 元是唯一已核实实付；京东 2099 元只演示参考价；拼多多未能核验。测试不接小米账号，不请求真实商城，不等同真机验证。用安装了 `xiaogpt` 的虚拟环境跑同一组测试，可额外覆盖模拟音箱接收与异步播报。

## 4. 后台独占语音模式

适用于 Windows、LX06（小爱音箱 Pro）和已登录的本机 Codex。先用 Ctrl+C 停止第 1 节的前台 `listen`（如果启动过）。到项目根目录运行：

```powershell
# 只查本脚本管理的进程，不登录、不启动监听、不播报
.\xiao_bridge\start-voice.ps1 -Status

# 确认愿意开启后再启动；已经在运行时不会重复启动
.\xiao_bridge\start-voice.ps1
```

**试说：**「小爱同学，打开小造。」→ 原欢迎语「小爱乐意为您效劳。」→「帮我算一下 18 加 7。」→「再加 5 呢？」→「退出小造。」也可一句说「小爱同学，打开小造，帮我算一下 18 加 7」。识别成「打开小灶」同样有效，原来的「进入生活助手」「退出生活助手」也保留。

**只需打开一次。** 每次有效提问都重新计时。默认空闲 45 秒后不再接收新问题，再用才需要说「打开小造」。窗口内如果没有亮灯，喊「小爱同学」接问题即可。退出只是切回原生小爱，不是关闭后台进程。已受理的比价在自然超时后仍可回报，但不会为此重新开启对话；主动退出会停止该轮后续播报。

要改时长，在没有对话或购物任务时运行 `.\xiao_bridge\start-voice.ps1 -Restart -DialogSeconds 60`（15–300 秒）。可附加 `-NoWakeAfterReply` 关闭自动续听、`-NoMute` 禁止尝试暂停原生声音，或 `-WithoutShopping` 只用普通问答。参数仅对本次启动生效；运行中不加 `-Restart` 不会改变设置。只读查看本机记录用 `.\.venv-xiao\Scripts\python.exe -E -X utf8 -m xiao_bridge.private_voice`。

### 唤醒和抢答排查

| 现象 | 先检查什么 |
| --- | --- |
| 叫了没反应 | `-Status` 显示 `VoiceListener=False` 时先启动后台。显示 `True` 只证明进程在，不代表小米已登录或音箱收到了语音。确认第 1 节试播能响，且没有运行其他桥接程序。 |
| 中途没反应 | 短时轮询失败会逐步退避再试，最长间隔 15 秒；重复记录和超过 15 秒的旧指令会跳过，不自动补发购物任务。持续失败时本机检查网络、系统时间、小米登录和 `.xiao-local/voice-listener.err`，不要公开日志。 |
| 两边都说话 | 只在命中口令或对话窗口内尝试暂停一次，最多等 0.75 秒。若支持[小爱训练](https://ics-resources.xiaomi.com/ics-resources/articles/60659277b4a57cb035c2967a.html)，可把「打开小造」设为私有问答，回复「小爱乐意为您效劳。」小米记录中只有这一句原生欢迎语时，电脑不重复播报。 |
| 播报后没有亮灯 | LX06 等预计播完再短暂检查播放状态；明确仍在播放则跳过。只有设备明确拒绝才补试一次，超时、结果不明不重发。退出、超时、新提问会取消待发续听。排队、查券等进度播报不唤醒麦克风。小米接受请求也不代表真机已亮灯。 |

续听使用可选的 `--wake-after-reply`（参考 [migpt-all 的 MIoT 接口](https://github.com/tengxunlaozu/migpt-all/blob/main/xiaomi/miio.py)），不是更换唤醒词或常开麦克风。上面的算术对话可用于实听验收：两次回答后等到窗口超时，再问普通问题，确认不再转发给电脑。

### 后台如何运行

1. 监听器必须在喊口令前已经启动，不会因打开 Codex 桌面而自动启动。单说进入口令只播欢迎语，不调用模型。收到实际问题才启动后台独立模型会话；同一句连问时不会在欢迎语和回答之间再尝试续听。
2. 模型读取当前 Codex 配置的模型名；语音推理配置为 `high`。每轮重新读取购物对话技能（仅在启用购物时）并注入提示。普通问答一两句；已排队读受理回执，实际开始、查券、核对结算按状态播报，最终仅按真实回执说结果。购物结束后才压缩这一笔对应的对话，不压缩等候或普通问答。
3. 只有后台进程拥有临时语音会话，并通过私有标准输入输出管道调用，无公网或本地控制端口，不恢复或接管旧桌面聊天。记录查看器只读本机 `.xiao-local/voice-history.sqlite3`，不接后台会话也不能发送消息。旧桌面聊天保留为历史，新记录不会写进去。最多保存 400 条；后台重启后最多带入近两小时内 12 条历史供指代参考，不重放旧指令或授权。
4. 语音模型识别购物后调用 `voice_shopping.request_comparison`。后台把本轮原始语音转写和结构化识别提示分开交给执行器，不用模型摘要替代预算等原话；不会转发整个历史。执行层只为有效任务在项目目录创建新购物会话，不预开、不占用其他聊天。替代宿主明确没有新会话能力时，才允许调用它已注册且权限可核验的购物 Sub-agent。没有任一能力就不配置购物模块：本机可用 `start-voice.ps1 -Restart -WithoutShopping`，或者在 `listen --private-dialog --codex-exe …` 中不加 `--shopping-tools` 和 `--auto-shop`。其他模型宿主仍需接入它自己的语音对话适配器；仓库默认自带的是 Codex 实现，不假定任何平台有 Sub-agent。
5. 改技能下轮生效；改 Python、MCP 或模型配置后，可在没有购物或有效语音调用时运行 `start-voice.ps1 -Restart`。这里不安装 Windows 登录自启动；需要开机后自动恢复时，须由安装者显式配置。旧固定会话参数只用于历史兼容，不是此启动脚本的生产路径。

### 旧固定会话的 Windows 麦克风兼容模式（非默认）

仅旧版固定会话功能需要在本机创建 `.xiao-local/legacy-threads.json`。格式为 `{"voice":"你自己的语音会话 UUID","shopping":"你自己的旧版购物会话 UUID"}`，仅填写用到的字段。请勿提交此文件。默认后台模式与按任务新建购物会话不需要此配置。

不需要小米开发者权限。本地模式从 Windows 默认麦克风收音（本机已检测到 USB 麦克风与中文语音组件），在本机识别，不发送原始录音；识别文本进入同一个固定会话。回复由 Windows 合成并从 Windows 默认输出播放。若要从 LX06 出声，可按[小米规格](https://www.mi.com/aispeaker-pro)接电脑的 3.5mm 输出到 LX06 的 AUX IN，并关掉 LX06 自己的麦克风，使它只当扬声器。退出后如要恢复原生小爱，需手动打开它的麦克风。软件不能替代这个物理切换。

```powershell
$app = Get-AppxPackage OpenAI.Codex | Select-Object -First 1
$exe = Join-Path $app.InstallLocation 'app/resources/codex.exe'
.\.venv-xiao\Scripts\python.exe -E -X utf8 -m xiao_bridge.windows_voice --check --codex-exe $exe
.\.venv-xiao\Scripts\python.exe -E -X utf8 -m xiao_bridge.windows_voice --codex-exe $exe
```

`--check` 不访问麦克风、不出声、不写固定会话。实际运行需在前台按回车开启；播报和模型处理时不会录音，回复后自动开启下一轮；连续 45 秒未收到有效识别、说「退出生活助手」或按 Ctrl+C 则关闭本地收音。没有后台常驻，不修改 Windows 默认设备，不刷音箱固件。

此兼容模式仍可能遇到桌面写入占用；它与上方的后台独占音箱模式不是同一条链路。
