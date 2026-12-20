"""The dedicated voice thread's sole MCP tool: hand off a shopping request."""

import argparse
import json
from pathlib import Path
import sys
import time
from typing import Literal
import unicodedata

from .bridge import BARE_BUY, ORDER
from .jobs import Jobs


SERVER = "voice_shopping"
TOOL = "request_comparison"


def settings(workspace, db):
    return {"command": str(Path(sys.executable).absolute()),
            "args": ["-E", "-m", "xiao_bridge.shopping_mcp", "--db", str(Path(db).resolve())],
            "cwd": str(Path(workspace).resolve()), "enabled": True}


def override(workspace, db):
    values = settings(workspace, db)
    return [part for key, value in values.items() for part in
            ("-c", f"mcp_servers.{SERVER}.{key}={json.dumps(value, ensure_ascii=False)}")] + [
                "-c", f'mcp_servers.{SERVER}.tools.{TOOL}.approval_mode="approve"']


def request(jobs, product, variant="", quantity=1, platforms=None, *, now=None, _purchase=False):
    labels = {"taobao": "淘宝天猫", "jd": "京东", "pdd": "拼多多"}
    if platforms is None:
        platforms = list(labels)
    if (not isinstance(product, str) or not product.strip() or len(product) > 100
            or not isinstance(variant, str) or len(variant) > 70 or type(quantity) is not int
            or not 1 <= quantity <= 10 or not isinstance(platforms, list) or not platforms
            or any(not isinstance(item, str) or item not in labels for item in platforms)
            or len(set(platforms)) != len(platforms)
            or any(unicodedata.category(c).startswith("C") for c in product + variant)):
        return {"status": "needs_details", "message": "请确认商品名称、规格或件数，再提交比价。"}
    product = product.strip()
    variant = variant.strip()
    if (product in {"东西", "商品", "这个", "那个", "这个东西", "某个商品"}
            or BARE_BUY.fullmatch(product) or ORDER.search(product + variant)):
        return {"status": "needs_details", "message": "请提供具体商品；此接口不下单、不付款。"}
    if not variant and ("大疆" in product or "dji" in product.casefold()):
        if ("action6" in "".join(product.casefold().split()) and
                not any(word in product for word in ("套装", "版", "畅拍", "裸机", "机身", "二手"))):
            variant = "全新标准套装"
    query = (f"商品：{product}；规格：{variant or '未指定'}；数量：{quantity}；"
             f"平台：{'、'.join(labels[name] for name in platforms)}。"
             + ("已明确要求购买，付款不授权。" if _purchase else "仅核对报价，不购买。"))
    return jobs.submit_from_model(query, time.time() if now is None else now, purchase=_purchase,
                                  request={"model": product, "variant": variant or "未指定",
                                           "quantity": quantity, "platforms": platforms})


def main(argv=None):
    from mcp.server.fastmcp import FastMCP
    from pydantic import Field

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    args = parser.parse_args(argv)
    jobs = Jobs(args.db)
    mcp = FastMCP(SERVER, instructions="把购物任务交给小爱购物专用会话，本工具不直接访问商城或付款。")

    @mcp.tool(name=TOOL, annotations={"title": "转交购物助手", "readOnlyHint": False,
                                      "destructiveHint": False, "idempotentHint": True,
                                      "openWorldHint": False})
    def request_comparison(
        product: str = Field(min_length=1, max_length=100, description="具体商品名称和型号，不写操作指令，如小米17。"),
        variant: str = Field(default="", max_length=70, description="颜色、容量或规格；未指定可以留空。"),
        quantity: int = Field(default=1, ge=1, le=10, description="需要核价的件数；默认一件。"),
        platforms: list[str] | None = Field(default=None, description="仅限 taobao、jd、pdd；未指定时三家都比。"),
        intent: Literal["quote", "purchase"] = Field(default="quote", description="仅在用户本轮明确要求买或下单时选 purchase，否则 quote。"),
    ) -> dict:
        """当用户想买某件商品、比较平台或查实时价格时，提交本机购物比价模块。

        只创建本地购物请求。只有商品明确才能用；问已有任务的进度不重复调用。
        queued 代表已交给购物会话排队，不代表已经在商城查价或下单。
        """
        return request(jobs, product, variant, quantity, platforms, _purchase=intent == "purchase")

    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
