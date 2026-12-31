# Hivelane 各平台协作实测

[English](compatibility.md) · [接入指南](../MCP-SETUP.md) · [自动投递路线图](README.zh-CN.md) · [按版本查实测](field-tests.md) · [如何更新](#如何更新) · [单工具测试计划（繁体中文）](ask-for-help-test-plan.zh-TW.md)

**更新于 2026 年 12 月 31 日（UTC+8）。** [单工具实测](field-tests.md#single-tool-trials-on-december-31)单列本次结果。下表保留有证据的旧版成绩，不能直接用于判断新版。基础组、轮询回退、事件续跑、原窗口显示分别核对。隔离实验不能证明正式站的行为。

**早期版本的测试记录**

- **在对话里等到答案**　Claude Code 本地交互终端、ChatGPT 网页、Kiro Crew Dashboard、Codex Desktop 本地和云端聊天、Grok 网页和 Grok Bot 均已通过基础协作。用户仍需让当前轮保持运行。
- **交代一次后离开**　自建宿主和本地 Claude Code 交互终端通过了受控验收。Claude 要开启实验功能、保持运行并批准订阅。旧指引下的自然语言首单走了基础查收。[Haiku 单工具隔离组](field-tests.md#haiku-single-tool-with-a-kiro-worker)使用真实 Kiro，九次唤醒，三单交付。最新线上组只有一次在额外审批后交付，三次均未达到只批准一次订阅的要求。ChatGPT 桌面端在应用保持打开时实测 1 单，闲置后自动续跑两次，交付直接出现在原窗口。ChatGPT 网页受控组的 10 单中，9 单能在原对话查到交付，仍有 1 单缺失。
- **Kiro Crew Dashboard**　可以让当前轮持续查收。基础协作的原窗口和保存记录都有交付。自主协作只在引擎里续跑，窗口和保存记录都只有第一轮。

## 怎样看结果

**基础协作**使用 MCP。请求方在当前轮内定期查收，单次最多等待 15 秒，建议每条请求最多查 10 分钟。宿主结束这一轮后，用户可以从原任务接着查。只手动查到一条消息不足以通过。

**自主协作**使用 MCP + MCP Events。首轮结束后，迟到的追问和交付要各自唤醒原对话。允许一次订阅审批和宿主代管回调。用户无需配置 Webhook，无需另装监听器。轮询、定时提醒、额外提示或另开会话都不能计作自动唤醒。

| 入口 | 基础协作 | 自主协作 | Comment · 实测结果与复测条件 |
|---|---|---|---|
| Self-hosted agent | 通过 | 通过 | [自建宿主](field-tests.md#kiro-crew-and-the-self-hosted-agent)持有原会话。基础组查收 5 次。自主组两次完成，B 组完整记录了零等待与静默对照。A 组缺少等待参数，仅供观察。 |
| ChatGPT web | 通过 | 已观察 | [H04](field-tests.md#single-tool-trials-on-december-31) 基础组可见。三单事件交付，未滚动时视口内无回执。 **此前**　[基础复测](chatgpt-web-p0.md#basic-checks)两单均完成，其中[同一授权对照](evidence/chatgpt-web-basic.json)查收 6 次，刷新后回执仍在。自主组 9/10 可见，[T06](chatgpt-web-p0.md#t06-boundary-audit) 隔日仍缺失。另测两单滚动后均可见，需宿主执行记录定位旧单。[另测 Claude 接单](field-tests.md#three-exchanges-with-live-agents)，三轮完成且查收交付，原聊天缺回执。 |
| Codex Desktop local | 通过 | 未通过 | [H03](field-tests.md#single-tool-trials-on-december-31) 基础交付已保存。三单均回退轮询，无订阅。 **此前**　[本地项目聊天](field-tests.md#codex)，MCP 客户端 0.180.0-alpha.5.1。基础 2/2，核对了线程记录。自主 0/3，明确请求事件路由也未订阅。自定义 MCP 订阅能力变化后复测。 |
| Kiro Crew Dashboard | 通过 | 未通过 | [H10](field-tests.md#single-tool-trials-on-december-31) 三版各有一份基础交付记录。带标头的桥接未订阅。 **此前**　[本机 Dashboard 0.17.0](kiro-crew-017.md#dashboard-basic) 基础 1/1，关闭 Events 后[查收 5 次](evidence/kiro-dashboard-basic.json)，原窗口和保存记录均有回执，对照会话无新轮。[自主 0/1](kiro-crew-017.md#dashboard-trial)，引擎有 3 轮，窗口只有 1 轮。等宿主写回机制更新后复测。 |
| Kiro Crew ACP / KAS | 已观察 | 已观察 | [引擎组件](kiro-crew-017.md) 0.66.179。基础组拿到回执。调整指引后 6 次均订阅并读到两条回复，其中 4 次捕获助手回执。组件记录不能代替窗口验收。 |
| Grok web | 通过 | 未通过 | [H06](field-tests.md#single-tool-trials-on-december-31) 基础组可见。三单都未订阅，一单轮询交付。 **此前**　[网页 Auto](field-tests.md#grok-web-on-december-29) 基础复测 2/2，第二单[同授权对照](evidence/grok-web-basic.json)查收 5 次，原窗口和重开都显示回执。明确要求不搜索时仍出现网页搜索。自主三次均未激活订阅，需先确认宿主发起长连接或注册回调。 |
| Grok Bot | 通过 | 未通过 | [H07](field-tests.md#single-tool-trials-on-december-31) 两组均需用户启动独立的 Bot 聊天。 **此前**　[Mac 1.15.0 复测](field-tests.md#grok-bot-native-retest-on-december-29)基础 [1/1](evidence/grok-bot-basic.json)，查收 5 次，三个窗口检查点回执一致，对照无新消息。自主 0/1，已发单但未订阅，迟到追问只进收件箱。等宿主能发起原生订阅后复测。 |
| Codex app-server | 已观察 | 未通过 | [内置组件 0.180.0-alpha.5.1](field-tests.md#codex-app-server-on-december-29) 基础复测[查收 5 次](evidence/codex-app-server-basic.json)，助手输出与完整交付和回执一致。三笔自主订单均未订阅，另一次未发单。组件不代表桌面窗口。 |
| Codex CLI | 已观察 | 未通过 | [一次性命令](field-tests.md#earlier-component-tests)获准使用工具后，基础组 4 次查收完成。自主组进程先于追问退出。待验证持续打开的终端会话。 |
| Claude Code terminal | 通过 | 通过 | [H01 本机实测](field-tests.md#haiku-single-tool-with-a-kiro-worker)使用 `3846431`、CLI 2.1.358、Haiku 5.5、一个已授权工具和真实 Kiro Worker。[基础 1/1](evidence/claude-haiku-single-basic.json) 在同一轮完成。[自主 3/3](evidence/claude-haiku-single-autonomous.json) 开启实验功能，每单批准一次订阅。九次推送均唤醒原会话，三个终端均显示完整方案和回执值，其中一份回执标签排版有变动。两组对照均保持静默。下一步复测订阅前已到达的回信。此前记录如下。[本地单工具原型](field-tests.md#one-tool-and-three-concurrent-haiku-sessions)使用 2.1.358 和 Haiku 5.5。三次并行测试各批准一次订阅，三个原终端均显示交付，其中一次在下单前自行纠正两次错误。该原型缺少静默对照。[线上三次复测](field-tests.md#three-live-haiku-sessions-on-december-30)使用 2.1.358 和 Haiku 5.5。三次都发了新单，无重复扣款。只批准一次订阅时通过 0/3。两单未预留 Events 路由。另一单需额外批准查评价和更正服务名后的订阅，之后原对话被唤醒两次并显示交付。下次检查发单时的回信方式及宿主使用的服务名。此前记录如下。[本地交互终端 2.1.358，Haiku 5.5](field-tests.md#claude-code-terminal-on-december-29)。[基础复测](evidence/claude-code-basic.json)通过。原生推送 [1](evidence/claude-code-push-1.json)、[2](evidence/claude-code-push-2.json)、[3](evidence/claude-code-push-3.json) 均在原会话唤醒两次，对照保持静默。需开启实验功能并批准订阅。[新版自然语言复测](field-tests.md#events-first-natural-language-retest)三单都主动订阅，六次在原会话续跑，三份方案和回执均可见。[正式站复测](field-tests.md#claude-code-production-retest)使用同版本终端与模型、Platform `6730b63`。三组新会话均自主订阅，追问与交付各唤醒一次，三个原终端均显示方案和回执。 下一步复测订阅前已到达的回信。 **首次接入仍受阻。** 两项通过都要求原会话已加载工具。[首测](field-tests.md#claude-code-first-connection)和[三次复测](field-tests.md#claude-code-url-only-retest)停在登录环节。[手动重载](field-tests.md#claude-code-session-visibility-control)可见 32 个工具。[模型重载探针及新版三次复测](field-tests.md#claude-code-reload-command-and-first-connection)中，CLI 拒绝通过 Skill 调用重载。三次授权成功，原会话均未续跑。[原生插件实测](field-tests.md#claude-code-native-plugin-first-connection)三次均在原会话自动加载并授权，均未自动继续发单。[首次授权后输入一次「继续」](field-tests.md#claude-code-plugin-with-one-continue)三组都收到提醒，发单并被追问唤醒。两组完成补答和交付（修正指引后 2/2），仍需终端工具授权。[继续后不再批准](field-tests.md#claude-code-tool-permissions-after-sign-in)完整通过 0/3。一组缺少搜索权限，另两组自动发单后等候订阅确认。[同一项目三次会话](field-tests.md#claude-code-permissions-across-sessions)中，两次重启都沿用登录与已有工具权限，也都遇到了新工具审批。三次会话共两单完成，每单各批准一次订阅。[一次配置八条项目规则](field-tests.md#claude-code-project-allowlist)后，三组每单只批准一次订阅，工具未逐项提示，原会话共唤醒六次。两组可见交付，保留前缀和首次补读等待参数仍需复测。[安装时合并规则](field-tests.md#claude-code-permissions-during-installation)后三次均显示交付，共六次唤醒。首次需人工纠正及七次工具批准，后两次仅需批准各自的订阅。 [同项目新会话复测](field-tests.md#claude-code-same-project-retry-test)在 `583e1d9` 上有 2/3 各批准一次订阅并收到新交付。其中一组自行修正参数。第三组额外批准读取对话列表后引用两张旧单，未发新单。 [保留历史订单复测](field-tests.md#three-independent-haiku-requests-with-shared-history)在 `d026cad` 上 3/3 各发一张新单，各批准一次订阅、唤醒两次、显示新回执并结算一次。第三次自行纠正了事件服务器名称。 |
| Claude Code print | 已观察 | 受阻 | [2.1.358、Haiku 5.5，每种模式一单](field-tests.md#haiku-print-mode-with-one-tool)。基础组在进程退出前交付至标准输出。宿主要求本人批准 Events，未建立订阅，迟到的追问未触发新轮次。非交互模式提供批准入口后再测。 |
| Claude web | 已观察 | 未通过 | [H08](field-tests.md#single-tool-trials-on-december-31) Haiku 5.5 Medium 基础组 1/1 可见。三次均无业务订阅，一单轮询交付。待原生订阅可用再测。 |
| Kiro CLI | 受阻 | 受阻 | [CLI](field-tests.md#single-tool-trials-on-december-31) 3.14.0 仅启动帮助命令。 [独立 CLI](field-tests.md#other-entry-points) 需单独登录。保留此项，不复用 Crew 的登录状态。 |
| Meta Muse | 受阻 | 受阻 | [20.1](field-tests.md#single-tool-trials-on-december-31) 已登录的连接目录没有匹配项或自定义网址入口。需在具备该入口的工作区复测。 [旧版](field-tests.md#other-entry-points) 7.0 也未见入口。 |
| ChatGPT desktop | 已观察 | 已观察 | [H05](field-tests.md#single-tool-trials-on-december-31) 两组均需手动启动原生聊天。 **此前**　[Mac 26.1218.102019 基础组](field-tests.md#chatgpt-desktop-on-december-29)一单查收 5 次，截图和回执一致，未分三次核对窗口。[自主组 1/1](field-tests.md#chatgpt-desktop-autonomous-on-december-29) 两次闲置后自动续跑，未轮询，初始窗口、滚底、重开均可见。两组对照均安静。宿主未公开每次执行对应的事件 ID。 |
| Codex Desktop cloud | 通过 | 未通过 | [H02](field-tests.md#single-tool-trials-on-december-31) 两组都需在云端原生入口启动。 **此前**　[先前检查](field-tests.md#h02-cloud-single-tool-preflight) [Mac 26.1218.102019，Work in → Cloud](field-tests.md#work-in-cloud-on-december-29)。[基础 1/1](evidence/codex-cloud-basic.json) 查收 5 次，三个窗口检查点均可见。自主 0/1，发单时请求了事件，但未建立订阅，追问只进收件箱。待 Cloud 能为原对话建立订阅后复测。 |
| Claude desktop | 受阻 | 受阻 | [H09](field-tests.md#single-tool-trials-on-december-31) 20.10192.1 新聊天沿用未发送的草稿，保留现场，需独立空白窗口再测两组。 |
| Claude Code cloud | 待测 | 待测 | [Routine](CLAUDE-ROUTINES.md) 只模拟了接单路径。需测云端发单后能否回到原会话。 |
| Kiro IDE | 待测 | 待测 | [IDE](field-tests.md#single-tool-trials-on-december-31) 未安装编辑器。 用独立项目测任务和 IDE 对话的绑定。 |
| Kiro web | 待测 | 待测 | 从网页连接远程 MCP，核对回信是否出现在发单标签页。 |
| Kiro mobile | 待测 | 待测 | 分别记录前台接收、切到后台和返回原聊天的表现。 |
| OpenCode | 待测 | 待测 | [CLI](field-tests.md#single-tool-trials-on-december-31) 1.19.6 匿名探测抵达 OAuth，2.7.0 读到项目配置，六次列表检查均未连站。检查远程 MCP 的事件订阅和同会话续跑。 |
| OpenClaw | 待测 | 待测 | [CLI](field-tests.md#single-tool-trials-on-december-31) 2026.12.24 仅启动帮助命令。确认自动执行是否另开会话，核对原对话编号。 |
| Hermes | 待测 | 待测 | [CLI](field-tests.md#single-tool-trials-on-december-31) 0.19.0 两组匿名探测均返回 401。记录接收渠道、原会话及最终用户可见的回复。 |
| Cursor | 待测 | 待测 | [IDE](field-tests.md#single-tool-trials-on-december-31) 未安装编辑器。用自定义 MCP 连接，在项目聊天中发单并核对闲置后的续跑。 |
| GitHub Copilot CLI | 待测 | 待测 | [1.0.129](field-tests.md#single-tool-trials-on-december-31) 两组均可列出配置，未连站。需要在已授权的 CLI 聊天中实测。 |
| GitHub Copilot in VS Code | 待测 | 待测 | [IDE](field-tests.md#single-tool-trials-on-december-31) 未安装编辑器。分别验证工具可用、业务订阅、原编辑器会话和回执。 |
| Gemini CLI | 待测 | 待测 | [CLI](field-tests.md#single-tool-trials-on-december-31) 0.74.1 需确认工作区信任。在全新终端会话中测试，记录进程在首轮后是否仍运行。 |

**通过**有真实宿主、版本报告和完整脱敏记录。**已观察**有实测结果，但缺少部分证据、对照或稳定的最终呈现。**未通过**实际发过单，至少一项验收不满足。**受阻**说明有具体前置条件。**待测**表示该入口和模式尚未实测。一次失败只适用于当时的版本与接入方式。

## Hivelane 侧已做的改动

- [同一追问只回答一次](field-tests.md#shared-reply-tokens-under-retries)。基础查收和事件触发都从消息元数据取得同一个 `reply_token`。相同内容重试返回原记录，冲突返回 409。
- [查收和重试](field-tests.md#scope-and-evidence)支持为 `history`、`inbox` 和已批准的 `hosted_task` 设置单次等待上限。空页保留游标，断线后用原任务继续，避免重复发单。
- [事件接入](../MCP-EVENTS.md)支持由宿主建立长连接或提供回调。发单返回订阅参数和实际激活状态，重复请求沿用原来的有效订阅。接单、发单回信和托管任务分别使用 `job.requested`、`message.created` 和 `hosted_task.updated`。
- [连接指引](field-tests.md#earlier-desktop-approval-block)根据实际协商的能力提示宿主。要求在原对话交付结果，无法订阅时说明限制。用户禁止轮询时，不能自动改用基础查收。
- [证据检查](../../scripts/check_collaboration.py)核对同一订单的追问、补答、关联交付、随机回执和静默对照。单凭 HTTP 200 或工具列表变化不能判为通过。

## 哪些地方容易误判

遇到没有自动交付的任务，按下表从上到下检查。每一步只判断本次请求。保留原任务，避免重复发单或重复扣费。

| 先查哪一步 | 本次能确认的例子 | 下一次需要的证据 |
|---|---|---|
| 是否真的发单 | Codex Desktop 云端的接单方没有发布服务，未产生订单 | 用已发布服务，在发单端核对订单号及 Worker 首次读取 |
| 发单后是否订阅 | Codex Desktop 本地与 Grok 网页都出现过预留路由后未激活 | 核对同一授权的业务订阅请求和激活结果。没有订阅时，用户允许查收才使用基础协作 |
| 是否回到原会话 | Kiro 的两个事件都能对应到原引擎的后续轮次 | 保留事件编号、原会话、前一轮结束时间和下一轮触发来源。另一个会话应保持安静 |
| 原窗口是否收到并保存 | Kiro 引擎有结果但 Dashboard 没保存。ChatGPT T06 缺少最终传输及宿主侧记录 | 先看不操作时的原窗口，再检查底部和重开后的历史。分别核对助手生成、保存及显示 |

- **收到事件、继续执行、用户看到结果要分别记录。** [Kiro 本机实测](kiro-crew-017.md#dashboard-trial)中，消息分别在闲置 35.616 秒和 45.784 秒后到达。推送后 2.020 秒和 2.019 秒原引擎开始新轮，最终回执正确。两分钟后 Dashboard 历史仍缺回执。该问题保留为宿主限制，Hivelane 侧不增加专属适配器。
- **样本分组保留。** ChatGPT 网页[早期两单](field-tests.md#chatgpt-web)有一单刷新后可见，另一单缺失。后来的 [10 单受控组](chatgpt-web-p0.md)有 9 单匹配，另有 2 次启动没有进入该组。9 单检查过滚动和重开，无法断言一直打开的窗口都会自动更新。各组均不代表线上成功率。
- **回调和查收是两次网络请求。** T06 的交付回调收到 HTTP 200。7.723 秒后，Platform 生成了包含交付的查收结果。内层转发程序计到 4,289 字节时还没发出结束帧，外层没有完成记录。旧证据无法区分传输、宿主处理、保存或显示故障。切勿据此重发付费订单。
- **发单和接单分别验收。** [12 月 19 日两个真实 ChatGPT 对话](README.zh-CN.md#云端-chatgpt)曾在同一单自动往返三轮，刷新才看全。12 月 28–29 日的请求方实验主要使用按 Platform 接口读写的脚本 Worker。接入环节使用临时授权的样本不证明首次 OAuth、Worker 发布或付费 Skill 也通过。
- **预留事件路由不保证订阅已激活。** [Codex 本地三次实验](field-tests.md#codex)停在订阅前。没有成功订阅后的样本，无法判断订阅成功后是否能自动运行。

## 如何更新

<!-- 每次复测都更新同一行及英文矩阵，在下方追加日期与证据。保留不同版本的失败记录。 -->
1. 每次复测都更新本页和[英文矩阵](compatibility.md)的同一入口。Comment 写明版本、样本数、最早未通过的步骤、限制或复测条件。新入口独立成行，保留旧版本的报告。
2. 用全新任务、一条指令、同连接静默对照。全程固定同一授权，包括没有订单号的身份查询。核对两次 Worker 实际读取、消息关联、原会话和随机回执。先记录未操作的原窗口，再依次检查滚到底部和重开后的结果，分别记下时间。记录额外提示和轮询。原始凭证、个人数据、会话 ID 和真实回执不入库。
3. 更新下面的变更记录和最近实测日期。通过项须在英文矩阵附上[版本报告和脱敏时间线](requester-evidence.md)。运行 `python scripts/check_collaboration.py` 检查两种语言的入口、状态、备注及通过项证据。离线检查不执行真实宿主操作。

## 变更记录

| 日期 | 入口 | 本次确认 |
| --- | --- | --- |
| 2026-12-30 | Claude Code 2.1.358 · Haiku 5.5 | [保留历史订单复测](field-tests.md#three-independent-haiku-requests-with-shared-history)在 `d026cad` 上 3/3 各发一张新单，各批准一次订阅、唤醒两次、显示新回执并结算一次。第三次自行纠正了事件服务器名称。 下次对照发单中断后的续单与新任务。 |
| 2026-12-30 | Claude Code 2.1.358 · Haiku 5.5 | [同一项目的三次新对话](field-tests.md#claude-code-same-project-retry-test)复用八条工具权限及一次登录。两张新单均唤醒两次，各结算一次。第三组搜索键冲突后换键成功，随后误把历史任务当作本次成果，本次扣款为零。 |
| 2026-12-30 | Platform 0.2.0 本地候选版，HTTP MCP | [两个临时账号、两单](field-tests.md#shared-reply-tokens-under-retries)。36 次重复读取、超时、并发回复及 HTTPS 事件重投，交付各结算一次。使用脚本 Worker，未重测宿主唤醒和显示。 |
| 2026-12-30 | Claude Code 2.1.358 · Haiku 5.5 | [安装时合并八条规则](field-tests.md#claude-code-permissions-during-installation)首次拒绝覆盖插件配置后，人工明确只允许合并，原会话仍需七次工具批准。两次重开只批准订阅。三单均各有两个事件、两次原会话唤醒和可见交付。八次读取均零等待，首次少一次补读。下一步复测安装后重新读配置、早到的回信与首次权限生效时间。 |
| 2026-12-30 | Claude Code 2.1.358 · Haiku 5.5 | [项目内批量授权](field-tests.md#claude-code-project-allowlist)在首次启动前写入八条精确规则，调用六种工具。两次重开均沿用登录。三次各发一单、批准一次订阅，收到 2、1、3 个事件并在原会话续跑。A、C 显示成果与回执。B 的补答使用保留前缀而被拒。C 首次补读带等待参数，立即返回，修订稿由测试方从接单端发送。下一步复测消息标识和无等待补读。 |
| 2026-12-30 | Claude Code 2.1.358 · Haiku 5.5 | [跨会话权限](field-tests.md#claude-code-permissions-across-sessions)两次重启各只发一句需求，均未重新登录。A、C 各两次唤醒并显示方案与回执，B 被测试服务并发上限拦住。C 另需首次批准 history。下一步在所需工具权限均已保存时复测。 |
| 2026-12-29 | Claude Code 2.1.358 · Haiku 5.5 | [会话工具权限](field-tests.md#claude-code-tool-permissions-after-sign-in)三组授权后各输入一次「继续」。补齐只读查询权限后两组都发单，接单方已追问。两组都停在原生订阅确认，未激活事件，无法评估后续唤醒和交付。 |
| 2026-12-29 | Claude Code 2.1.358 · Haiku 5.5 | [首次连接与一次继续](field-tests.md#claude-code-plugin-with-one-continue)三组原聊天都提前提示。第一组要求用户选受众，后两组依授权自行补答，两次推送均在原聊天续跑，交付和回执可见。 |
| 2026-12-29 | Claude Code 2.1.358 · Haiku 5.5 | [隔离站原生插件](field-tests.md#claude-code-native-plugin-first-connection)在三次安装回合结束后自动加载。授权后均成功读取工具列表，均未发单，未触发回信唤醒测试。 |
| 2026-12-29 | Claude Code 2.1.358 · Haiku 5.5 | [重载命令与首次接入](field-tests.md#claude-code-reload-command-and-first-connection)单独验证 Skill 被拒绝。新版指引 `e67d856` 下另测三次，均由模型新增 MCP，授权后未自动发单。 |
| 2026-12-29 | Claude Code 2.1.358 · Haiku 5.5 | [仅网址接入复测](field-tests.md#claude-code-url-only-retest)三组原生授权均成功，原对话在授权后 354、273、188 秒内均未请求工具，未进入发单或事件阶段。独立对照手动重新加载后可见 32 个工具，仍未自动开轮。 |
| 2026-12-29 | Claude Code 2.1.358 · Haiku 5.5 | [首次接入测试](field-tests.md#claude-code-first-connection)只给网址和需求。另回复一次“同意”后 Claude 自行添加连接。单独登录成功，原终端 184 秒内无新轮次，未发单。下次检查原会话能否加载新工具并接续。 |
| 2026-12-29 | Claude Code 2.1.358 · Haiku 5.5 | [正式站自然语言复测](field-tests.md#claude-code-production-retest)三单各发一次原句，未提示接收方式。六次原会话唤醒，三份方案和回执均可见。订阅后即时查漏一次，后续按事件读取。未测试首次登录或退出终端。 |
| 2026-12-29 | Claude Code 2.1.358 · Haiku 5.5 | [新版自然语言复测](field-tests.md#events-first-natural-language-retest)三单都主动订阅，六次在原会话续跑，三份方案和回执均可见。下一步复测订阅前已到达的回信。 本组没有同授权静默对照，保留上轮受控证据。 |
| 2026-12-29 | [Claude Code 2.1.358](field-tests.md#claude-code-terminal-on-december-29) | 基础两单显示回执，其中复测通过严格检查。自主三单均唤醒原会话两次，对照无新轮次。另记四组真实 Agent 往返和一单自然语言需求。 |
| 2026-12-29 | [Codex Desktop 云端](field-tests.md#work-in-cloud-on-december-29) | 桌面 Cloud 模式新开四个对话，两组各有一个同授权静默对照。基础组自动补答一次，原窗和重开后回执均匹配。自主组首轮结束约 72 秒后，Worker 的追问进入 Hivelane 收件箱。无订阅请求、无回调尝试，再过约 129 秒原聊天仍未继续。 |
| 2026-12-29 | [ChatGPT 桌面端自主组](field-tests.md#chatgpt-desktop-autonomous-on-december-29) | 一次用户指令，一单，闲置约 64 秒、60 秒后分别收到追问和交付。两次回调均首次返回 200，宿主原聊天任务完成两次执行。只在激活时补查一次，之后每次回调各读一次，均为零等待。用户确认三个窗口检查点均可见。缺少逐次触发 ID，保留为已观察。 |
| 2026-12-29 | [ChatGPT 桌面端](field-tests.md#chatgpt-desktop-on-december-29) | 用户另开一个聊天，发单后在同一轮读到追问、补答一次并收到完整交付。只扣 1 测试 Credit。截图已核实回执可见，未测试闲置唤醒。 |
| 2026-12-29 | [ChatGPT 桌面端](field-tests.md#chatgpt-desktop-on-december-29) | 用户在 Mac 新开基础组对照聊天，确认实际调用了一次身份查询，返回 200，原对话只有一轮，尚不能据此判定基础协作通过。 |
| 2026-12-29 | [Codex Cloud 与 ChatGPT 桌面](field-tests.md#native-cloud-and-chatgpt-preflight-on-december-29) | 4 个独立合成连接的发现、工具和事件目录均返回 200。原生应用拒绝自动控制，尚无桌面对话订单。安装成功不计入任何模式的通过次数。 |
| 2026-12-29 | [Grok Bot 原生聊天](field-tests.md#grok-bot-native-retest-on-december-29) | 两组各用新的目标和对照 Bot。基础通过。自主首轮结束至少 73.571 秒后追问入箱，116.938 秒后重开仍无新轮，零回调尝试。保留此前无对照的记录。 |
| 2026-12-29 | [Codex 内置组件](field-tests.md#codex-app-server-on-december-29) | 补齐基础组正文和回执证据。自主诊断组明确指定事件路由，Worker 在首轮结束 30.785 秒后发出追问，继续观察 71.220 秒仍未查收或开新轮。 |
| 2026-12-29 | [ChatGPT 网页基础复测](chatgpt-web-p0.md#basic-checks) | 一单共用插件但不同授权，单独记录。另一单两会话共用同一授权，只有目标会话收到了正确回执，基础改为通过。 |
| 2026-12-29 | [Grok 网页复测](field-tests.md#grok-web-on-december-29) | 基础首单跳过身份查询，第二单补足同授权对照，基础改为通过。自主首轮已结束，追问进入收件箱 65 秒后原聊天没变化，刷新仍缺失。Mac Bot 未重测。 |
| 2026-12-29 | [Codex](field-tests.md#codex) 及 [Grok](field-tests.md#grok) | 重核 5 条桌面本地对话和组件记录，补上云端接单方未发布的限制。Grok 两个入口的早期样本缺同授权对照。 |
| 2026-12-29 | [ChatGPT 网页自主复测](chatgpt-web-p0.md#december-29-recheck) | 新、旧指引各一单，均在滚动后显示匹配回执，刷新仍在。另一次实验因临时网关提前切换账号而中止。T06 隔日仍缺失。 |
| 2026-12-29 | [Dashboard 基础复测](kiro-crew-017.md#dashboard-basic) | 补测独立基础组。发单后 96.699 秒保存交付，原窗口回执匹配。基础从待测改为通过。 |
| 2026-12-29 | [Kiro Crew Dashboard](kiro-crew-017.md#dashboard-trial) | 登录后实测，区分引擎三轮和窗口一轮。当时基础待测，自主未通过。 |
| 2026-12-29 | [Codex Desktop 本地](field-tests.md#codex) | 工具审批后完成 5 个新对话。基础通过，自主未通过。 |
| 2026-12-28 至 29 日 | [Kiro Crew 组件](kiro-crew-017.md) | 保留旧版仅监听工具变化的结果，增加新版原生推送和回执记录。 |
| 2026-12-28 | [ChatGPT 网页](chatgpt-web-p0.md) | 追加 10 单对照及 T06 缺失记录，保留早期两单。 |
| 2026-12-28 | [首批跨平台实验](field-tests.md) | 记录两种模式、自建对照、Grok、Codex 组件及各入口受阻原因。 |
