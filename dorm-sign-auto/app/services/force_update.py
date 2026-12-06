# -*- coding: utf-8 -*-
"""services/force_update.py — 到点把 version.json 的 force 改成 true

为什么不直接在清单里写 force:true：
    那样等于「部署即强制更新」，而需求是先放一天，第二天再强制。
    nginx 的 /update/ 是静态目录，没有服务端逻辑，所以由本服务在到点后翻转。

安全设计：
    1) 只改 force 一个字段，其余字段原样保留
    2) 先写同目录临时文件再 os.replace，避免读到半截 JSON
    3) 首次改动前留一份 .bak
    4) 翻转失败只记日志，不影响主服务
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime

from app.core.config import settings
from app.services.subscription import FMT, TZ, now

logger = logging.getLogger("app.force_update")

_FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%d")

_warned = False


def target_at() -> datetime | None:
    raw = (settings.FORCE_UPDATE_AT or "").strip()
    if not raw:
        return None
    for fmt in _FORMATS:
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=TZ)
        except ValueError:
            continue
    logger.error("FORCE_UPDATE_AT 格式非法：%r，自动翻转已停用", raw)
    return None


def _write_atomic(path: str, data: dict) -> None:
    d = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=".version-", suffix=".json", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def apply_once(at: datetime | None = None) -> bool:
    """到点则翻转；返回 True 表示清单当前已是 force=true。"""
    global _warned
    begin = target_at()
    if begin is None:
        return False
    at = at or now()
    if at < begin:
        return False

    path = (settings.UPDATE_MANIFEST_PATH or "").strip()
    if not path or not os.path.exists(path):
        if not _warned:
            logger.warning("强制更新清单不存在：%r（到点也无法翻转）", path)
            _warned = True
        return False

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        logger.exception("读取清单失败：%s", path)
        return False

    if not isinstance(data, dict):
        logger.error("清单结构异常（非对象）：%s", path)
        return False

    if data.get("force") is True:
        return True

    try:
        bak = path + ".bak"
        if not os.path.exists(bak):
            with open(path, "rb") as src, open(bak, "wb") as dst:
                dst.write(src.read())
        data["force"] = True
        _write_atomic(path, data)
    except Exception:
        logger.exception("写回清单失败：%s", path)
        return False

    logger.warning("已到 %s，强制更新已开启（%s → force=true）",
                   begin.strftime(FMT), path)
    return True


async def start() -> "asyncio.Task | None":  # noqa: F821
    """挂后台任务：启动时先判一次，之后每 30 秒复查（跨零点也准）。"""
    import asyncio

    if target_at() is None:
        logger.info("FORCE_UPDATE_AT 未设置，强制更新开关不启用")
        return None

    async def _loop() -> None:
        while True:
            try:
                await asyncio.to_thread(apply_once)
            except Exception:
                logger.exception("强制更新检查失败")
            await asyncio.sleep(30)

    task = asyncio.create_task(_loop(), name="force-update")
    logger.info("强制更新开关已挂载，目标时间 %s", target_at().strftime(FMT) if target_at() else "—")
    return task
