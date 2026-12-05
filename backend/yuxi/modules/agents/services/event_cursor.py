"""共享快照和 SSE 的会话恢复位置。"""

import re
from dataclasses import dataclass

from yuxi.shared.errors import InvalidInputError

_CURSOR = re.compile(r"^2\.(\d+)\.(\d+)\.(\d+-\d+)\.([0-7])$")


@dataclass(slots=True)
class EventCursor:
    """分别保存接收序号、执行序号、Redis 位置和持久边界。"""

    receipt_seq: int = 0
    run_seq: int = 0
    event_seq: str = "0-0"
    run_phase: int = 0

    def encode(self) -> str:
        """生成本协议版本的 Last-Event-ID。"""
        return f"2.{self.receipt_seq}.{self.run_seq}.{self.event_seq}.{self.run_phase}"


def parse_cursor(raw: str | None) -> EventCursor:
    """拒绝旧版本和损坏 cursor。"""
    if not raw:
        return EventCursor()
    match = _CURSOR.fullmatch(raw)
    if match is None:
        raise InvalidInputError("事件游标无效或版本不兼容")
    receipt, run, event, phase = match.groups()
    return EventCursor(int(receipt), int(run), event, int(phase))


def validate_event_cursor(raw: str | None) -> None:
    """在发送响应头前校验恢复位置。"""
    parse_cursor(raw)
