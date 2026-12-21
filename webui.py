import asyncio
from typing import Any, Optional
from pathlib import Path

from gsuid_core.webconsole.plugin_page import (
    PluginAPI,
    api_ok,
    api_fail,
    register_plugin_page,
)

from .config import onebot_config, blacklist_list
from .runtime import current_runtime
from .group_store import group_store
from .request_store import decide, request_store, master_user_ids

WEB_DIR = Path(__file__).with_name("web")

register_plugin_page(
    title="控制中心",
    static_dir=WEB_DIR,
    page_id="console",
    description="快捷配置面板。",
    confirm_message="即将打开 OneBotUID 控制中心。确认后侧边栏会收起，页面以嵌入方式打开。",
    title_i18n={
        "zh-CN": "控制中心",
        "en-US": "Control Center",
        "ja-JP": "コントロールセンター",
    },
    description_i18n={
        "zh-CN": "快捷配置面板。",
        "en-US": "Quick configuration panel.",
        "ja-JP": "クイック設定パネル。",
    },
    confirm_message_i18n={
        "zh-CN": "即将打开 OneBotUID 控制中心。确认后侧边栏会收起，页面以嵌入方式打开。",
        "en-US": "Open the OneBotUID Control Center. The sidebar will collapse and the page will be embedded.",
        "ja-JP": "OneBotUID のコントロールセンターを開きます。サイドバーは折りたたまれ埋め込み表示されます。",
    },
    icon="bot",
)

api = PluginAPI()


def _config_payload() -> dict[str, object]:
    def flag(name: str, default: bool = False) -> bool:
        item = onebot_config.config.get(name)
        return bool(item.data) if item is not None else default

    return {
        "auto_approve_friend": flag("auto_approve_friend"),
        "auto_approve_master_invite": flag("auto_approve_master_invite", True),
        "master_count": len(master_user_ids()),
        "blacklist_count": len(blacklist_list()),
    }


def _bots_payload() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = [dict(row) for row in current_runtime().list_bots()]
    seen = {str(row.get("self_id") or "") for row in rows}
    for self_id, label in request_store.known_bots().items():
        if self_id in seen:
            continue
        seen.add(self_id)
        rows.append(
            {
                "self_id": self_id,
                "route_bot_id": "",
                "label": label,
                "online": False,
            }
        )
    return rows


@api.get("/requests")
async def onebotuid_requests(
    bot: str = "",
    kind: str = "",
    sub_type: str = "",
    status: str = "",
):
    return api_ok(
        {
            "requests": request_store.list(bot=bot, kind=kind, sub_type=sub_type, status=status),
            "bots": _bots_payload(),
            "config": _config_payload(),
            "total": len(request_store.rows),
        }
    )


async def _decide(row_id: str, approve: bool, reason: str = ""):
    row = request_store.get(row_id)
    if row is None:
        return api_fail("申请记录不存在或已被清理")
    if row.status in ("approved", "rejected"):
        return api_fail("这条申请已经处理过了")

    conn = current_runtime().find_api_for(row.route_bot_id, row.bot_self_id)
    ok, message = await decide(
        row,
        conn,
        approve=approve,
        handled_by="manual",
        note="控制台手动同意" if approve else "控制台手动拒绝",
        reason=reason,
    )
    return api_ok(row.public(), msg=message) if ok else api_fail(message)


@api.post("/requests/{row_id}/approve")
async def onebotuid_approve(row_id: str, data: Optional[dict[str, Any]] = None):
    return await _decide(row_id, True)


@api.post("/requests/{row_id}/reject")
async def onebotuid_reject(row_id: str, data: Optional[dict[str, Any]] = None):
    body = data or {}
    return await _decide(row_id, False, str(body.get("reason") or "").strip()[:200])


@api.delete("/requests/{row_id}")
async def onebotuid_delete_request(row_id: str):
    if not request_store.delete(row_id):
        return api_fail("申请记录不存在")
    return api_ok({"id": row_id})


@api.post("/requests/clear")
async def onebotuid_clear_handled():
    removed = request_store.clear_handled()
    return api_ok({"removed": removed}, msg=f"已清理 {removed} 条已处理记录")


def _group_items(resp: object) -> list[dict[str, object]]:
    if not isinstance(resp, dict):
        return []
    retcode = resp.get("retcode")
    if isinstance(retcode, int) and retcode not in (0, 1):
        return []
    data = resp.get("data")
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


async def _collect_groups() -> list[dict[str, object]]:
    apis = current_runtime().api_entries()
    responses = await asyncio.gather(
        *(api.call("get_group_list", {}) for _, api in apis),
        return_exceptions=True,
    )
    merged: dict[str, dict[str, object]] = {}
    for resp in responses:
        if isinstance(resp, BaseException):
            continue
        for item in _group_items(resp):
            group_id = str(item.get("group_id") or "").strip()
            if not group_id or group_id == "0":
                continue
            entry = merged.setdefault(
                group_id,
                {"group_id": group_id, "group_name": "", "member_count": 0},
            )
            name = str(item.get("group_name") or "").strip()
            if name and not entry["group_name"]:
                entry["group_name"] = name
            count = item.get("member_count")
            if isinstance(count, int) and not isinstance(count, bool) and count > 0:
                entry["member_count"] = count

    stored = dict(group_store.items())
    for group_id, cfg in stored.items():
        entry = merged.setdefault(
            group_id,
            {"group_id": group_id, "group_name": cfg.name or group_id, "member_count": 0},
        )
        if not entry["group_name"] and cfg.name:
            entry["group_name"] = cfg.name

    names: dict[str, str] = {}
    rows: list[dict[str, object]] = []
    for group_id, entry in merged.items():
        cfg = stored.get(group_id)
        name = str(entry.get("group_name") or (cfg.name if cfg else "") or group_id)
        if cfg is not None and name != cfg.name:
            names[group_id] = name
        rows.append(
            {
                "group_id": group_id,
                "group_name": name,
                "member_count": entry.get("member_count", 0),
                "enabled": cfg.enabled if cfg else True,
                "forward_prefix": cfg.forward_prefix if cfg else "",
            }
        )
    if names:
        group_store.remember_names(names)
    rows.sort(key=lambda row: str(row["group_id"]))
    return rows


@api.get("/groups")
async def onebotuid_groups():
    rows = await _collect_groups()
    return api_ok({"groups": rows, "total": len(rows)})


@api.post("/groups/bulk-config")
async def onebotuid_groups_bulk(data: Optional[dict[str, Any]] = None):
    body = data or {}
    enabled = body.get("enabled")
    group_ids = body.get("group_ids")
    if not isinstance(enabled, bool) or not isinstance(group_ids, list):
        return api_fail("参数错误")
    updated = group_store.bulk_update([str(item) for item in group_ids], enabled)
    return api_ok({"updated": updated}, msg="ok")


@api.post("/groups/{group_id}/config")
async def onebotuid_group_config(group_id: str, data: Optional[dict[str, Any]] = None):
    gid = str(group_id or "").strip()
    if not gid:
        return api_fail("缺少群号")
    body = data or {}
    enabled = body.get("enabled") if isinstance(body.get("enabled"), bool) else None
    forward_prefix = body.get("forward_prefix") if isinstance(body.get("forward_prefix"), str) else None
    name = body.get("group_name") if isinstance(body.get("group_name"), str) else None
    if enabled is None and forward_prefix is None and name is None:
        return api_fail("没有需要更新的字段")
    cfg = group_store.update(gid, enabled=enabled, forward_prefix=forward_prefix, name=name)
    return api_ok({"group_id": gid, **cfg.public()}, msg="ok")
