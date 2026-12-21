import json
from typing import Any, Optional
from pathlib import Path
from dataclasses import dataclass

from gsuid_core.logger import logger
from gsuid_core.data_store import get_res_path

STORE_PATH = get_res_path("OneBotUID") / "groups.json"


@dataclass
class GroupConfig:
    enabled: bool = True
    forward_prefix: str = ""
    name: str = ""

    def public(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "forward_prefix": self.forward_prefix,
            "name": self.name,
        }


def _load_groups(path: Path) -> dict[str, GroupConfig]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning(f"[OneBotUID] 群组配置读取失败，已按空配置处理: {exc}")
        return {}
    groups = raw.get("groups") if isinstance(raw, dict) else None
    if not isinstance(groups, dict):
        return {}
    result: dict[str, GroupConfig] = {}
    for group_id, item in groups.items():
        if not isinstance(item, dict):
            continue
        gid = str(group_id).strip()
        if not gid:
            continue
        enabled = item.get("enabled")
        forward_prefix = item.get("forward_prefix")
        name = item.get("name")
        result[gid] = GroupConfig(
            enabled=enabled if isinstance(enabled, bool) else True,
            forward_prefix=forward_prefix if isinstance(forward_prefix, str) else "",
            name=name if isinstance(name, str) else "",
        )
    return result


class GroupStore:
    def __init__(self, path: Path = STORE_PATH) -> None:
        self._path = path
        self._groups: Optional[dict[str, GroupConfig]] = None
        self._mtime = 0.0

    def _ensure(self) -> dict[str, GroupConfig]:
        try:
            mtime = self._path.stat().st_mtime
        except OSError:
            mtime = 0.0
        if self._groups is None or mtime != self._mtime:
            self._groups = _load_groups(self._path)
            self._mtime = mtime
        return self._groups

    def _save(self) -> None:
        groups = self._groups or {}
        payload = {
            "groups": {
                gid: {
                    "enabled": cfg.enabled,
                    "forward_prefix": cfg.forward_prefix,
                    "name": cfg.name,
                }
                for gid, cfg in groups.items()
            }
        }
        tmp = self._path.with_name(self._path.name + ".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
            tmp.replace(self._path)
            self._mtime = self._path.stat().st_mtime
        except OSError as exc:
            logger.warning(f"[OneBotUID] 群组配置写入失败: {exc}")

    def items(self) -> list[tuple[str, GroupConfig]]:
        return list(self._ensure().items())

    def get(self, group_id: str) -> GroupConfig:
        return self._ensure().get(group_id, GroupConfig())

    def is_enabled(self, group_id: str) -> bool:
        return self.get(group_id).enabled

    def forward_prefix(self, group_id: str) -> str:
        return self.get(group_id).forward_prefix

    def update(
        self,
        group_id: str,
        *,
        enabled: Optional[bool] = None,
        forward_prefix: Optional[str] = None,
        name: Optional[str] = None,
    ) -> GroupConfig:
        groups = self._ensure()
        cfg = groups.get(group_id, GroupConfig())
        if enabled is not None:
            cfg.enabled = enabled
        if forward_prefix is not None:
            cfg.forward_prefix = forward_prefix
        if name is not None and name:
            cfg.name = name
        groups[group_id] = cfg
        self._save()
        return cfg

    def bulk_update(self, group_ids: list[str], enabled: bool) -> int:
        groups = self._ensure()
        updated = 0
        for group_id in group_ids:
            gid = str(group_id).strip()
            if not gid:
                continue
            cfg = groups.get(gid, GroupConfig())
            cfg.enabled = enabled
            groups[gid] = cfg
            updated += 1
        if updated:
            self._save()
        return updated

    def remember_names(self, names: dict[str, str]) -> None:
        groups = self._ensure()
        changed = False
        for group_id, name in names.items():
            if not name:
                continue
            cfg = groups.get(group_id)
            if cfg is None:
                continue
            if cfg.name != name:
                cfg.name = name
                changed = True
        if changed:
            self._save()


group_store = GroupStore()
