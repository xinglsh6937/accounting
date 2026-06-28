"""渠道自动识别。

M2 支持：支付宝、微信支付。
"""

from __future__ import annotations

from pathlib import Path

from app.parsers.abc_creditcard import AbcCreditcardParser
from app.parsers.alipay import AlipayParser
from app.parsers.base import BaseParser, ParseError
from app.parsers.cmb_creditcard import CmbCreditcardParser
from app.parsers.cmb_savingcard import CmbSavingcardParser
from app.parsers.jd import JdParser
from app.parsers.taobao import TaobaoParser
from app.parsers.wechat import WechatParser

# 已注册的解析器
_PARSERS: dict[str, type[BaseParser]] = {
    "alipay": AlipayParser,
    "wechat": WechatParser,
    "jd": JdParser,
    "taobao": TaobaoParser,
    "abc_creditcard": AbcCreditcardParser,
    "cmb_creditcard": CmbCreditcardParser,
    "cmb_savingcard": CmbSavingcardParser,
}


def detect_channel(file_path: Path, original_name: str | None = None) -> str:
    """按文件名 + 内容识别渠道，返回渠道标识。识别不出抛 ParseError。"""
    name = (original_name or Path(file_path).name).lower()

    # 微信支付（XLSX）
    if "微信支付账单" in name or "wechat" in name:
        return "wechat"

    # 京东交易流水（CSV，UTF-8 BOM）
    if "京东交易流水" in name or "jd" in name:
        return "jd"

    # 淘宝订单（XLSX）
    if "淘宝订单" in name or "taobao" in name:
        return "taobao"

    # 农行信用卡（PDF）
    if "信用卡电子对账单" in name or "abc_creditcard" in name:
        return "abc_creditcard"

    # 招行信用卡（PDF）- 注意要在储蓄卡之前匹配
    if "信用卡账单" in name or "cmb_creditcard" in name:
        return "cmb_creditcard"

    # 招行储蓄卡（PDF）
    if "招商银行交易流水" in name or "cmb_savingcard" in name:
        return "cmb_savingcard"

    # 支付宝（CSV，GB18030）
    if "支付宝交易明细" in name or "alipay" in name:
        return "alipay"

    # 内容兜底：扫描前几行
    try:
        head = Path(file_path).read_text(
            encoding="gb18030", errors="replace"
        )[:2000]
    except OSError:
        head = ""
    if "支付宝" in head and "交易订单号" in head:
        return "alipay"

    # 内容兜底：淘宝 XLSX（检查 Sheet 名）
    try:
        import openpyxl  # type: ignore[import]
        wb = openpyxl.load_workbook(file_path, read_only=True)
        if "订单数据" in wb.sheetnames:
            ws = wb["订单数据"]
            first_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), ())
            if first_row and "订单号" in first_row and "实付金额" in first_row:
                return "taobao"
    except Exception:
        pass

    raise ParseError(
        "无法识别账单渠道，目前支持：支付宝（CSV）、微信支付（XLSX）、"
        "京东（CSV）、淘宝（XLSX）、农行/招行信用卡（PDF）、招行储蓄卡（PDF）"
    )


def get_parser(channel: str) -> BaseParser:
    """按渠道标识取解析器实例。"""
    parser_cls = _PARSERS.get(channel)
    if parser_cls is None:
        raise ParseError(f"渠道 {channel} 暂无解析器")
    return parser_cls()
