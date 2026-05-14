"""
工具函数模块
- SSE 事件格式化
- JSON 响应解析（4 层容错策略）
- 时间工具
"""
import json
import re
from datetime import datetime


def now_str() -> str:
    """返回当前时间的 ISO 格式字符串"""
    return datetime.now().isoformat()


def _sse_event(event_type: str, data) -> str:
    """格式化 SSE 事件"""
    return f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def parse_json_response(content: str) -> dict:
    """
    从 AI 响应中提取 JSON 对象（4 层容错策略）
    1. 直接 json.loads
    2. 提取 ```json ``` 代码块
    3. 括号深度匹配 {}
    4. 清洗注释和尾逗号后重试
    """
    if not content:
        return None

    # 策略 1：直接解析
    try:
        return json.loads(content.strip())
    except (json.JSONDecodeError, ValueError):
        pass

    # 策略 2：提取代码块
    for pattern in [r'```json\s*([\s\S]*?)```', r'```\s*([\s\S]*?)```']:
        m = re.search(pattern, content)
        if m:
            try:
                return json.loads(m.group(1).strip())
            except (json.JSONDecodeError, ValueError):
                pass

    # 策略 3：括号深度匹配
    depth = 0
    start = None
    for i, c in enumerate(content):
        if c == '{':
            if depth == 0:
                start = i
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0 and start is not None:
                try:
                    return json.loads(content[start:i + 1])
                except (json.JSONDecodeError, ValueError):
                    start = None

    # 策略 4：清洗后重试
    for pattern in [r'```json\s*([\s\S]*?)```', r'```\s*([\s\S]*?)```', r'(\{[\s\S]*\})']:
        m = re.search(pattern, content)
        if m:
            cleaned = m.group(1).strip() if m.lastindex else m.group(0).strip()
            cleaned = re.sub(r'//[^\n]*', '', cleaned)       # 移除行注释
            cleaned = re.sub(r',\s*([}\]])', r'\1', cleaned)  # 移除尾逗号
            try:
                return json.loads(cleaned)
            except (json.JSONDecodeError, ValueError):
                pass

    return None
