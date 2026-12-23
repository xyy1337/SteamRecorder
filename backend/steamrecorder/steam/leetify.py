"""Leetify 公开 API 客户端：玩家资料与 CS2 比赛历史。

Key 申请：https://leetify.com/app/developer 。只放在 Authorization: Bearer 头里，不进 URL 和日志。
接口文档约定：60 次/分钟、10,000 次/天，响应可以缓存（这里直接入库，不重复请求）。
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

log = logging.getLogger(__name__)
BASE = "https://api-public.cs-prod.leetify.com"
PUBLIC = "https://api.cs-prod.leetify.com"  # 网页用的公开接口（不需要 Key）
PROBE_ID = "76561197960287930"  # Steam 文档里的示例账号，只用来验证 Key


class LeetifyError(RuntimeError):
    """暂时性或未知错误：不能据此推断资料有变化。"""


class LeetifyKeyInvalid(LeetifyError):
    """Key 不对或已失效。"""


class LeetifyPlayerNotFound(LeetifyError):
    """Leetify 没有收录这个玩家。"""


class LeetifyRateLimited(LeetifyError):
    def __init__(self, message: str, retry_after: float) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class LeetifyClient:
    def __init__(self, api_key: str = "", *, transport: httpx.AsyncBaseTransport | None = None, retries: int = 1,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None:
        self._http = httpx.AsyncClient(
            base_url=BASE, timeout=15, transport=transport,
            headers={"User-Agent": "steamrecorder", "Accept": "application/json"},
        )
        self._public = httpx.AsyncClient(
            timeout=15, transport=transport,
            headers={"User-Agent": "steamrecorder", "Accept": "application/json"},
        )
        self.transport = transport
        self._retries, self._sleep = retries, sleep
        self.set_key(api_key)

    def set_key(self, api_key: str) -> None:
        self.has_key = bool(api_key)
        if api_key:
            self._http.headers["Authorization"] = f"Bearer {api_key}"
        else:
            self._http.headers.pop("Authorization", None)

    async def close(self) -> None:
        await self._http.aclose()
        await self._public.aclose()

    async def _get(self, path: str, params: dict[str, str], *, key: str | None = None) -> Any:
        headers = {"Authorization": f"Bearer {key}"} if key is not None else None
        for attempt in range(self._retries + 1):
            last = attempt == self._retries
            try:
                resp = await self._http.get(path, params=params, headers=headers)
            except httpx.TransportError as exc:
                if last:
                    raise LeetifyError(f"Leetify: 网络错误 {type(exc).__name__}") from None
                await self._sleep(1.5 * 2**attempt)
                continue
            code = resp.status_code
            if code == 200:
                try:
                    return resp.json()
                except ValueError:
                    raise LeetifyError("Leetify: 返回的不是 JSON") from None
            if code in (401, 403):
                raise LeetifyKeyInvalid("Leetify API Key 不对或已失效")
            if code == 404:
                raise LeetifyPlayerNotFound("Leetify 上没有这个玩家的数据")
            if code == 429:
                try:
                    retry_after = max(1.0, float(resp.headers.get("Retry-After", "")))
                except ValueError:
                    retry_after = 60.0
                raise LeetifyRateLimited("Leetify: 请求过于频繁", retry_after)
            if code >= 500 and not last:
                await self._sleep(1.5 * 2**attempt)
                continue
            raise LeetifyError(f"Leetify: HTTP {code}")
        raise LeetifyError("Leetify: 请求失败")

    async def validate_key(self, key: str) -> None:
        """用 /v3/profile 验证 Key。Key 有效但示例账号没收录时抛 LeetifyPlayerNotFound，也算有效。"""
        await self._get("/v3/profile", {"steam64_id": PROBE_ID}, key=key)

    async def profile(self, steamid: str) -> dict[str, Any]:
        data = await self._get("/v3/profile", {"steam64_id": steamid})
        return data if isinstance(data, dict) else {}

    async def matches(self, steamid: str) -> list[dict[str, Any]]:
        """最近（最多约 100 场）比赛，每场带全部玩家的数据。"""
        data = await self._get("/v3/profile/matches", {"steam64_id": steamid})
        return data if isinstance(data, list) else []

    async def sidebar_ranks(self, steamid: str) -> dict[str, Any]:
        """Leetify 网页用的公开接口：完美平台段位、FACEIT ELO 等（/v3/profile 里没有）。

        拿不到就返回空字典，不影响主流程。
        """
        try:
            resp = await self._public.get(f"{PUBLIC}/api/profile/{steamid}/sidebar-games")
            if resp.status_code != 200:
                return {}
            data = resp.json()
        except (httpx.TransportError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        out: dict[str, Any] = {}
        for row in data.get("ranks") or []:
            if not isinstance(row, dict) or row.get("mapName") or row.get("latest") is None:
                continue
            if row.get("dataSource") == "perfect_world_arena":
                out["perfect_world"] = row["latest"]
            elif row.get("dataSource") == "faceit":
                out["faceit"] = row["latest"]
        elo = ((data.get("platforms") or {}).get("faceit") or {}).get("latestElo")
        if elo is not None:
            out["faceit_elo"] = elo
        return out

    async def match_history(self, steamid: str) -> list[dict[str, Any]]:
        """Leetify 网页用的公开接口：最近 30 场比赛的段位。拿不到就返回空列表。"""
        try:
            resp = await self._public.get(f"{PUBLIC}/api/profile/{steamid}/match-history")
            if resp.status_code != 200:
                return []
            data = resp.json()
        except (httpx.TransportError, ValueError):
            return []
        games = data.get("games") if isinstance(data, dict) else None
        return games if isinstance(games, list) else []

    async def game_rank(self, steamid: str, match_id: str) -> dict[str, Any] | None:
        """Leetify 网页公开接口：某场比赛里这个玩家的段位（不需要 Key）。"""
        try:
            resp = await self._public.get(f"{PUBLIC}/api/games/{match_id}")
            if resp.status_code != 200:
                return None
            data = resp.json()
        except (httpx.TransportError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        if data.get("dataSource") == "perfect_world_arena":
            for p in data.get("perfectWorldGameStats") or []:
                if isinstance(p, dict) and p.get("steam64Id") == steamid:
                    return {"rank": p.get("score"), "rank_type": None}
            return None
        for p in data.get("matchmakingGameStats") or []:
            if isinstance(p, dict) and p.get("steam64Id") == steamid and (p.get("rank") is not None or p.get("rankType") is not None):
                return {"rank": p.get("rank"), "rank_type": p.get("rankType")}
        return None
