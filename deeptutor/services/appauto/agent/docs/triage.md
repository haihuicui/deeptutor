# 失败分诊（移动端）

全量执行（`mobile run`）之后，对每条失败和不稳定的用例判断原因。**先在设备上重现，再下结论**：

```
mobile open                                  # run 之前会话已经结束，重新开
mobile check flows/TC-012-xxx.yaml --times 1 # 失败时会告诉你第几条命令没过、当时的界面
```

## 分类

| 分类 | 判断依据 | 处理 |
|---|---|---|
| `script_issue` 脚本问题 | 界面上的功能是对的，是脚本没写对：定位方式不对、少等了一下、键盘挡住、弹窗没处理、依赖了上一条的状态 | 修脚本 → `check` 通过 → `save` → `mobile run --cases TC-012`。同一条最多修 3 轮。修好了就不再是失败，不写进 triage.json |
| `product_defect` 产品缺陷 | 脚本操作的是对的控件，App 的表现和需求（或用例的预期）不一样 | **必须复核**（见下）。断言不改、不删、不跳过：它在回归里就该失败 |
| `environment` 环境问题 | 设备掉线、应用被系统杀掉、弹了系统级的窗口、设备太慢导致超时 | 重跑一次确认；仍然如此就记录，并提醒用户检查设备 |
| `test_data` 测试数据 | 账号被锁、数据被前面的用例改了（没有从干净状态开始） | 让流程自己准备数据（`clearState` 后重新造），或请用户提供 |
| `flaky` 不稳定 | 同样的脚本有时过有时不过 | 找到没等够的地方，换成 `extendedWaitUntil`；改完 `check --times 3` |
| `unknown` | 判断不了 | 如实写，交给用户 |

容易看错的情况：

- 断言的文字「找不到」，先看界面清单里那个控件上的字到底是什么——差一个空格、全角半角、`¥25.5` 和 `¥25.50`，都是脚本问题，不是缺陷。
- 一条断言不过就说是缺陷之前，确认**前面的步骤都真的生效了**（输入框里确实有字、确实点到了那一行）。前面的步骤没生效是脚本问题。
- 只在 `run` 里失败、`check` 里通过：多半是状态依赖（上一条流程留下了东西）或时机问题，属于脚本问题或不稳定。

## 缺陷复核

一个失败要记为产品缺陷，必须有独立的复核记录。写一个**专门的复核流程**，它断言的是「错误的表现确实出现了」：

```yaml
# mobile/recheck/TC-012.yaml
appId: chat.huice.shop
name: 复核 TC-012：购物车数量加到 2，合计没有跟着变
---
- launchApp: {clearState: true}
- runFlow: ../subflows/login.yaml
- tapOn: {id: btn_add_cart, index: 0}
- tapOn: {id: tab_cart}
- tapOn: {id: btn_plus}
- assertVisible: {id: cart_qty, text: "2"}          # 数量确实变成 2 了（前面的步骤生效了）
- assertVisible: {id: cart_total, text: "合计 ¥25.50"}   # 合计还是 1 件的钱 —— 这就是缺陷
```

```
mobile recheck TC-012 recheck/TC-012.yaml
```

- 必须从 `launchApp: {clearState: true}` 开始；至少一条断言；连续 2 次通过才算「已复现」。
- 复核流程里要同时断言「前面的步骤生效了」和「错误的表现」，这样它通过才能说明问题。
- 「没有复现」→ 不能记为缺陷，回去重新判断。

## triage.json

写入 `e2e/results/triage.json`，只记最终一次全量执行里仍然失败或不稳定的用例：

```json
{
  "items": [
    {
      "case_id": "TC-012",
      "category": "product_defect",
      "reason": "需求 R3.3 要求合计 = 各行小计之和。把数量加到 2 后小计变成 ¥51.00，合计仍显示 ¥25.50。",
      "evidence": "已通过 mobile recheck 复核（reproduced）：全新状态下连续 2 次复现。",
      "defect": {
        "title": "购物车修改数量后合计金额不更新",
        "severity": "严重",
        "steps": "1. 登录\n2. 把第一件商品加入购物车\n3. 进购物车，点 + 把数量加到 2",
        "expected": "合计显示 ¥51.00",
        "actual": "合计仍显示 ¥25.50"
      }
    },
    {
      "case_id": "TC-020",
      "category": "environment",
      "reason": "执行到一半模拟器弹出「系统界面没有响应」，重跑一次通过。",
      "evidence": "执行 #7 的设备日志；重跑的执行 #8 通过。"
    }
  ]
}
```

`severity` 取：致命、严重、一般、轻微。全部分诊完，**不带参数再执行一次 `mobile run`**，汇总才是最终结果。
