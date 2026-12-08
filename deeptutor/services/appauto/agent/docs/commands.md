# mobile 工具的命令

看和操作设备（每一步都会带回新的界面清单）：

| 命令 | 作用 |
|---|---|
| `devices` | 有哪些设备、能不能操作 |
| `open [--device ID/序列号/名字] [--app 包名] [--project 工程名]` | 开设备会话并启动 App（不写 --app：靶场应用「但问商城」chat.huice.shop，没装会自动装） |
| `look` | 读当前界面 |
| `tap id=btn_login` / `tap text=登录` / `tap id=btn_add_cart index=1` / `tap … --long` | 点 / 长按 |
| `input id=input_username demo [--clear]` | 点输入框再输入（文字有空格加引号；可以写 `'${SECRET_NAME}'`，值由助手替换） |
| `key back` / `key enter` / `key backspace` / `key tab` / `key hide_keyboard` | 按键 |
| `swipe up|down|left|right` | 滑动 |
| `launch [--clear]` | 重启 App；--clear 先清数据 |
| `wait id=…|text=… [--gone] [--timeout 10]` | 等控件出现（或消失） |
| `do -` | 一次发几条 Maestro 命令：YAML 列表放在 `stdin` 参数里；也可以 `do mobile/flows/xxx.yaml` |
| `close` | 结束设备会话 |

流程脚本、入库和回归：

| 命令 | 作用 |
|---|---|
| `check [flows/TC-001-….yaml …] [--times 1] [--keep-going]` | 在设备上跑流程；跑通才算数；失败时告诉你第几条命令没过、当时的界面 |
| `recheck TC-007 recheck/TC-007.yaml` | 复核缺陷：断言「错误表现」的流程从干净状态连续 2 次通过 |
| `save --name "工程名" [--message 说明] [--partial] [--unverified 原因] [--replace]` | 把 mobile/ 和 specs/ 存成测试项目的一个版本 |
| `run [--cases TC-001,TC-002] [--wait 900]` | 平台全量回归（会先结束设备会话），等结果 |
| `result [执行编号]` | 看某次执行的结果 |
| `pull --name "工程名"` / `pull --list` | 把测试项目里的工程恢复到这个对话的工作区 / 只列出有哪些 |
| `spec` | 靶场应用的需求说明 + 控件清单 + 页面之间怎么走 |
| `status` | 会话、流程跑通情况、已有的移动端工程 |
| `guide [maestro|triage|map|flow|login|cases]` | 看说明；不带参数是完整的工作方法 |

文件用 `mobile_file` 工具读写（list / read / write / delete），路径以 `mobile/`、`specs/` 或 `e2e/` 开头。
