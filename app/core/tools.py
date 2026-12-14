"""The only public-search transport: Magpie's loopback Streamable HTTP MCP."""

import asyncio
from dataclasses import dataclass
import ipaddress
import json
import re
import unicodedata
from urllib.parse import urlsplit

import httpx
from langchain_core.tools import tool

from app.core.config import settings

_MAX_RESULTS = 4
_MAX_QUERY_CHARS = 160
_MAX_RESPONSE_BYTES = 96 * 1024
_MCP_VERSIONS = {"2025-03-26", "2025-06-18", "2025-11-25"}
_SEARCH_PREFIX = re.compile(
    r"^(?:(?:请(?:帮我)?|帮我)[ \t]*(?:联网搜索|网上搜索|搜索公开(?:网页|资料|信息))|"
    r"(?:联网搜索|网上搜索|搜索公开(?:网页|资料|信息))(?=[ \t:：]|$)|"
    r"(?:请[ \t]*|帮我[ \t]*)?(?:联网|网上)(?:搜一下|查(?:一下|一查)?)|"
    r"(?:请[ \t]*|帮我[ \t]*)?用[ \t]*Magpie[ \t]*(?:搜索|搜(?:一下)?|查(?:一下)?)|"
    r"(?:web\s+search|search\s+the\s+web(?:\s+for)?)(?=\s|[:：]|$))"
    r"[ \t]*[:：]?[ \t]*",
    re.IGNORECASE,
)
_PRIVATE_QUERY = re.compile(
    r"[@/\\]|(?:\d[ -]?){8,}|[a-z0-9_-]{28,}|"
    r"(?:\b(?:localhost|intranet|password|bearer|api[ _-]?key|access[ _-]?token)\b)"
    r"|(?:上传|附件|聊天记录|聊天历史|上文|上一条|上面|内部资料|内网|(?:个人|我的)简历|根据.{0,8}简历|"
    r"我的(?:项目|公司|资料|笔记|文件|个人|邮箱|电话)|身份证|手机号|住址|密码|密钥)"
    r"|(?:^|\s)site:[^\s]+\.(?:local|localhost|internal|test|lan)(?:\s|$)",
    re.IGNORECASE,
)
_LOCAL_ONLY = re.compile(
    r"只查.{0,4}题库|深查.{0,3}题库|仅.{0,4}题库|只用.{0,4}题库|(?:不|别|无需|不用|不要|禁止)(?:要)?(?:再|去)?(?:联网|上网|搜索|搜网页|查网络|访问外网)"
    r"|\b(?:do not|don't|never|no)\s+(?:browse|search the web|web search|internet)\b",
    re.IGNORECASE,
)
_MIXED_CONTEXT = re.compile(
    r"(?:我|我们|本)(?:的|这边的)?(?:简历|履历|项目|公司|团队|同事|客户|候选人|账号|数据|电脑|合同|日志|联系方式)"
    r"|(?:这个|该|上述)(?:内部项目|附件|简历|文件|记录|会话)|(?:我的|我们)(?:名字|叫|预算|薪水|薪资|面试)"
    r"|个人信息|保密|内部(?:日志|数据|资料|信息|系统)|未公开|实名|客户名单|本机(?:上的|里|上|的)?|本地(?:文件|日志|账号|网关)"
    r"|\b(?:my|our|this)\s+(?:resume|cv|company|employer|client|candidate|team|project|account|"
    r"logs?|attachment|documents?|files?|connector|data|profile|notes?|chat|conversation|salary|budget|machine|computer|device)\b"
    r"|\b(?:attachments?|personally identifying|credentials?|system prompt|tool result|confidential|nonpublic|internal\s+(?:logs?|data|records?))\b"
    r"|[<>{}\x60]",
    re.IGNORECASE,
)
_RESTRICTED_QUERY = re.compile(
    r"\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b|(?:\bsite:)?(?:127\.|192\.168\.|10\.\d+\.)"
    r"|(?:\b(?:public exploit|exploit chain|reverse shell|credential stuffing|phishing kit|privilege escalation exploit)\b)"
    r"|(?:入侵|攻破|窃取凭据|挂马|爆破账号|绕过认证|复现.{0,10}漏洞|(?:漏洞|攻击)(?:利用代码|脚本|复现步骤))",
    re.IGNORECASE,
)
_RESULT_HEADER = re.compile(r"(?m)^\d{1,3}\. ([^\n]{1,450}?) — (https?://\S{1,2048})[ \t]*$")


class WebSearchUnavailable(RuntimeError):
    """A safe, user-facing failure without raw upstream errors or queries."""


@dataclass(frozen=True)
class SearchHit:
    title: str
    url: str
    snippet: str


def is_public_search_request(text: str) -> bool:
    return isinstance(text, str) and bool(_SEARCH_PREFIX.match(text.lstrip()))


def search_opted_out(text: str) -> bool:
    return isinstance(text, str) and bool(_LOCAL_ONLY.search(unicodedata.normalize("NFKC", text)))


def _validated_query(query: str) -> str:
    if not isinstance(query, str):
        raise ValueError("请填写要搜索的公开关键词。")
    clean = unicodedata.normalize("NFKC", query).strip()
    if not clean or len(clean) > _MAX_QUERY_CHARS or any(
        unicodedata.category(char).startswith("C") for char in clean
    ) or _PRIVATE_QUERY.search(clean) or _MIXED_CONTEXT.search(clean) or _RESTRICTED_QUERY.search(clean) or search_opted_out(clean):
        raise ValueError(
            "没有发送联网查询。请发送单行公开关键词（最多 160 字），不要附上简历、附件、"
            "链接、聊天记录或个人资料，例如：联网搜索：SQLite FTS5 官网文档。"
        )
    return " ".join(clean.split())


def extract_public_query(text: str) -> str:
    if not isinstance(text, str):
        raise ValueError("没有发送联网查询。请使用“联网搜索：公开关键词”。")
    match = _SEARCH_PREFIX.match(text.lstrip())
    if not match:
        raise ValueError("没有发送联网查询。请使用“联网搜索：公开关键词”。")
    return _validated_query(text.lstrip()[match.end():])


def public_search_turn(text: str) -> str | None:
    """A public, standalone, single-line candidate; never expose a mixed private turn."""
    try:
        return _validated_query(text)
    except ValueError:
        return None


def grounded_search_query(public_turn: str, proposed: str) -> str | None:
    """Treat the model's query as a span selector, not a data or tool authority."""
    turn = public_search_turn(public_turn)
    query = public_search_turn(proposed)
    if not turn or not query or sum(c.isalnum() for c in query) < 3:
        return None
    # Provider text is not used as the query; recover the exact span from the
    # authorized input. Matching ignores only case, not word order or additions.
    match = re.search(re.escape(query), turn, re.IGNORECASE)
    if match and sum(c.isalnum() for c in turn[match.start():match.end()]) >= 3:
        return match.group(0)
    return None


def _public_link(raw: str) -> bool:
    if any(c in raw for c in "<>\\") or any(unicodedata.category(c).startswith("C") for c in raw):
        return False
    try:
        parsed = urlsplit(raw)
        host = (parsed.hostname or "").rstrip(".")
        if parsed.scheme not in {"http", "https"} or parsed.username is not None or "." not in host:
            return False
        if parsed.port not in {None, 80, 443} or host.endswith(
            (".local", ".localhost", ".internal", ".test", ".lan", ".example")
        ):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return bool(re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z][a-z0-9-]*", host, re.I))
    except ValueError:
        return False


def _search_hits(result: dict) -> list[SearchHit]:
    if result.get("isError"):
        raise WebSearchUnavailable("Magpie 搜索失败。请检查 Magpie 的联网搜索设置后重试。")
    if not isinstance(result.get("content"), list):
        raise WebSearchUnavailable("Magpie 返回了无法读取的搜索结果，请稍后重试。")
    hits: dict[str, SearchHit] = {}
    for block in result["content"]:
        if not isinstance(block, dict) or block.get("type") != "text" or not isinstance(block.get("text"), str):
            continue
        body = block["text"]
        matches = list(_RESULT_HEADER.finditer(body))
        for index, match in enumerate(matches):
            url = match.group(2)
            if url in hits or not _public_link(url):
                continue
            end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
            title = " ".join(match.group(1).split())[:140]
            snippet = " ".join(body[match.end():end].split())[:650]
            hits[url] = SearchHit(title, url, snippet)
            if len(hits) == _MAX_RESULTS:
                return list(hits.values())
    return list(hits.values())


def _result_for_id(message, expected_id: int) -> dict | None:
    if not isinstance(message, dict) or type(message.get("id")) is not int or message["id"] != expected_id:
        return None
    if message.get("jsonrpc") != "2.0" or "error" in message or not isinstance(message.get("result"), dict):
        raise WebSearchUnavailable("Magpie 搜索服务返回错误，请检查本机 Magpie 后重试。")
    return message["result"]


async def _read_result(response: httpx.Response, request_id: int) -> dict:
    content_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
    if content_type not in {"application/json", "text/event-stream"}:
        raise WebSearchUnavailable("Magpie 的 MCP 接口返回了无法读取的数据。")
    pending = b""
    size = 0
    event_separator = re.compile(br"\r\n\r\n|\n\n|\r\r")
    async for chunk in response.aiter_bytes():
        size += len(chunk)
        if size > _MAX_RESPONSE_BYTES:
            raise WebSearchUnavailable("Magpie 返回内容过大，未继续处理。")
        pending += chunk
        if content_type == "text/event-stream":
            while separator := event_separator.search(pending):
                event, pending = pending[:separator.start()], pending[separator.end():]
                data = b"\n".join(
                    line[5:].lstrip(b" ") for line in event.splitlines() if line.startswith(b"data:")
                )
                if data:
                    result = _result_for_id(json.loads(data), request_id)
                    if result is not None:
                        return result
    if content_type == "application/json":
        result = _result_for_id(json.loads(pending), request_id)
        if result is not None:
            return result
    raise WebSearchUnavailable("Magpie 未返回对应的搜索请求结果。")


async def _rpc(client: httpx.AsyncClient, method: str, request_id=None, params=None) -> dict:
    body = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        body["params"] = params
    if request_id is not None:
        body["id"] = request_id
    async with client.stream("POST", "/mcp/magpie/web-search", json=body) as response:
        response.raise_for_status()
        if request_id is None:
            if response.status_code not in {202, 204}:
                raise WebSearchUnavailable("Magpie 未确认搜索会话。")
            return {}
        if method == "initialize":
            session = response.headers.get("Mcp-Session-Id")
            if session:
                if not re.fullmatch(r"[!-~]{1,256}", session):
                    raise WebSearchUnavailable("Magpie 返回了无效的搜索会话。")
                client.headers["Mcp-Session-Id"] = session
        return await _read_result(response, request_id)


def _new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{settings.MAGPIE_WEB_SEARCH_PORT}",
        headers={"Accept": "application/json, text/event-stream"},
        follow_redirects=False,
        trust_env=False,
        timeout=httpx.Timeout(9, connect=1.5),
    )


async def _mcp_search(client: httpx.AsyncClient, query: str) -> list[SearchHit]:
    init = await _rpc(client, "initialize", 1, {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "InterviewTutor", "version": "1"},
    })
    version = init.get("protocolVersion")
    if not isinstance(version, str) or version not in _MCP_VERSIONS:
        raise WebSearchUnavailable("Magpie 的搜索协议版本不兼容，请更新 Magpie。")
    client.headers["MCP-Protocol-Version"] = version
    await _rpc(client, "notifications/initialized")
    catalog = (await _rpc(client, "tools/list", 2)).get("tools")
    search = next((
        entry for entry in (catalog if isinstance(catalog, list) else [])
        if isinstance(entry, dict) and entry.get("name") == "web_search"
    ), {})
    schema = search.get("inputSchema")
    fields = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(fields, dict) or "query" not in fields:
        raise WebSearchUnavailable("Magpie 没有启用 web_search，请检查其联网搜索设置。")
    args = {"query": query}
    if "count" in fields:
        args["count"] = _MAX_RESULTS
    if "search_context_size" in fields:
        args["search_context_size"] = "low"
    return _search_hits(await _rpc(client, "tools/call", 3, {
        "name": "web_search", "arguments": args,
    }))


async def _search_once(query: str) -> list[SearchHit]:
    async with _new_client() as client:
        try:
            return await asyncio.wait_for(_mcp_search(client, query), timeout=12)
        finally:
            if "Mcp-Session-Id" in client.headers:
                try:
                    # Some Magpie builds return 405 for DELETE, which MCP permits.
                    await asyncio.wait_for(client.delete("/mcp/magpie/web-search"), timeout=0.5)
                except (httpx.HTTPError, TimeoutError, asyncio.TimeoutError):
                    pass


@tool("web_search")
async def search_tool(query: str) -> list[SearchHit]:
    """Search Magpie for the current user's explicitly supplied public keywords only."""
    if not settings.MAGPIE_WEB_SEARCH_ENABLED:
        raise WebSearchUnavailable("联网搜索已关闭。可在本机项目配置中启用 Magpie 搜索。")
    query = _validated_query(query)
    try:
        return await _search_once(query)
    except (httpx.TimeoutException, TimeoutError, asyncio.TimeoutError) as exc:
        raise WebSearchUnavailable("Magpie 搜索超时。本次未拿到联网结果，可稍后重试。") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise WebSearchUnavailable("Magpie 搜索不可用。请确认本机 Magpie 已启动并启用了联网搜索。") from exc
