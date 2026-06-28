"""账单解析器包。"""

from app.parsers.alipay import AlipayParser
from app.parsers.base import BaseParser, ParsedRow, ParseError, ParseResult
from app.parsers.detect import detect_channel, get_parser

__all__ = [
    "BaseParser",
    "ParsedRow",
    "ParseResult",
    "ParseError",
    "AlipayParser",
    "detect_channel",
    "get_parser",
]
