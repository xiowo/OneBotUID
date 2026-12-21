import json
import time
import uuid
import contextlib
from typing import Any, Optional
from pathlib import Path
from dataclasses import asdict, dataclass

from gsuid_core.config import core_config
from gsuid_core.logger import logger
from gsuid_core.data_store import get_res_path

from .config import Settings
from .models import ObEvent, sid
from .onebot_api import OneBotApi, response_failed

STORE_PATH = get_res_path("OneBotUID") / "requests.json"

_MAX_ROWS = 200
_EXPIRE_HINT_SECONDS = 3600
_PENDING = "pending"
_APPROVED = "approved"
_REJECTED = "rejected"
_FAILED = "failed"


@dataclass
class RequestRow:
    id: str
    bot_self_id: str
    route_bot_id: str
    bot_label: str
    kind: str  # friend / group
    sub_type: str  # add / invite
    user_id: str
    group_id: str
    comment: str
    flag: str
    created_at: float
    time_text: str
    status: str = _PENDING
    handled_at: float = 0.0
    handled_by: str = ""
    note: str = ""

    def public(self) -> dict[str, Any]:
        """给控制台的字段，不把审批凭证 flag 暴露给前端。"""
        data = asdict(self)
        data.pop("flag", None)
        data["expired"] = (
            self.status in (_PENDING, _FAILED)
            and time.time() - self.created_at > _EXPIRE_HINT_SECONDS
        )
        return data


def _load_rows(path: Path) -> list[RequestRow]:
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning(f"[OneBotUID] 申请记录读取失败，已按空列表处理: {exc}")
        return []
    rows = raw.get("requests") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return []
    result: list[RequestRow] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        fields = RequestRow.__dataclass_fields__
        with contextlib.suppress(TypeError, KeyError):
            result.append(RequestRow(**{key: item[key] for key in fields if key in item}))
    return result


class RequestStore:
    def __init__(self, path: Path = STORE_PATH) -> None:
        self._path = path
        self._rows: Optional[list[RequestRow]] = None

    @property
    def rows(self) -> list[RequestRow]:
        if self._rows is None:
            self._rows = _load_rows(self._path)
        return self._rows

    def _save(self) -> None:
        rows = sorted(self.rows, key=lambda row: row.created_at, reverse=True)[:_MAX_ROWS]
        self._rows = rows
        payload = {"requests": [asdict(row) for row in rows]}
        tmp = self._path.with_name(self._path.name + ".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
            tmp.replace(self._path)
        except OSError as exc:
            logger.warning(f"[OneBotUID] 申请记录写入失败: {exc}")

    def add(self, **kwargs: Any) -> Optional[RequestRow]:
        key = (
            str(kwargs.get("bot_self_id") or ""),
            str(kwargs.get("kind") or ""),
            str(kwargs.get("user_id") or ""),
            str(kwargs.get("group_id") or ""),
        )
        flag = str(kwargs.get("flag") or "")
        comment = str(kwargs.get("comment") or "")
        sub_type = str(kwargs.get("sub_type") or "")

        def key_of(row: RequestRow) -> tuple[str, str, str, str]:
            return row.bot_self_id, row.kind, row.user_id, row.group_id

        row = next((item for item in self.rows if key_of(item) == key), None)
        if (
            row is not None
            and row.status == _PENDING
            and row.flag == flag
            and row.comment == comment
            and row.sub_type == sub_type
        ):
            logger.debug(f"[OneBotUID] 申请 {row.id} 重复上报，已忽略")
            return None

        now = time.time()
        if row is None:
            row = RequestRow(
                id=uuid.uuid4().hex[:12],
                bot_self_id="",
                route_bot_id="",
                bot_label="",
                kind="",
                sub_type="",
                user_id="",
                group_id="",
                comment="",
                flag="",
                created_at=now,
                time_text="",
            )
            self.rows.append(row)
        else:
            logger.info(f"[OneBotUID] 申请 {row.id} 重新上报，已更新为最新内容")

        row.bot_self_id, row.kind, row.user_id, row.group_id = key
        row.route_bot_id = str(kwargs.get("route_bot_id") or "")
        row.bot_label = str(kwargs.get("bot_label") or "")
        row.sub_type = sub_type
        row.comment = comment
        row.flag = flag
        row.created_at = now
        row.time_text = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
        row.status = _PENDING
        row.handled_at = 0.0
        row.handled_by = ""
        row.note = ""
        if not flag:
            row.status = _FAILED
            row.note = "协议端没有提供 flag，无法审批"
        self._save()
        return row

    def get(self, row_id: str) -> Optional[RequestRow]:
        return next((row for row in self.rows if row.id == row_id), None)

    def list(self, *, bot: str = "", kind: str = "", sub_type: str = "", status: str = "") -> list[dict[str, Any]]:
        rows = self.rows
        if bot:
            rows = [row for row in rows if row.bot_self_id == bot]
        if kind:
            rows = [row for row in rows if row.kind == kind]
        if sub_type:
            rows = [row for row in rows if row.sub_type == sub_type]
        if status == _PENDING:
            rows = [row for row in rows if row.status == _PENDING]
        elif status == "handled":
            rows = [row for row in rows if row.status != _PENDING]
        return [row.public() for row in sorted(rows, key=lambda item: item.created_at, reverse=True)]

    def known_bots(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for row in sorted(self.rows, key=lambda item: item.created_at):
            if row.bot_self_id:
                out[row.bot_self_id] = row.bot_label
        return out

    def delete(self, row_id: str) -> bool:
        kept = [row for row in self.rows if row.id != row_id]
        if len(kept) == len(self.rows):
            return False
        self._rows = kept
        self._save()
        return True

    def clear_handled(self) -> int:
        kept = [row for row in self.rows if row.status == _PENDING]
        removed = len(self.rows) - len(kept)
        if removed:
            self._rows = kept
            self._save()
        return removed

    def mark(self, row: RequestRow, *, ok: bool, approve: bool, handled_by: str, note: str) -> None:
        row.status = (_APPROVED if approve else _REJECTED) if ok else _FAILED
        row.handled_at = time.time()
        row.handled_by = handled_by
        row.note = note
        self._save()


request_store = RequestStore()


def master_user_ids() -> set[str]:
    try:
        masters = core_config.get_config("masters")
    except Exception as exc:
        logger.debug(f"[OneBotUID] 读取主人名单失败: {exc}")
        return set()
    if not isinstance(masters, (list, tuple, set)):
        return set()
    return {str(item).strip() for item in masters if str(item).strip()}


def auto_decision(event: ObEvent, settings: Settings) -> Optional[str]:
    """返回自动同意的理由；不需要自动处理时返回 None。"""
    if event.request_type == "friend" and settings.auto_approve_friend:
        return "按配置自动同意好友申请"
    if (
        event.request_type == "group"
        and event.sub_type == "invite"
        and settings.auto_approve_master_invite
        and sid(event.user_id) in master_user_ids()
    ):
        return "主人邀请入群，自动同意"
    return None


async def decide(
    row: RequestRow,
    api: Optional[OneBotApi],
    *,
    approve: bool,
    handled_by: str,
    note: str,
    reason: str = "",
) -> tuple[bool, str]:
    if not row.flag:
        message = "这条申请没有 flag，无法审批"
        request_store.mark(row, ok=False, approve=approve, handled_by=handled_by, note=message)
        return False, message
    if api is None:
        message = "找不到该 Bot 的在线连接，稍后重试"
        request_store.mark(row, ok=False, approve=approve, handled_by=handled_by, note=message)
        return False, message

    if row.kind == "friend":
        action = "set_friend_add_request"
        params: dict[str, object] = {"flag": row.flag, "approve": approve}
    else:
        action = "set_group_add_request"
        params = {
            "flag": row.flag,
            "sub_type": "invite",
            "approve": approve,
        }
        if not approve and reason:
            params["reason"] = reason

    resp = await api.call(action, params)
    if resp is None:
        message = "协议端没有响应，连接可能已断开"
    elif response_failed(resp):
        message = f"协议端返回失败: {resp.get('wording') or resp.get('message') or resp.get('retcode')}"
    else:
        message = note
        request_store.mark(row, ok=True, approve=approve, handled_by=handled_by, note=note)
        logger.info(f"[OneBotUID] {row.bot_label or row.bot_self_id} {message}（{row.id}）")
        return True, message

    request_store.mark(row, ok=False, approve=approve, handled_by=handled_by, note=message)
    logger.warning(f"[OneBotUID] {row.bot_label or row.bot_self_id} 审批失败: {message}（{row.id}）")
    return False, message


async def handle_request_event(
    event: ObEvent,
    api: OneBotApi,
    settings: Settings,
    *,
    bot_self_id: str,
) -> None:
    if event.post_type != "request":
        return
    is_friend = event.request_type == "friend"
    is_invite = event.request_type == "group" and event.sub_type == "invite"
    if not is_friend and not is_invite:
        return

    row = request_store.add(
        bot_self_id=bot_self_id,
        route_bot_id=settings.route_bot_id,
        bot_label=settings.label,
        kind=event.request_type,
        sub_type=event.sub_type,
        user_id=sid(event.user_id),
        group_id=sid(event.group_id),
        comment=event.comment,
        flag=sid(event.flag),
    )
    if row is None:
        return

    label = "好友申请" if is_friend else "入群邀请"
    logger.info(
        f"[OneBotUID] 收到{label}: bot={bot_self_id or settings.label} "
        f"user={row.user_id} group={row.group_id or '-'}"
    )

    reason = auto_decision(event, settings)
    if reason is None:
        return
    await decide(row, api, approve=True, handled_by="auto", note=reason)
