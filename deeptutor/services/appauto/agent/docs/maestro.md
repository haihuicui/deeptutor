# Maestro 流程脚本的写法（设备会话里能用的部分）

一个流程文件 = 开头的配置 + `---` + 一组命令：

```yaml
appId: chat.huice.shop
name: TC-005 搜索能按名称找到商品
tags: [smoke, products]
---
- launchApp: {clearState: true}
- runFlow: ../subflows/login.yaml
- tapOn: {id: input_search}
- inputText: 数据线
- hideKeyboard
- tapOn: {id: btn_search}
- assertVisible: "USB-C 数据线"
- assertNotVisible: "Kindle 阅读器"
```

开头的配置只能有 `appId`、`name`、`tags`。**不要写 `env:`**——账号密码放到工程的「环境与密钥」里，命令里写 `${名字}`。

## 定位一个控件

| 写法 | 含义 |
|---|---|
| `{id: btn_login}` | 按控件标识（最稳）。界面清单里的 `id=…` |
| `"登录"` 或 `{text: 登录}` | 按界面上的文字（也匹配提示语和无障碍描述）。**是正则，整段匹配**：文字里有 `. ( ) [ ] + * ? ¥ $` 这类符号时，要么换成 `id`，要么写成 `{text: ".*25\\.50.*"}` |
| `{id: btn_add_cart, index: 1}` | 同样的控件有好几个时取第几个（0 起，从上到下、从左到右） |
| `{point: "50%,30%"}` | 坐标。只在没有别的办法时用，入库的脚本里不允许 |

还可以加相对位置来区分：`{text: 加入购物车, below: "蓝牙耳机 Pro"}`、`{id: btn_delete, rightOf: {id: cart_name}}`、`childOf`、`containsChild`。列表内容会变时，这比 `index` 稳。

## 命令

| 命令 | 说明 |
|---|---|
| `- launchApp` / `- launchApp: {clearState: true}` | 启动；`clearState` 先清空应用数据（回到全新安装的状态） |
| `- stopApp` / `- killApp` / `- clearState` | 停止 / 杀进程 / 清数据 |
| `- tapOn: …` / `- longPressOn: …` / `- doubleTapOn: …` | 点 / 长按 / 双击 |
| `- inputText: 文字` | 往有焦点的输入框里输入（先 `tapOn` 那个输入框）。中文可以直接写 |
| `- eraseText: 50` | 删掉输入框里的字（最多这么多个） |
| `- hideKeyboard` | 收起键盘。`inputText` 之后、要点下半屏的控件之前写上 |
| `- pressKey: Enter` | 只能是 Enter、Backspace、Back、Tab |
| `- back` | 返回键 |
| `- swipe: {direction: UP}` / `- scroll` | 滑动 |
| `- scrollUntilVisible: {element: {id: btn_more}, direction: DOWN}` | 一直滑到某个控件出现 |
| `- assertVisible: …` / `- assertNotVisible: …` | 断言。失败 = 这条流程失败 |
| `- extendedWaitUntil: {visible: {id: list_products}, timeout: 10000}` | 等某个控件出现（或 `notVisible`），毫秒 |
| `- waitForAnimationToEnd` | 等界面不再变化 |
| `- copyTextFrom: …` / `- pasteText` | 复制一个控件上的文字 / 粘贴 |
| `- openLink: huiceshop://cart` | 用应用自己的链接直达某页（只限会回到被测应用的链接） |
| `- repeat: {times: 3, commands: [...]}` / `- retry: {maxRetries: 2, commands: [...]}` | 重复 / 重试一组命令 |
| `- runFlow: ../subflows/login.yaml` | 执行一个子流程。带参数：`- runFlow: {file: ../subflows/login.yaml, env: {USER: demo}}`，子流程里写 `${USER}` |
| `- runFlow: {when: {visible: …}, commands: [...]}` | 条件成立才执行这组命令（`visible` / `notVisible`） |

任何命令都可以加 `optional: true`（放在定位方式里，如 `- tapOn: {id: btn_skip, optional: true}`）：找不到也不算失败。它会等满超时才放弃，慢；「可能出现的弹窗」优先用带条件的 `runFlow`。

**设备会话里不能用的**（平台和用户电脑上的助手都会拒绝）：`runScript`、`evalScript`、`${…}` 表达式（只允许 `${大写的变量名}`）、`takeScreenshot`、`startRecording`、`addMedia`、`setLocation`、飞行模式、带 AI 的断言、`onFlowStart` / `onFlowComplete`、针对别的应用的 `appId`、按 Home 键。回归执行（`mobile run`）用的是完整的 Maestro，但为了能在设备会话里跑通验证，入库的脚本只用上表里的命令。

## 常见问题

| 现象 | 原因和处理 |
|---|---|
| `Element not found: Text matching regex: ¥25.50` | 文字是正则，`.` `$` `¥` 没问题但 `( ) + * ? [ ]` 要转义；或者文字其实在另一个控件里。改用 `id`，或 `{text: ".*25\\.50.*"}` |
| 点了没反应、下一步找不到控件 | 键盘挡住了（加 `hideKeyboard`）；或者页面还在加载（加 `extendedWaitUntil` 等目标出现） |
| 断言时有时无 | 内容是延迟出来的。把 `assertVisible` 换成 `extendedWaitUntil: {visible: …, timeout: 8000}` |
| 第一次进首页多一个弹窗，第二次没有 | 用带条件的 `runFlow` 关掉它，放进登录子流程 |
| 逐条执行都通过、整段执行失败 | 时机问题：上一步的结果还没出来。在那一步后面等结果出现 |
| 列表里的 `index` 点错了行 | 列表顺序变了（排序、搜索）。先把列表变成确定的状态（搜索到只剩一条），或用 `below` / 文字定位 |
| 「前台是别的应用」被拦下 | 某一步打开了浏览器、系统设置或回到了桌面。`back` 或 `launchApp` 回来；这种跳转本身如果是需求的一部分，标成手工用例 |
