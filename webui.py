"""「控制中心」插件页面：与 QQBotUID 一样用核心的插件页面机制注册。"""

from typing import Any, Optional
from pathlib import Path

from gsuid_core.webconsole.plugin_page import (
    PluginAPI,
    api_ok,
    api_fail,
    register_plugin_page,
)

from .config import onebot_config
from .runtime import current_runtime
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
