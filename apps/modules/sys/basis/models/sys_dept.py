from core.framework.storage.db.mysql import BaseEntity
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import BIGINT, Integer, String

class SysDeptModel(BaseEntity):
    __tablename__ = "tbl_sys_dept"

    parent_id: Mapped[int] = mapped_column(BIGINT, comment="父部门ID")
    name: Mapped[str] = mapped_column(String(32), nullable=False, comment="部门名称")
    ancestors: Mapped[str] = mapped_column(String(1024), comment="祖级列表")
    org_type: Mapped[int] = mapped_column(Integer, comment="机构类型 1公司；2部门；3小组；4其他")
    sort: Mapped[int] = mapped_column(Integer, comment="排序")
    remarks: Mapped[str] = mapped_column(String(512), comment="备注")
    status: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="状态 1-正常；2-停用")
