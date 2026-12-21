import re
from typing import Optional

from gsuid_core.logger import logger

from .config import (
    set_blacklist,
    blacklist_list,
    command_prefix,
    master_forward_when_disabled,
)
from .models import ObEvent, sid, id_param
from .onebot_api import OneBotApi
from .group_store import group_store
from .request_store import master_user_ids

_CQ_RE = re.compile(r"\[CQ:[^\]]*\]")
_CQ_AT_RE = re.compile(r"\[CQ:at,[^\]]*qq=([^,\]]+)[^\]]*\]", re.IGNORECASE)


def is_blacklisted_event(event: ObEvent) -> bool:
    user_id = sid(event.user_id) or sid(event.sender.user_id)
    return _is_blacklisted(user_id)


def _is_blacklisted(user_id: str) -> bool:
    return bool(user_id) and user_id in blacklist_list()


async def handle_command(event: ObEvent, api: OneBotApi) -> bool:
    """处理群内管理指令；返回 True 表示这条消息已消费，不再转发给核心。"""
    if event.post_type != "message":
        return False

    prefix = command_prefix()
    if not prefix:
        return False

    text = _plain_text(event).strip()
    if not text.startswith(prefix):
        return False

    if text in (f"{prefix}群开启", f"{prefix}群启用"):
        return await _group_switch(event, api, enabled=True)
    if text in (f"{prefix}群关闭", f"{prefix}群禁用"):
        return await _group_switch(event, api, enabled=False)
    if text.startswith(f"{prefix}拉黑"):
        return await _blacklist_command(event, api, add=True)
    if text.startswith(f"{prefix}取消拉黑"):
        return await _blacklist_command(event, api, add=False)
    return False


def filter_group_event(event: ObEvent) -> Optional[ObEvent]:
    """按群配置过滤消息；返回 None 表示跳过这条消息。"""
    if event.post_type != "message" or not event.group_id:
        return event

    group_id = sid(event.group_id)
    if not group_store.is_enabled(group_id):
        user_id = sid(event.user_id) or sid(event.sender.user_id)
        bypass = master_forward_when_disabled() and user_id in master_user_ids()
        if not bypass:
            logger.debug(f"[OneBotUID] 群 {group_id} 已关闭转发，已忽略消息")
            return None

    prefix = group_store.forward_prefix(group_id)
    if prefix:
        if not _raw_text(event).startswith(prefix):
            logger.debug(f"[OneBotUID] 群 {group_id} 消息未匹配转发前缀，已跳过")
            return None
        _strip_prefix(event, prefix)
    return event


async def _group_switch(event: ObEvent, api: OneBotApi, *, enabled: bool) -> bool:
    group_id = sid(event.group_id)
    if not group_id:
        await _reply(api, event, "请在群组中使用此命令")
        return True
    if await _deny_if_no_permission(api, event):
        return True

    group_store.update(group_id, enabled=enabled)
    await _reply(api, event, "✅ 本群 OneBotUID 转发已开启" if enabled else "🚫 本群 OneBotUID 转发已关闭")
    return True


async def _blacklist_command(event: ObEvent, api: OneBotApi, *, add: bool) -> bool:
    if not event.group_id:
        await _reply(api, event, "请在群组中使用此命令")
        return True
    if await _deny_if_no_permission(api, event):
        return True

    targets = _at_targets(event)
    if not targets:
        await _reply(api, event, "❌ 请 @要拉黑的用户" if add else "❌ 请 @要取消拉黑的用户")
        return True

    operator_id = sid(event.user_id) or sid(event.sender.user_id)
    current = blacklist_list()
    changed = False
    results: list[str] = []
    for target_id in targets:
        if add:
            if target_id == operator_id:
                results.append("❌ 你不能拉黑你自己！")
            elif target_id in current:
                results.append(f"⚠️ 用户 {target_id} 已在黑名单中")
            else:
                current.append(target_id)
                changed = True
                results.append(f"✅ 已拉黑用户 {target_id}")
        else:
            if target_id not in current:
                results.append(f"⚠️ 用户 {target_id} 不在黑名单中")
            else:
                current.remove(target_id)
                changed = True
                results.append(f"✅ 已取消拉黑用户 {target_id}")

    if changed:
        set_blacklist(current)
    await _reply(api, event, "\n".join(results))
    return True


def _check_permission(event: ObEvent) -> bool:
    user_id = sid(event.user_id) or sid(event.sender.user_id)
    if _is_blacklisted(user_id):
        return False
    return user_id in master_user_ids()


async def _deny_if_no_permission(api: OneBotApi, event: ObEvent) -> bool:
    if _check_permission(event):
        return False
    masters = master_user_ids()
    message = "❌ 没有权限，请先配置主人" if not masters else "❌ 没有权限，仅授权用户可操作"
    await _reply(api, event, message)
    return True


async def _reply(api: OneBotApi, event: ObEvent, text: str) -> None:
    message = [{"type": "text", "data": {"text": text}}]
    message_type = event.message_type or ("group" if event.group_id else "private")
    if message_type == "group" and event.group_id:
        await api.call(
            "send_group_msg",
            {"group_id": id_param(sid(event.group_id)), "message": message},
        )
        return
    user_id = sid(event.user_id) or sid(event.sender.user_id)
    if not user_id:
        return
    await api.call("send_private_msg", {"user_id": id_param(user_id), "message": message})


def _plain_text(event: ObEvent) -> str:
    return _CQ_RE.sub("", _raw_text(event))


def _raw_text(event: ObEvent) -> str:
    message = event.message
    if isinstance(message, list):
        return "".join(str(seg.data.get("text") or "") for seg in message if seg.type == "text")
    if isinstance(message, str):
        return message
    return event.raw_message or ""


def _strip_prefix(event: ObEvent, prefix: str) -> None:
    message = event.message
    if isinstance(message, list):
        for seg in message:
            if seg.type != "text":
                continue
            text = str(seg.data.get("text") or "")
            if not text:
                continue
            if text.startswith(prefix):
                seg.data["text"] = text[len(prefix) :]
            break
    elif isinstance(message, str) and message.startswith(prefix):
        event.message = message[len(prefix) :]
    raw = event.raw_message or ""
    if raw.startswith(prefix):
        event.raw_message = raw[len(prefix) :]


def _at_targets(event: ObEvent) -> list[str]:
    targets: list[str] = []
    message = event.message
    if isinstance(message, list):
        for seg in message:
            if seg.type == "at":
                qq = str(seg.data.get("qq") or "")
                if qq and qq != "all":
                    targets.append(qq)
    elif isinstance(message, str):
        targets.extend(_cq_at_targets(message))
    elif event.raw_message:
        targets.extend(_cq_at_targets(event.raw_message))
    return targets


def _cq_at_targets(raw: str) -> list[str]:
    targets: list[str] = []
    for matched in _CQ_AT_RE.finditer(raw):
        qq = matched.group(1).strip()
        if qq and qq != "all":
            targets.append(qq)
    return targets
