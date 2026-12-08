# specs/cases.json（用例）的格式

用 `mobile_file write specs/cases.json` 写。入库后平台会把它显示在项目的「用例」里，并和流程脚本对上编号。

```json
{
  "project": "但问商城 App",
  "base_url": "app://chat.huice.shop",
  "requirements": [
    {"id": "R-001", "title": "登录", "description": "用户名、密码都正确时进入商品页；不正确时停在登录页并给出错误提示。", "source": "靶场需求说明（mobile spec）"}
  ],
  "cases": [
    {
      "id": "TC-001",
      "module": "登录",
      "title": "正确的用户名和密码可以登录",
      "requirement_ids": ["R-001"],
      "priority": "P0",
      "type": "功能",
      "preconditions": "清空数据后启动应用，停在登录页",
      "steps": [
        {"action": "输入用户名 demo、密码 demo123，点「登录」", "expected": "进入商品页，底部出现「商品」「购物车」「订单」「我的」"}
      ],
      "test_data": "demo / demo123（靶场公开测试账号）",
      "automation": "auto",
      "automation_reason": ""
    }
  ]
}
```

硬性要求：

- `base_url` 写 `app://<包名>`。
- `id` 形如 `TC-001`，在这个工程里唯一。**编号给出之后不再改动**；从测试项目恢复（`mobile pull`）的工程，新用例接在已有的最大编号之后。流程文件名以用例编号开头（`mobile/flows/TC-001-login-ok.yaml`），流程开头的 `name:` 也带编号。
- `priority`：`P0` 主流程不通则不可用；`P1` 核心功能的重要分支；`P2` 一般功能和常见异常；`P3` 边缘场景。
- `type` 取值：`功能`、`边界`、`异常`、`界面`、`兼容`、`安全`。
- 每个步骤同时有 `action` 和 `expected`；`expected` 写**界面上能读到的具体现象**（出现什么文字、哪个控件出现或消失、数量变成几），不写「操作成功」。
- 一条用例只验证一件事，步骤不超过 8 步。
- `automation`：`auto`（能用界面控件断言）或 `manual`（图片内容、动画、验证码、真实支付等），`manual` 必须在 `automation_reason` 写明原因；用了坐标的自动化用例也要在这里注明「依赖坐标，换机型会失效」。
- 每个需求点至少被一条用例覆盖；`requirements` 里写清 `description` 和 `source`（「《文档名》第几节」或「界面表现推断」）。
