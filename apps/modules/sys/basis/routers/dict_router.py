from fastapi import APIRouter, Depends, Path

from apps.modules.sys.basis.crud.crud_sys_dict import get_page_dict_list
from apps.modules.sys.basis.crud.crud_sys_dict_item import delete_dict_item_of_dict_id
from apps.modules.sys.basis.models.sys_dict import SysDictModel
from apps.modules.sys.basis.params.sys_dict import SysDictPageParam, SysDictAddParam, SysDictEditParam
from core.common.param import ChangeStatusParam
from core.framework.auth import pre_authorize
from core.framework.crud_async_session import AsyncGenericCRUD, crud_getter
from core.framework.response import SuccessResponse, ErrorResponse

dict_router = APIRouter(prefix="/dict")

@dict_router.post("/get_dict_list", summary="获取字典列表")
async def get_dict_list(sys_dict_page_param: SysDictPageParam,
                        crud_async_session: AsyncGenericCRUD = Depends(crud_getter(SysDictModel))
                        ):
    page_vo = await get_page_dict_list(sys_dict_page_param, crud_async_session)
    return SuccessResponse(page_vo)

@dict_router.post("/add_dict", summary="新增字典", dependencies=[Depends(pre_authorize(permissions=["system:dict:add"]))])
async def add(sys_dict_add_param: SysDictAddParam,
                        crud_async_session: AsyncGenericCRUD = Depends(crud_getter(SysDictModel))
                        ):
    await crud_async_session.create(sys_dict_add_param)
    return SuccessResponse("OK")

@dict_router.put("/edit_dict", summary="编辑字典", dependencies=[Depends(pre_authorize(permissions=["system:dict:edit"]))])
async def edit(sys_dict_edit_param: SysDictEditParam,
                        crud_async_session: AsyncGenericCRUD = Depends(crud_getter(SysDictModel))
                        ):
    db_obj = await crud_async_session.get(sys_dict_edit_param.id)
    if not db_obj:
        return ErrorResponse("字典不存在")
    await crud_async_session.update(sys_dict_edit_param, db_obj)
    return SuccessResponse("OK")


@dict_router.delete("/{dict_id}/delete_dict", summary="删除字典", dependencies=[Depends(pre_authorize(permissions=["system:dict:delete"]))])
async def delete_dict(dict_id: int = Path(description="字典唯一ID"),
                      crud_async_session: AsyncGenericCRUD = Depends(crud_getter(SysDictModel))
                      ):
    result: bool = await crud_async_session.delete(dict_id)
    if not result:
        return ErrorResponse("删除失败")
    await delete_dict_item_of_dict_id(dict_id, crud_async_session)
    return SuccessResponse("OK")

@dict_router.put("/dict_change_status", summary="修改用户状态", dependencies=[Depends(pre_authorize(permissions=["system:dict:changeStatus"]))])
async def dict_change_status(change_status_param: ChangeStatusParam, crud_async_session: AsyncGenericCRUD = Depends(crud_getter(SysDictModel))):
    result: bool = await crud_async_session.change_status(change_status_param.id, change_status_param.status)
    if not result:
        return ErrorResponse("状态更新失败")
    return SuccessResponse("OK")
