"""统一 Java 业务网关异步客户端。

封装 httpx.AsyncClient 连接池、Bearer Token 透传与 R<T>（{code, msg, data}）解包。
所有业务读写操作（运动、积分、签到、榜单、商品、优惠券、订单、秒杀、管理端）均经由本模块调用。
"""

from typing import Any

import httpx

from .config import settings


class GatewayError(RuntimeError):
    """调用 Java 业务网关失败（HTTP 错误、网络异常或业务 code != 200）。"""

    def __init__(self, message: str, status_code: int | None = None, biz_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.biz_code = biz_code


class GatewayClient:
    """面向悦动 Spring Cloud Gateway 的异步 HTTP 客户端。"""

    INTERNAL_SOURCE_HEADER = "X-Internal-Source-Token"

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float | None = None,
        internal_source_token: str | None = None,
    ) -> None:
        self._base_url = (base_url or settings.gateway_base_url).rstrip("/")
        self._timeout = timeout if timeout is not None else settings.gateway_timeout
        self._internal_source_token = internal_source_token
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                limits=httpx.Limits(
                    max_connections=max(20, int(settings.gateway_max_connections)),
                    max_keepalive_connections=max(10, int(settings.gateway_max_keepalive_connections)),
                ),
            )
        return self._client

    def _resolve_internal_source_token(self) -> str:
        raw = (
            self._internal_source_token
            if self._internal_source_token is not None
            else settings.gateway_internal_source_token
        )
        return (raw or "").strip()

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    async def request(
        self,
        method: str,
        path: str,
        token: str | None = None,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        """发起请求并解包统一响应体 R<T>，返回 data 字段。"""
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
            source_token = self._resolve_internal_source_token()
            if source_token:
                headers[self.INTERNAL_SOURCE_HEADER] = source_token

        clean_params = {k: v for k, v in (params or {}).items() if v is not None}
        client = self._get_client()
        try:
            response = await client.request(
                method.upper(),
                path,
                params=clean_params or None,
                json=json_body,
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise GatewayError(f"悦动业务网关不可达（{path}）：{exc}") from exc

        if response.status_code >= 400:
            detail = self._extract_error_msg(response)
            raise GatewayError(
                f"业务接口返回 HTTP {response.status_code}：{detail}",
                status_code=response.status_code,
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise GatewayError(f"业务接口返回非 JSON：{response.text[:200]}") from exc

        if isinstance(payload, dict) and "code" in payload:
            code = payload.get("code")
            if code != 200:
                raise GatewayError(
                    str(payload.get("msg") or f"业务失败（code={code}）"),
                    status_code=response.status_code,
                    biz_code=code if isinstance(code, int) else None,
                )
            return payload.get("data")
        return payload

    async def get(self, path: str, token: str | None = None, params: dict[str, Any] | None = None) -> Any:
        return await self.request("GET", path, token, params=params)

    async def post(
        self,
        path: str,
        token: str | None = None,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        return await self.request("POST", path, token, params=params, json_body=json_body)

    async def put(
        self,
        path: str,
        token: str | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        return await self.request("PUT", path, token, json_body=json_body)

    async def delete(self, path: str, token: str | None = None) -> Any:
        return await self.request("DELETE", path, token)

    async def ping(self) -> bool:
        """轻量探测网关可达性，供 /agent/health 使用。"""
        try:
            resp = await self._get_client().get("/actuator/health", timeout=2.0)
            return resp.status_code < 500
        except httpx.HTTPError:
            return False

    @staticmethod
    def _extract_error_msg(response: httpx.Response) -> str:
        try:
            body = response.json()
            if isinstance(body, dict):
                return str(body.get("msg") or body.get("message") or body.get("detail") or response.text[:200])
        except ValueError:
            pass
        return response.text[:200]


gateway_client = GatewayClient()
