from __future__ import annotations

import json
from typing import Any

from mcp.server.fastmcp import FastMCP

import app as webapp


MCP_WRITE_ENABLED = True

mcp = FastMCP(
    "experiment-log-system",
    instructions=(
        "试验日志记录系统临时 MCP 服务。当前用于联调 Agent 读写日志；"
        "edit_log 为临时写入工具，后续应关闭或改为正式鉴权。"
    ),
    log_level="WARNING",
)


def ensure_write_enabled() -> None:
    if not MCP_WRITE_ENABLED:
        raise ValueError("临时 MCP 写入能力已关闭")


def list_logs_data(limit: int = 20) -> dict[str, Any]:
    limit = max(1, min(int(limit or 20), 100))
    with webapp.get_db() as conn:
        rows = conn.execute(
            """
            SELECT logs.*, owner.name AS owner_name, creator.name AS creator_name
            FROM logs
            JOIN users owner ON owner.id = logs.owner_id
            JOIN users creator ON creator.id = logs.creator_id
            ORDER BY logs.updated_at DESC, logs.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    logs = [
        webapp.log_to_api(webapp.row_to_log(row) | {"owner_name": row["owner_name"], "creator_name": row["creator_name"]})
        for row in rows
    ]
    return {"logs": logs}


def get_log_data(log_id: int) -> dict[str, Any]:
    return {"log": webapp.log_to_api(webapp.log_with_names(int(log_id)))}


def edit_log_data(log_id: int, fields: dict[str, Any], owner_id: int | None = None) -> dict[str, Any]:
    ensure_write_enabled()
    if not isinstance(fields, dict):
        raise ValueError("fields 必须是对象")
    log = webapp.get_log_for_action(int(log_id))
    payload = {
        "owner_id": owner_id if owner_id is not None else log["owner_id"],
        "fields": fields,
    }
    form, next_owner_id = webapp.api_form_from_log_payload(log, payload)
    errors = webapp.validate_log_form(log["log_type"], form)
    if errors:
        raise ValueError("；".join(errors))
    next_fields = webapp.build_log_payload(log["log_type"], form)
    with webapp.get_db() as conn:
        conn.execute(
            """
            UPDATE logs
            SET title = ?, owner_id = ?, fields_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                webapp.title_from(log["log_type"], next_fields),
                next_owner_id,
                json.dumps(next_fields, ensure_ascii=False),
                webapp.now_text(),
                int(log_id),
            ),
        )
    return {"status": "ok", "log": webapp.log_to_api(webapp.log_with_names(int(log_id)))}


@mcp.tool()
def list_logs(limit: int = 20) -> dict[str, Any]:
    """列出试验日志。limit 范围 1-100。"""
    return list_logs_data(limit)


@mcp.tool()
def get_log(log_id: int) -> dict[str, Any]:
    """读取单条试验日志。"""
    return get_log_data(log_id)


@mcp.tool()
def edit_log(log_id: int, fields: dict[str, Any], owner_id: int | None = None) -> dict[str, Any]:
    """编辑单条试验日志。未提供的字段保持原值；临时开放，后续会关闭或改为正式鉴权。"""
    return edit_log_data(log_id, fields, owner_id)


def main() -> None:
    webapp.init_db()
    mcp.run()


if __name__ == "__main__":
    main()
