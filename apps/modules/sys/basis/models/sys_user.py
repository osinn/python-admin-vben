from core.framework.storage.db.mysql import BaseEntity
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy import Boolean, DateTime, Integer, String, BIGINT

from datetime import datetime

class SysUserModel(BaseEntity):
    """
    用户表
    """
    __tablename__ = "tbl_sys_user"

    account: Mapped[str] = mapped_column(String(128), comment="账号")
    password: Mapped[str] = mapped_column(String(128), comment="密码")
    psw_modified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=1, comment="修改密码标记 2未修改；2已修改")
    nickname: Mapped[str] = mapped_column(String(128), comment="昵称")
    avatar: Mapped[str] = mapped_column(String(128), comment="头像")
    email: Mapped[str] = mapped_column(String(128), comment="邮箱")
    phone: Mapped[str] = mapped_column(String(32), comment="手机号")
    staff_number: Mapped[str] = mapped_column(String(32), comment="工号")
    birthday: Mapped[datetime] = mapped_column(DateTime, comment="生日")
    sex: Mapped[int] = mapped_column(Integer, comment="性别 1-男；2-女；3未知")
    dept_id: Mapped[int] = mapped_column(BIGINT, comment="部门ID")
    lock_account: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="锁定标记 1正常；2锁定")
    sort: Mapped[int] = mapped_column(Integer, nullable=False, comment="排序", default=0)
    remarks: Mapped[str] = mapped_column(String(512), comment="备注")
    status: Mapped[int] = mapped_column(Integer, comment="状态 1正常；2停用", default=1)
    is_default: Mapped[int] = mapped_column(Integer, nullable=False, default=2, comment="是否系统默认账号，1-默认，2-非默认")
