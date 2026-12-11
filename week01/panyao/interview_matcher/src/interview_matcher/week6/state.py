"""W6 图状态定义。

把 W4 手写循环里那些"隐式"的东西显式化成状态字段：
- step / max_steps：轮数预算，原来是 for 循环变量；
- tool_calls：本轮待处理的调用，原来是局部变量；
- tool_outputs：跨轮累积的工具结果，输出校验要用；
- terminated_by：终止原因四值枚举，原来靠 return 分支。

状态显式化的意义：任何一个节点只读自己需要的字段、只写自己负责的字段，
图的边就是在描述"什么条件下进入哪个节点"，读代码不用脑内模拟循环。

注意：`messages` 用覆盖语义（每个节点返回完整的新列表），
没有用 add_messages reducer——因为我们要精确控制消息序列，
避免 reducer 自动合并导致 role=tool 的顺序错乱。
"""

from __future__ import annotations

from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    # 输入
    question: str
    profile: str          # matcher（W3 面试官工具） / kb（W5 知识库工具）
    model: str | None     # 为空取 .env 配置

    # 运行中
    messages: list[dict[str, Any]]
    step: int
    max_steps: int
    tool_calls: list[dict[str, Any]]
    tool_outputs: list[dict[str, Any]]

    # 结果
    answer: str
    errors: list[str]
    warnings: list[str]
    terminated_by: str | None   # answered / max_steps / input_invalid / output_invalid
    output_retries: int