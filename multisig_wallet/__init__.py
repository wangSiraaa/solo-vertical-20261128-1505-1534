"""离线教学组织钱包：组交易审批器与成员工作站。

两条审批路线：

* 封存整批（sealed）：第一份批准封存操作序列并冻结所需预算，按第一份批准
  时的政策版本记账，到齐阈值后原样落链，可离线交给操作员执行；
* 范围批准（scoped）：成员把同意限定在可复演的余额区间、特定操作和有界
  替代收款单内，执行者在执行高度按当前政策重核每一项批准的范围。

所有确认记录均为虚构的教学用密码学痕迹（HMAC-SHA256 + SHA-256 链）。
"""

from .canonical import canonical, digest
from .models import (
    AllowOp,
    Confirmation,
    PayOp,
    Proposal,
    RevokeOp,
    ScopedConsent,
    op_from_tuple,
)

__all__ = [
    "canonical",
    "digest",
    "AllowOp",
    "PayOp",
    "RevokeOp",
    "Proposal",
    "Confirmation",
    "ScopedConsent",
    "op_from_tuple",
]
