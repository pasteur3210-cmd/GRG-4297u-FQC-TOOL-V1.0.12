from __future__ import annotations

from dataclasses import dataclass, asdict
from router_oqc.pon_parser import PonStatus


@dataclass
class PonTxCheckResult:
    result: str = "REVIEW"
    lower_limit: float | None = None
    upper_limit: float | None = None
    actual: float | None = None
    reason: str = "尚未執行"

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def spec_display(self) -> str:
        if self.lower_limit is None or self.upper_limit is None:
            return ""
        return f"{self.lower_limit:.2f} ~ {self.upper_limit:.2f} dBm"

    @property
    def actual_display(self) -> str:
        return "" if self.actual is None else f"{self.actual:.2f} dBm"


def validate_limits(lower_text: str, upper_text: str) -> tuple[float, float]:
    try:
        lower = float(str(lower_text).strip())
        upper = float(str(upper_text).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("Tx Power 上限與下限必須是數字") from exc
    if lower > upper:
        raise ValueError("Tx Power 下限不可大於上限")
    return lower, upper


def evaluate_tx_power(status: PonStatus | None, lower_text: str, upper_text: str) -> PonTxCheckResult:
    try:
        lower, upper = validate_limits(lower_text, upper_text)
    except ValueError as exc:
        return PonTxCheckResult(result="REVIEW", reason=str(exc))

    if status is None:
        return PonTxCheckResult("REVIEW", lower, upper, None, "PON資料尚未取得")
    if status.tx_power is None:
        raw = status.tx_power_raw or "No signal"
        return PonTxCheckResult("FAIL", lower, upper, None, f"Tx Power不是數值：{raw}")
    actual = status.tx_power
    if actual < lower:
        return PonTxCheckResult("FAIL", lower, upper, actual, "Tx Power低於規格下限")
    if actual > upper:
        return PonTxCheckResult("FAIL", lower, upper, actual, "Tx Power高於規格上限")
    return PonTxCheckResult("PASS", lower, upper, actual, "Tx Power符合規格")
