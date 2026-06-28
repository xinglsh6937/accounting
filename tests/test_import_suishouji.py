from datetime import datetime

from scripts.import_suishouji import _parse_datetime


def test_parse_suishouji_datetime_with_seconds() -> None:
    assert _parse_datetime("2026-01-18 11:57:50") == datetime(2026, 1, 18, 11, 57, 50)


def test_parse_suishouji_datetime_with_minutes() -> None:
    assert _parse_datetime("2026-01-18 11:57") == datetime(2026, 1, 18, 11, 57)
