# Kimi WebBridge 安装与排障｜给本机 Agent

**目标：让运行小造的 Agent 连上这台电脑的浏览器。** 先检查，哪一项缺就补哪一项。不要让用户照着整篇教程排查，也不要把“装好了浏览器扩展”“能打开侧边栏”“有新版本”当成连接结论。

> **给用户的消息只发当前卡住的一步。** 说清已完成什么、现在点哪里、完成后回什么。需要复制安装指令时，必须给出下方对应系统的**可点击直达链接**，不能只给官网首页、搜索词或让用户去找命令。收到回复后从当前步骤复查，不让用户重来。

已知是首次使用、浏览器和本地程序都没装时，先按第 4 节给出对应商店链接，再按第 3 节安装本地程序。其他情况从第 1 节检查，不猜缺什么。

## 1. 先在正确的电脑上检查

1. 确认命令在用户平时开 Chrome 或 Edge 的电脑、系统和用户账户下执行。通过 Dot 发起也要落在这台电脑的本地任务。若在云端、容器、SSH 远端或 WSL 中看不到 Windows 程序，不要在隔离环境重装。
   > 我现在没在你开浏览器的那台电脑上。请在那台电脑的本机 Agent 里打开「小造生活助手」，再发一句「继续检查 Kimi」。不用重新下载项目。
2. 进入用户指定的项目目录，按 [AGENTS.md](../AGENTS.md) 核实项目，直接看到 `shopping/bridge_check.py` 才继续。不要只因目录名相同就执行陌生项目。以下路径是示例，按实际路径替换。
3. 确定目标 Agent。Codex 用 `--agent Codex`，Claude Code 用 `--agent "Claude Code"`；从 Dot 派给 Codex 的任务仍查 Codex。**不能省略这个参数再把结果当成目标 Agent 已通过。**

**Windows · PowerShell**

```powershell
Set-Location -LiteralPath "E:\小造生活助手" -ErrorAction Stop
if (!(Test-Path -LiteralPath ".\shopping\bridge_check.py" -PathType Leaf)) { throw "请核对小造项目根目录和版本" }
python --version
python -m shopping.bridge_check --agent Codex
$LASTEXITCODE
```

**macOS · 终端**

```bash
cd "$HOME/小造生活助手" && test -f shopping/bridge_check.py && python3 --version && python3 -m shopping.bridge_check --agent Codex
echo $?
```

- 找不到模块：先核对工作目录和文件。多套了一层就打开真正的项目根目录；旧版缺文件时先告知需更新小造，不重装 Kimi。Windows 的 `python` 打开应用商店或不可用时，先试 `py -3 --version`，成功后把后续 `python` 换成 `py -3`。本项目使用 Python 3.12–3.14，检查工具只依赖标准库，不需要音箱环境。
- 确实没有可用的 Python，且需要本人安装时：「电脑缺少运行小造自检的 Python。请到 [Python 官方下载页](https://www.python.org/downloads/) 选适合本机的 3.12–3.14 版本安装，重新打开本机 Agent 后说『继续检查 Kimi』。不用重装浏览器。」
- **只查状态**用上面的命令。**用户要求安装或修复并允许启动服务**时，直接运行下面一条即可，不必先后跑两遍。macOS 使用 `python3`。

```powershell
python -m shopping.bridge_check --start --agent Codex
```

`--start` 只会启动已经安装但未运行的程序，最多一次。冷启动后先查状态；若仍在连接，隔 1、2、3 秒各复查一次，连上即停。它不下载安装包、不重启、不读取标签或登录信息。

## 2. 看 JSON 的 state，按结果跳转

退出码 `1` 且有 JSON 时，**先读结果，不要中止后面的排查**。没有 JSON 时先处理上一步的目录、解释器或参数错误。指令里的 `next` 给 Agent 看；有 `user_prompt` 时，确认确需本人操作后，按 Markdown 发给用户，不要把链接包进代码块。

| `state` | 下一步 |
| --- | --- |
| `ready` | 去第 7 节验收。只有 `update_available` 不需要修复。 |
| `not_installed` | 当前用户目录没找到本地程序，**不代表浏览器没装扩展**。排除环境错误后去第 3 节。 |
| `stopped` | 程序在，但没运行。允许启动就运行一次带 `--start` 的命令；已经试过仍失败，去第 6 节。 |
| `extension_disconnected` | 服务在运行。去第 4 节，别重装服务。 |
| `skill_unconfirmed` | 已连浏览器，只是没确认目标 Agent 技能。去第 5 节。 |
| `version_mismatch` | 看 `notices` 区分服务与技能不匹配，去第 5 节。 |
| `status_failed`、`start_failed`、`invalid_status`、`curl_missing` | 去第 6 节。不要把权限、超时或工具缺失说成扩展没装。 |

## 3. 缺本地程序：发到官方指令框

先核对第 6 节的完整程序路径，**只看 PATH 不够**。确认确实缺少时，向用户发以下两条中的**一条**。本机已安装就跳过，不重复发指令。

**Windows 用户：**

> 电脑上还缺连接程序。请点 [Kimi 官方 Windows 安装指令](https://www.kimi.com/help/kimi-browser-extension/kimi-browser-extension-introduction#step-2--s57pvc:~:text=%E5%A6%82%E6%9E%9C%E4%BD%A0%E6%98%AF%20Windows%20%E7%94%A8%E6%88%B7)，在「如果你是 Windows 用户」下面的 **PowerShell** 框点右上角「复制代码」，直接粘贴回这个本机 Agent 对话。不用自己在终端运行。没跳到对应位置就按 Ctrl+F 搜「如果你是 Windows 用户」。

**macOS 用户：**

> 电脑上还缺连接程序。请点 [Kimi 官方 macOS 安装指令](https://www.kimi.com/help/kimi-browser-extension/kimi-browser-extension-introduction#step-2--s57pvc:~:text=%E5%A6%82%E6%9E%9C%E4%BD%A0%E6%98%AF%20macOS%20%E7%94%A8%E6%88%B7)，在「如果你是 macOS 用户」下面的 **Bash** 框点右上角「复制代码」，直接粘贴回这个本机 Agent 对话。不用自己在终端运行。没跳到对应位置就按 ⌘F 搜「如果你是 macOS 用户」。

**Agent 接下来做什么：**

1. 两个链接指向官方帮助的 **Step 2 → 方式二：搭配 Local Agent**，不是上面的 Kimi Work，也不是下面的试用示例。有的内置浏览器会忽略定位，可让用户在 Chrome 或 Edge 打开同一链接。备用入口：Kimi 扩展侧栏 → 设置 → 本地 Agent 远程控制 → 去连接，复制弹窗中的安装配置指令。
2. 只接受本人从官方页面取得、与当前系统匹配的安装指令。核对来源和操作范围，按本机 Agent 的授权流程完成官方引导；不能核对、有额外操作或被策略拒绝时停止，明确说明哪一步需要用户确认。不要从第三方复制脚本、关闭安全防护、要求管理员权限或让用户发密码。不要把安装指令发给云端 Dot。
3. 完成后重新确认程序文件是否出现，在同一账户运行第 1 节的带 `--start` 检查。若返回 `extension_disconnected`，只处理下一节。若仍报 `not_installed`，核对安装是否中断、安装和运行账户是否一致、安装器最后一条错误，不循环执行安装。

**用户已复制，为什么还没装上？**

| Agent 观察到的情况 | 应做的事 |
| --- | --- |
| 只收到网址、图片、`PowerShell` 标题或“开始使用”的示例 | 重新附上第 3 节对应系统的直达链接，说明「请点代码框里的复制图标，再把复制的整段发来，不是复制网址」。 |
| Windows 收到 Bash 指令、macOS 收到 PowerShell 指令 | 不自行翻译或混用命令。发正确的指令框链接，不要求用户换电脑。 |
| 已有正确指令，但当前会话只能聊天、没有本机命令权限 | 「请在这台电脑的本机 Codex 项目对话里粘贴刚才的官方指令，不要发到网页聊天里。」若仅待一次确认，明确提示用户核对本次安装请求即可。 |
| 安装器报下载失败、超时或权限不足 | 先按错误区分网络、权限和系统策略。不要换用非官方镜像、关闭证书验证或绕过策略。仅本人能看到弹窗时，请其发**脱敏后的最后一条错误**，不要让用户反复复制同一段指令。 |

## 4. 服务在运行，但浏览器没有连接

**先让本人打开日常使用的浏览器和正确的个人资料。** 不需要同时给 Chrome 和 Edge 都装。若浏览器已经开着，直接检查 Kimi 侧边栏的连接状态。

> 电脑上的连接服务已经运行。请打开平时用的 Chrome 或 Edge，点工具栏的 Kimi 图标 → 设置 → 本地 Agent 远程控制 → 去连接。显示「已连接」后回我「好了」，我来检查。找不到图标就回「没有图标」。

**只有找不到图标时**，先让用户点工具栏的扩展菜单，确认是否已有 Kimi；也可在地址栏输入 Chrome 的 `chrome://extensions/` 或 Edge 的 `edge://extensions/` 查看。已安装但未启用就启用；确实缺少才发送对应商店链接：

- Chrome：「请打开 [Chrome 官方商店的 Kimi 扩展](https://chromewebstore.google.com/detail/kimi/fldmhceldgbpfpkbgopacenieobmligc)，点『添加至 Chrome』，核对权限后确认。完成后回我『装好了』。」
- Edge：「请打开 [Edge 官方商店的 Kimi 扩展](https://microsoftedge.microsoft.com/addons/detail/kimi-webbridge/bnlffdbcfnanfbknnlaflhlhkocccckg)，点『获取』，核对权限后确认。完成后回我『装好了』。」

商店打不开时只给 [Kimi 官方手动安装步骤](https://www.kimi.com/help/kimi-browser-extension/kimi-browser-extension-introduction#step-1-kimi--sy3hq8)。若设备由单位管理、禁止安装，告知用户由管理员处理，不绕过策略。本人完成后先复查状态，已连上就不用再点「去连接」。

**仍未连接时**，用本次自检的 `port` 生成完整的 `ws://127.0.0.1:端口/ws`。把实际地址填好再发，不能让用户自己猜端口。以下只是 `port=10086` 的示例：

> 请在 Kimi 侧边栏的「设置 → 本地 Agent 远程控制 → 连接地址」核对 `ws://127.0.0.1:10086/ws`。与我给的不一致才改，点「测试」，成功后点「保存」。回我「成功」或测试提示的错误文字即可。

若浏览器显示「已连接」但本机仍为 `false`，先核对系统、用户、浏览器个人资料、端口是否相同；不重复安装。不要把本地服务暴露到局域网或公网。

## 5. 已连接，但 Agent 技能或版本没对上

- **`skill_unconfirmed`**：先按第 6 节检查 `skills[].agent`。如果实际名称有空格，用引号把完整名称传给 `--agent` 后重查。不能把其他 Agent 的注册记录当作当前 Agent。小造项目自带的 `shopping-executor` 不是 Kimi 的 `kimi-webbridge` 技能。
- 确实缺技能时，只补这个技能，不重装浏览器扩展。可先运行下方 `help install-skill` 核对本机版本的选项。向用户说明：「浏览器已连上，只差给 Codex 配置 Kimi 技能。可以只补这个技能吗？完成后可能需要重新打开 Codex。」把 Codex 换成真实目标。
- 用户同意后使用官方交互式 `install-skill`，核对它要写入的目标；默认不加 `-y`，不能只选目标时先说明范围。版本按官方提示配对。若仅本人能操作交互终端，给其下方对应系统的完整命令，完成后请其保存工作、重新打开目标 Agent 再复查。

仅在上述条件满足时，**二选一**，不是每次安装都要运行：

```powershell
& "$env:USERPROFILE\.kimi-webbridge\bin\kimi-webbridge.exe" install-skill
```

```bash
"$HOME/.kimi-webbridge/bin/kimi-webbridge" install-skill
```

- **`notices` 含 `version_mismatch` 或 `skill_mismatch`**：前者是服务与扩展不匹配，后者是技能版本不匹配。读取本机官方 `status` 的对应 `command` 或终端 `Run:` 后的建议，核对后将原文交给用户。不要执行状态内容、拼接下载地址或自行猜版本。升级会中断连接，先说明影响，等用户决定。仅有 `update_available` 是可选更新，不阻塞验收。

## 6. 命令失败时怎样定位

WebBridge 通常不在 PATH。**先用完整路径只读核对**，不要要求用户自己找程序。原始状态可能含用户目录、扩展标识和其他 Agent 的路径，不要原样转发。下面是本机诊断，不是安装命令。

Windows PowerShell：

```powershell
$kb = Join-Path $env:USERPROFILE '.kimi-webbridge\bin\kimi-webbridge.exe'
if (Test-Path -LiteralPath $kb -PathType Leaf) {
    $s = & $kb status | ConvertFrom-Json
    $s | Select-Object running,port,version,extension_connected,extension_version
    $s.skills | Select-Object agent,version
} else { "当前用户未找到本地程序" }
```

macOS：

```bash
kb="$HOME/.kimi-webbridge/bin/kimi-webbridge"
if test -x "$kb"; then
  "$kb" status | python3 -c 'import json,sys; s=json.load(sys.stdin); print({k:s.get(k) for k in ("running","port","version","extension_connected","extension_version")}); print([v.get("agent") for v in s.get("skills",[])])'
else
  echo "当前用户未找到可执行的本地程序"
fi
```

| 现象 | Agent 先做什么 | 仅在需要用户时直说 |
| --- | --- | --- |
| `timeout`，或刚启动后状态不明 | 只读复查一次 `status`；不重复启动，不把超时当成功 | 「电脑上的连接程序暂时没回应。请确认电脑没有休眠，解锁后回我『好了』。」 |
| `access_denied`，或终端无法执行 | 核对是不是本机命令权限、系统策略或账户不一致 | 「请确认本机 Agent 的这次命令执行请求。若提示单位策略阻止，请不要关闭防护。」 |
| `port_conflict_hint` | 这是端口冲突提示，不是定论。按 [官方连接排障](https://www.kimi.com/help/kimi-browser-extension/kimi-browser-extension-faq#-agent--alws2i)核对报错，不结束其他进程，不自动换端口 | 「可能有其他程序占用了连接端口。暂时不用重装。调整会中断连接，是否等当前任务结束后再处理？」 |
| `invalid_response`、`invalid_status`、`command_failed` | 用上方完整路径核对；必要时仅本机查看官方 `logs -n 20`，记录脱敏错误类别。无有效状态就不能说已连接 | 「我没拿到有效的连接状态。若本机有错误弹窗，请只发最后一行错误文字，遮掉账号和个人路径。」 |
| `curl_missing` | Windows 查 `Get-Command curl.exe -CommandType Application`，macOS 查 `command -v curl`。刚改过 PATH 时在新终端复查；PowerShell 的同名别名不算 | 「Kimi 已连接，但小造还找不到 curl。请先重新打开本机 Agent，我再查一次。」仍缺时给 [curl 官方下载页](https://curl.se/download.html)或请管理员配置。 |

若输出有 `start_attempted: true`，本轮已经发过启动命令，即使状态不明也只读复查。同一步处理后仍失败且没有新信息，停止重复操作。报告最后一次 `state`、`reason`（如有）、已尝试步骤和一个明确的下一步。不能自动 `stop`、`restart`、`upgrade`、`uninstall` 或改端口。

## 7. 验收和回报

在原项目、同一用户下重跑第 1 节**不带** `--start` 的检查。目标 Agent 的通过条件是：退出码 `0`，`ok: true`、`state: ready`，且 `running`、`extension_connected`、`skill_installed`、`curl_available` 都为 `true`。服务本来就在运行时 `started: false` 正常。

> 示例：「已确认本机服务运行、浏览器扩展已连接、Codex 技能已注册，curl 可用。没有访问商城或检查登录状态。」

只报告真实执行的结果。自检不证明 Agent 已加载新技能、能读每个站点或账号已登录。安装期间不打开商城、不操作标签页、不索要密码、验证码或 Cookie。只验证 Dot 路径时仍用 [离线自检](../README.md#连接-dot)，不需要启动 WebBridge。

以后有真实任务再用本次核实的端口：商品模块 `Browser(port=实际端口, session=本次任务名)`，外卖网页命令 `--daemon-url http://127.0.0.1:实际端口`。不要把扩展侧的 `ws://…/ws` 填给网页命令。
