from __future__ import annotations

import json
import sqlite3
import shutil
import uuid
import zipfile
import base64
import re
from datetime import datetime
from html import escape
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, parse_qsl, quote, urlencode, urlsplit, urlunsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "app.db"
COMMENT_ATTACHMENTS_DIR = DATA_DIR / "comment_attachments"
PROCESS_IMAGES_DIR = DATA_DIR / "process_images"
DATA_FILES_DIR = DATA_DIR / "data_files"
MAX_DATA_FILE_SIZE = 500 * 1024 * 1024
MAX_DAILY_UPLOADS = 20
TEMP_AGENT_WRITE_API_ENABLED = True
AGENT_API_USER_ID = 6

COMMENT_ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
PROCESS_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
DATA_FILES_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="试验日志记录系统")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
app.mount("/comment-attachments", StaticFiles(directory=COMMENT_ATTACHMENTS_DIR), name="comment_attachments")
app.mount("/process-images", StaticFiles(directory=PROCESS_IMAGES_DIR), name="process_images")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


USERS = [
    {"id": 1, "name": "用户1", "role": "user"},
    {"id": 2, "name": "用户2", "role": "user"},
    {"id": 3, "name": "用户3", "role": "user"},
    {"id": 4, "name": "用户4", "role": "user"},
    {"id": 5, "name": "管理员", "role": "admin"},
    {"id": 6, "name": "Agent", "role": "agent"},
]

LOG_TYPES = {
    "uav": {
        "label": "无人机飞行日志",
        "brief": [
            ("flight_date", "飞行日期", "date"),
            ("purpose", "试验目的", "textarea"),
            ("takeoff_time", "起飞时间", "time"),
            ("landing_time", "降落时间", "time"),
            ("operation_done", "是否作业", "select_yes_no"),
            ("weather_environment", "飞行气象环境条件", "textarea"),
            ("initial_result", "初步结果", "textarea"),
        ],
        "optional": [
            ("operation_status", "作业情况", "textarea"),
            ("operation_method", "作业手段", "select_operation_method"),
            ("operation_start_time", "作业开始时间", "time"),
            ("operation_end_time", "作业结束时间", "time"),
            ("cloud_base_height", "云底高度", "text"),
            ("zero_degree_height", "0℃层高度", "text"),
            ("entered_cloud", "是否入云", "select_yes_no"),
            ("process_record", "过程记录", "textarea"),
            ("review", "飞行复盘", "textarea"),
        ],
    },
    "sound_wave": {
        "label": "声波作业日志",
        "brief": [
            ("date", "日期", "date"),
            ("purpose", "试验目的", "textarea"),
            ("weather_type", "作业天气类型", "text"),
            ("operation_status", "作业情况", "textarea"),
            ("observation_status", "观测情况", "textarea"),
            ("initial_result", "初步结果", "textarea"),
        ],
        "optional": [
            ("frequency", "频率", "text"),
            ("period", "时段", "text"),
            ("sound_pressure_1m", "@1m声压级", "text"),
            ("cloud_base_height_before", "作业前云底高度", "text"),
            ("cloud_thickness", "云层厚度", "text"),
            ("ground_wind_speed", "地面风速", "text"),
            ("process_record", "过程记录", "textarea"),
            ("review", "试验复盘", "textarea"),
        ],
    },
}

WIDE_FIELDS = {"initial_result", "process_record", "review"}
OPERATION_DEPENDENT_FIELDS = {"operation_method", "operation_start_time", "operation_end_time"}
OPERATION_METHOD_OPTIONS = ["暖云焰条（长）", "暖云焰条（短）", "冷云焰条（长）", "冷云焰条（短）", "声波发生器", "吸湿剂粉剂", "其他"]
CUSTOM_LOG_TYPE = "custom"
TEMPLATE_CONTROL_TYPES = {
    "heading": "标题",
    "text": "单行文本框",
    "textarea": "多行文本框",
    "richtext": "富文本框",
    "select": "下拉框",
    "radio": "单选框",
    "date": "日期",
    "time": "时间",
    "table": "表格",
    "note": "说明文字",
    "divider": "分隔线",
}
DATA_CONTROL_TYPES = {"text", "textarea", "richtext", "select", "radio", "date", "time", "table"}


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_db() -> sqlite3.Connection:
    DATA_DIR.mkdir(exist_ok=True)
    COMMENT_ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
    PROCESS_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    DATA_FILES_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                role TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                log_type TEXT NOT NULL,
                title TEXT NOT NULL,
                creator_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                fields_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                log_id INTEGER NOT NULL,
                parent_id INTEGER,
                author_id INTEGER NOT NULL,
                content TEXT NOT NULL,
                mention_user_id INTEGER,
                created_at TEXT NOT NULL,
                FOREIGN KEY(log_id) REFERENCES logs(id) ON DELETE CASCADE,
                FOREIGN KEY(parent_id) REFERENCES comments(id) ON DELETE CASCADE
            )
            """
        )
        comment_columns = {row["name"] for row in conn.execute("PRAGMA table_info(comments)").fetchall()}
        if "edited_at" not in comment_columns:
            conn.execute("ALTER TABLE comments ADD COLUMN edited_at TEXT")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS comment_attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                comment_id INTEGER NOT NULL,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                size INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(comment_id) REFERENCES comments(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS comment_reads (
                comment_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                read_at TEXT NOT NULL,
                PRIMARY KEY(comment_id, user_id),
                FOREIGN KEY(comment_id) REFERENCES comments(id) ON DELETE CASCADE,
                FOREIGN KEY(user_id) REFERENCES users(id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS data_files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                log_id INTEGER,
                uploader_id INTEGER NOT NULL,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                size INTEGER NOT NULL,
                content_type TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(log_id) REFERENCES logs(id) ON DELETE SET NULL,
                FOREIGN KEY(uploader_id) REFERENCES users(id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                author_id INTEGER NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(author_id) REFERENCES users(id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS log_templates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                schema_json TEXT NOT NULL,
                creator_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(creator_id) REFERENCES users(id)
            )
            """
        )
        for user in USERS:
            conn.execute(
                """
                INSERT INTO users (id, name, role)
                VALUES (:id, :name, :role)
                ON CONFLICT(id) DO UPDATE SET name = excluded.name, role = excluded.role
                """,
                user,
            )
        migrate_process_record_images(conn)
        sanitize_existing_process_records(conn)


@app.on_event("startup")
def startup() -> None:
    init_db()


def row_to_user(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row else None


def row_to_log(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    data["fields"] = json.loads(data.pop("fields_json") or "{}")
    if data["log_type"] == CUSTOM_LOG_TYPE:
        data["type_label"] = custom_template_name_from_fields(data["fields"])
    else:
        data["type_label"] = LOG_TYPES[data["log_type"]]["label"]
    return data


def log_to_api(log: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": log["id"],
        "log_type": log["log_type"],
        "type_label": log["type_label"],
        "title": log["title"],
        "creator_id": log["creator_id"],
        "creator_name": log.get("creator_name"),
        "owner_id": log["owner_id"],
        "owner_name": log.get("owner_name"),
        "fields": log["fields"],
        "created_at": log["created_at"],
        "updated_at": log["updated_at"],
    }


def row_to_comment(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row) | {"attachments": [], "replies": []}


def get_user(user_id: int) -> dict[str, Any]:
    with get_db() as conn:
        user = row_to_user(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user


def current_user(request: Request) -> dict[str, Any]:
    raw_id = request.query_params.get("user_id", "1")
    try:
        user_id = int(raw_id)
    except ValueError:
        user_id = 1
    return get_user(user_id)


def context(request: Request, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    user = current_user(request)
    stylesheet_path = BASE_DIR / "static" / "styles.css"
    data = {
        "request": request,
        "user": user,
        "users": USERS,
        "log_types": LOG_TYPES,
        "wide_fields": WIDE_FIELDS,
        "operation_dependent_fields": OPERATION_DEPENDENT_FIELDS,
        "operation_method_options": OPERATION_METHOD_OPTIONS,
        "frequency_period_rows": frequency_period_rows,
        "template_control_types": TEMPLATE_CONTROL_TYPES,
        "custom_templates": template_rows_all(),
        "custom_field_name": custom_field_name,
        "custom_display_value": custom_display_value,
        "custom_table_rows": custom_table_rows,
        "is_data_control": is_data_control,
        "query_user": f"user_id={user['id']}",
        "current_path": request.url.path,
        "asset_version": int(stylesheet_path.stat().st_mtime),
        "mention_notice_count": unread_mention_notification_count(user),
        "announcement_notice_count": unread_mention_notification_count(user),
    }
    if extra:
        data.update(extra)
    return data


def can_edit(user: dict[str, Any], log: dict[str, Any]) -> bool:
    if user["role"] == "admin":
        return True
    if user["role"] == "agent":
        return False
    return log["creator_id"] == user["id"] or log["owner_id"] == user["id"]


def can_comment(user: dict[str, Any]) -> bool:
    return user["role"] != "agent"


def can_delete_comment(user: dict[str, Any], comment: dict[str, Any]) -> bool:
    return user["role"] == "admin" or comment["author_id"] == user["id"]


def can_edit_comment(user: dict[str, Any], comment: dict[str, Any]) -> bool:
    return can_delete_comment(user, comment)


def can_upload_data_file(user: dict[str, Any]) -> bool:
    return user["role"] != "agent"


def can_manage_templates(user: dict[str, Any]) -> bool:
    return user["role"] != "agent"


def can_manage_announcements(user: dict[str, Any]) -> bool:
    return user["role"] == "admin"


def unread_mention_notification_count(user: dict[str, Any]) -> int:
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS count
            FROM comments
            LEFT JOIN comment_reads
              ON comment_reads.comment_id = comments.id
             AND comment_reads.user_id = comments.mention_user_id
            WHERE comments.mention_user_id = ?
              AND comment_reads.comment_id IS NULL
            """,
            (user["id"],),
        ).fetchone()
    return int(row["count"] if row else 0)


def mention_notifications_for(user: dict[str, Any], limit: int = 50) -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT
                comments.id,
                comments.log_id,
                comments.parent_id,
                comments.content,
                comments.created_at,
                comment_reads.read_at,
                author.name AS author_name,
                logs.title AS log_title
            FROM comments
            LEFT JOIN comment_reads
              ON comment_reads.comment_id = comments.id
             AND comment_reads.user_id = ?
            JOIN users author ON author.id = comments.author_id
            JOIN logs ON logs.id = comments.log_id
            WHERE comments.mention_user_id = ?
            ORDER BY comment_reads.read_at IS NOT NULL ASC, comments.created_at DESC, comments.id DESC
            LIMIT ?
            """,
            (user["id"], user["id"], limit),
        ).fetchall()
    notifications = []
    for row in rows:
        item = dict(row)
        item["is_read"] = bool(item.get("read_at"))
        notifications.append(item)
    return notifications


def announcements_for(user: dict[str, Any]) -> list[dict[str, Any]]:
    where_sql = "" if can_manage_announcements(user) else "WHERE announcements.is_active = 1"
    with get_db() as conn:
        rows = conn.execute(
            f"""
            SELECT announcements.*, users.name AS author_name
            FROM announcements
            JOIN users ON users.id = announcements.author_id
            {where_sql}
            ORDER BY announcements.is_active DESC, announcements.updated_at DESC, announcements.id DESC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def format_file_size(size: int) -> str:
    value = float(size)
    for unit in ["B", "KB", "MB", "GB"]:
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{size} B"


def row_to_data_file(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    data["size_text"] = format_file_size(data["size"])
    content_type = data.get("content_type") or "application/octet-stream"
    if content_type.startswith("image/"):
        data["type_label"] = "图片"
    elif content_type.startswith("text/"):
        data["type_label"] = "文本"
    elif content_type == "application/pdf":
        data["type_label"] = "PDF"
    elif "spreadsheet" in content_type or "excel" in content_type:
        data["type_label"] = "表格"
    elif "presentation" in content_type or "powerpoint" in content_type:
        data["type_label"] = "演示文稿"
    elif "wordprocessing" in content_type or "msword" in content_type:
        data["type_label"] = "文档"
    else:
        data["type_label"] = "数据"
    return data


def data_file_filters_from_request(request: Request) -> dict[str, str]:
    return {
        "q": request.query_params.get("q", "").strip(),
        "content_type": request.query_params.get("content_type", "").strip(),
        "uploader_id": request.query_params.get("uploader_id", "").strip(),
        "log_id": request.query_params.get("log_id", "").strip(),
        "date": request.query_params.get("date", "").strip(),
    }


def parse_optional_log_id(raw: Any) -> int | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        raise HTTPException(status_code=400, detail="日志 ID 无效") from None


def option_lines(value: Any) -> list[str]:
    if isinstance(value, list):
        raw_items = value
    else:
        raw_items = str(value or "").replace("；", "\n").replace(";", "\n").splitlines()
    items = []
    for item in raw_items:
        text = str(item or "").strip()
        if text and text not in items:
            items.append(text)
    return items


def normalize_control(raw: dict[str, Any], index: int) -> dict[str, Any] | None:
    control_type = str(raw.get("type") or "").strip()
    if control_type not in TEMPLATE_CONTROL_TYPES:
        return None
    label = str(raw.get("label") or "").strip()
    if not label and control_type not in {"divider"}:
        label = TEMPLATE_CONTROL_TYPES[control_type]
    control_id = re.sub(r"[^a-zA-Z0-9_]+", "_", str(raw.get("id") or "")).strip("_")
    if not control_id:
        control_id = f"field_{index + 1}"
    control = {
        "id": control_id[:48],
        "type": control_type,
        "label": label[:80],
        "required": bool(raw.get("required")),
        "wide": bool(raw.get("wide")) or control_type in {"textarea", "richtext", "table", "heading", "note", "divider"},
        "placeholder": str(raw.get("placeholder") or "").strip()[:160],
        "default": str(raw.get("default") or "").strip()[:500],
    }
    if control_type in {"select", "radio"}:
        control["options"] = option_lines(raw.get("options"))[:40]
        if not control["options"]:
            control["options"] = ["选项1", "选项2"]
    if control_type == "table":
        control["columns"] = option_lines(raw.get("columns"))[:12]
        if not control["columns"]:
            control["columns"] = ["列1", "列2"]
    return control


def normalize_template_schema(raw_schema: Any) -> dict[str, Any]:
    if isinstance(raw_schema, str):
        try:
            raw_schema = json.loads(raw_schema or "{}")
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="模板配置不是有效 JSON") from None
    if not isinstance(raw_schema, dict):
        raise HTTPException(status_code=400, detail="模板配置必须是对象")
    name = str(raw_schema.get("name") or "").strip()
    controls_raw = raw_schema.get("controls") or []
    if not name:
        raise HTTPException(status_code=400, detail="模板名称不能为空")
    if not isinstance(controls_raw, list):
        raise HTTPException(status_code=400, detail="控件列表必须是数组")
    controls = []
    used_ids: set[str] = set()
    for index, raw_control in enumerate(controls_raw):
        if not isinstance(raw_control, dict):
            continue
        control = normalize_control(raw_control, index)
        if not control:
            continue
        base_id = control["id"]
        suffix = 2
        while control["id"] in used_ids:
            control["id"] = f"{base_id}_{suffix}"[:48]
            suffix += 1
        used_ids.add(control["id"])
        controls.append(control)
    if not controls:
        raise HTTPException(status_code=400, detail="至少需要添加一个控件")
    return {"name": name[:80], "controls": controls}


def custom_template_name_from_fields(fields: dict[str, Any]) -> str:
    schema = fields.get("_template_schema") or {}
    if isinstance(schema, dict):
        return str(schema.get("name") or "自定义日志模板")
    return "自定义日志模板"


def custom_controls_from_fields(fields: dict[str, Any]) -> list[dict[str, Any]]:
    schema = fields.get("_template_schema") or {}
    if isinstance(schema, dict):
        controls = schema.get("controls") or []
        if isinstance(controls, list):
            return [control for control in controls if isinstance(control, dict)]
    return []


def template_rows_all() -> list[dict[str, Any]]:
    with get_db() as conn:
        try:
            rows = conn.execute(
                """
                SELECT log_templates.*, users.name AS creator_name
                FROM log_templates
                JOIN users ON users.id = log_templates.creator_id
                ORDER BY log_templates.updated_at DESC, log_templates.id DESC
                """
            ).fetchall()
        except sqlite3.OperationalError:
            return []
    return [dict(row) | {"schema": json.loads(row["schema_json"])} for row in rows]


def get_template(template_id: int) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT log_templates.*, users.name AS creator_name
            FROM log_templates
            JOIN users ON users.id = log_templates.creator_id
            WHERE log_templates.id = ?
            """,
            (template_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="模板不存在")
    return dict(row) | {"schema": json.loads(row["schema_json"])}


def custom_field_name(control: dict[str, Any]) -> str:
    return f"custom_{control['id']}"


def is_data_control(control: dict[str, Any]) -> bool:
    return control.get("type") in DATA_CONTROL_TYPES


def custom_display_value(control: dict[str, Any], fields: dict[str, Any]) -> str:
    value = fields.get(custom_field_name(control))
    if control.get("type") == "richtext":
        return html_to_text(str(value or ""))
    if control.get("type") == "table":
        rows = value if isinstance(value, list) else []
        if not rows:
            return "未填写"
        lines = []
        columns = control.get("columns") or []
        for index, row in enumerate(rows, 1):
            parts = [f"{column}：{row.get(column) or '未填写'}" for column in columns]
            lines.append(f"{index}. " + "；".join(parts))
        return "\n".join(lines)
    return str(value or "未填写")


def custom_table_rows(control: dict[str, Any], fields: dict[str, Any]) -> list[dict[str, str]]:
    value = fields.get(custom_field_name(control))
    return value if isinstance(value, list) else []


def data_files_for(filters: dict[str, str] | None = None, log_id: int | None = None) -> list[dict[str, Any]]:
    filters = filters or {}
    where = []
    params: list[Any] = []
    if log_id is not None:
        where.append("data_files.log_id = ?")
        params.append(log_id)
    if filters.get("q"):
        where.append("(data_files.original_name LIKE ? OR logs.title LIKE ?)")
        keyword = f"%{filters['q']}%"
        params.extend([keyword, keyword])
    if filters.get("content_type"):
        where.append("data_files.content_type LIKE ?")
        params.append(f"{filters['content_type']}%")
    if filters.get("uploader_id"):
        where.append("data_files.uploader_id = ?")
        params.append(filters["uploader_id"])
    if filters.get("log_id"):
        where.append("data_files.log_id = ?")
        params.append(filters["log_id"])
    if filters.get("date"):
        where.append("date(data_files.created_at) = ?")
        params.append(filters["date"])
    where_sql = "WHERE " + " AND ".join(where) if where else ""
    with get_db() as conn:
        rows = conn.execute(
            f"""
            SELECT data_files.*, users.name AS uploader_name, logs.title AS log_title
            FROM data_files
            JOIN users ON users.id = data_files.uploader_id
            LEFT JOIN logs ON logs.id = data_files.log_id
            {where_sql}
            ORDER BY data_files.created_at DESC, data_files.id DESC
            """,
            params,
        ).fetchall()
    return [row_to_data_file(row) for row in rows]


def can_download_data_file(user: dict[str, Any], file_row: dict[str, Any]) -> bool:
    if user["role"] in {"admin", "agent"}:
        return True
    if file_row["uploader_id"] == user["id"]:
        return True
    if file_row.get("log_id"):
        try:
            log = log_with_names(file_row["log_id"])
        except HTTPException:
            return False
        return can_edit(user, log)
    return False


def data_file_by_id(file_id: int) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM data_files WHERE id = ?", (file_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="文件不存在")
    return row_to_data_file(row)


def can_delete_data_file(user: dict[str, Any], file_row: dict[str, Any]) -> bool:
    if user["role"] == "agent":
        return False
    return user["role"] == "admin" or file_row["uploader_id"] == user["id"]


def can_unlink_data_file(user: dict[str, Any], file_row: dict[str, Any]) -> bool:
    if user["role"] == "agent":
        return False
    if user["role"] == "admin" or file_row["uploader_id"] == user["id"]:
        return True
    if file_row.get("log_id"):
        try:
            return can_edit(user, log_with_names(file_row["log_id"]))
        except HTTPException:
            return False
    return False


def can_link_data_file_to_log(user: dict[str, Any], file_row: dict[str, Any], log_id: int) -> bool:
    if user["role"] == "agent":
        return False
    if user["role"] == "admin" or file_row["uploader_id"] == user["id"]:
        return True
    try:
        target_log = log_with_names(log_id)
    except HTTPException:
        return False
    if not can_edit(user, target_log):
        return False
    return not file_row.get("log_id") or can_unlink_data_file(user, file_row)


def can_update_data_file_log(user: dict[str, Any], file_row: dict[str, Any], log_id: int | None) -> bool:
    if log_id is None:
        return can_unlink_data_file(user, file_row)
    return can_link_data_file_to_log(user, file_row, log_id)


def manageable_logs_for_data_file(user: dict[str, Any], file_row: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    if user["role"] == "agent":
        return []
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT logs.*, users.name AS owner_name
            FROM logs
            JOIN users ON users.id = logs.owner_id
            ORDER BY logs.updated_at DESC, logs.id DESC
            """
        ).fetchall()
    logs = [row_to_log(row) | {"owner_name": row["owner_name"]} for row in rows]
    if user["role"] == "admin":
        return logs
    if file_row and file_row.get("uploader_id") == user["id"]:
        return logs
    return [log for log in logs if can_edit(user, log)]


def enrich_data_file_permissions(files: list[dict[str, Any]], user: dict[str, Any]) -> list[dict[str, Any]]:
    for file_row in files:
        file_row["can_download"] = can_download_data_file(user, file_row)
        file_row["can_delete"] = can_delete_data_file(user, file_row)
        file_row["can_unlink"] = can_unlink_data_file(user, file_row)
        file_row["manageable_logs"] = [
            log for log in manageable_logs_for_data_file(user, file_row)
            if can_update_data_file_log(user, file_row, log["id"])
        ]
        file_row["can_update_log"] = bool(file_row["manageable_logs"]) or file_row["can_unlink"]
    return files


def linkable_data_files_for_log(user: dict[str, Any], log_id: int) -> list[dict[str, Any]]:
    files = data_files_for()
    return [file_row for file_row in files if file_row.get("log_id") != log_id and can_link_data_file_to_log(user, file_row, log_id)]


def file_action_redirect(request: Request, fallback: str = "/files") -> str:
    next_target = str(request.query_params.get("next") or "").strip()
    if next_target.startswith("/files") or next_target.startswith("/logs/"):
        return next_target
    return f"{fallback}?user_id={current_user(request)['id']}"


def append_query_param(url: str, key: str, value: str) -> str:
    parts = urlsplit(url)
    params = [(name, item) for name, item in parse_qsl(parts.query, keep_blank_values=True) if name != key]
    params.append((key, value))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def file_error_redirect(request: Request, message: str, log_id: int | None = None) -> RedirectResponse:
    user = current_user(request)
    target = file_action_redirect(request)
    if not request.query_params.get("next"):
        target = f"/logs/{log_id}?user_id={user['id']}#data-files" if log_id else f"/files?user_id={user['id']}"
    return RedirectResponse(append_query_param(target, "file_error", message), status_code=303)


def agent_api_user() -> dict[str, Any]:
    if not TEMP_AGENT_WRITE_API_ENABLED:
        raise HTTPException(status_code=404, detail="临时 Agent API 已关闭")
    return get_user(AGENT_API_USER_ID)


def parse_form_body(body: bytes) -> dict[str, str]:
    parsed = parse_qs(body.decode("utf-8"), keep_blank_values=True)
    return {key: values[-1] if values else "" for key, values in parsed.items()}


def fields_for(log_type: str) -> list[tuple[str, str, str]]:
    config = LOG_TYPES[log_type]
    return config["brief"] + config["optional"]


def validate_log_form(log_type: str, form: dict[str, str]) -> list[str]:
    errors: list[str] = []
    for field_name, label, _ in LOG_TYPES[log_type]["brief"]:
        if not form.get(field_name, "").strip():
            errors.append(f"{label}为必填项")
    if log_type == "uav" and form.get("operation_done") == "是":
        if not form.get("operation_method", "").strip():
            errors.append("确认作业后，作业手段为必填项")
        if not form.get("operation_start_time", "").strip():
            errors.append("确认作业后，作业开始时间为必填项")
        if not form.get("operation_end_time", "").strip():
            errors.append("确认作业后，作业结束时间为必填项")
    if not form.get("owner_id", "").strip():
        errors.append("负责人为必填项")
    return errors


def validate_custom_log_form(schema: dict[str, Any], form: dict[str, str]) -> list[str]:
    errors: list[str] = []
    for control in schema["controls"]:
        if not is_data_control(control) or not control.get("required"):
            continue
        name = custom_field_name(control)
        if control["type"] == "table":
            rows = custom_table_rows_from_raw(form.get(name, "[]"), control.get("columns") or [])
            if not rows:
                errors.append(f"{control['label']}为必填项")
        elif not form.get(name, "").strip():
            errors.append(f"{control['label']}为必填项")
    if not form.get("owner_id", "").strip():
        errors.append("负责人为必填项")
    return errors


def custom_table_rows_from_raw(raw: str, columns: list[str]) -> list[dict[str, str]]:
    try:
        rows = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(rows, list):
        return []
    output = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = {column: str(row.get(column) or "").strip() for column in columns}
        if any(item.values()):
            output.append(item)
    return output


def build_log_payload(log_type: str, form: dict[str, str]) -> dict[str, str]:
    payload = {field_name: form.get(field_name, "").strip() for field_name, _, _ in fields_for(log_type)}
    if "process_record" in payload:
        payload["process_record"] = sanitize_process_record_html(payload["process_record"])
    if log_type == "sound_wave":
        rows = frequency_period_rows_from_raw(form.get("frequency_period_rows", "[]"))
        payload["frequency_period_rows"] = json.dumps(rows, ensure_ascii=False)
        payload["frequency"] = "；".join(row["frequency"] for row in rows if row["frequency"])
        payload["period"] = "；".join(row["period"] for row in rows if row["period"])
    return payload


def build_custom_log_payload(schema: dict[str, Any], form: dict[str, str]) -> dict[str, Any]:
    payload: dict[str, Any] = {"_template_schema": schema}
    for control in schema["controls"]:
        if not is_data_control(control):
            continue
        name = custom_field_name(control)
        if control["type"] == "richtext":
            payload[name] = sanitize_process_record_html(form.get(name, ""))
        elif control["type"] == "table":
            payload[name] = custom_table_rows_from_raw(form.get(name, "[]"), control.get("columns") or [])
        else:
            payload[name] = form.get(name, "").strip()
    return payload


def title_from_custom(schema: dict[str, Any], fields: dict[str, Any]) -> str:
    date_text = "未填日期"
    summary = ""
    for control in schema["controls"]:
        if not is_data_control(control):
            continue
        value = fields.get(custom_field_name(control))
        if control["type"] == "date" and value:
            date_text = str(value)
        if not summary and control["type"] in {"text", "textarea", "select", "radio"} and value:
            summary = str(value).strip()
    return f"{date_text} - {summary or schema['name']}"


def api_form_from_log_payload(log: dict[str, Any], payload: dict[str, Any]) -> tuple[dict[str, str], int]:
    fields_payload = payload.get("fields", {})
    if fields_payload is None:
        fields_payload = {}
    if not isinstance(fields_payload, dict):
        raise HTTPException(status_code=400, detail="fields 必须是对象")
    form: dict[str, str] = {}
    for field_name, _, _ in fields_for(log["log_type"]):
        value = fields_payload[field_name] if field_name in fields_payload else log["fields"].get(field_name, "")
        form[field_name] = "" if value is None else str(value)
    if log["log_type"] == "sound_wave":
        raw_rows = fields_payload.get("frequency_period_rows", log["fields"].get("frequency_period_rows", "[]"))
        if isinstance(raw_rows, list):
            form["frequency_period_rows"] = json.dumps(raw_rows, ensure_ascii=False)
        else:
            form["frequency_period_rows"] = str(raw_rows or "[]")
    owner_id = payload.get("owner_id", log["owner_id"])
    try:
        owner_id = int(owner_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="owner_id 必须是有效用户 ID") from None
    get_user(owner_id)
    form["owner_id"] = str(owner_id)
    return form, owner_id


def frequency_period_rows_from_raw(raw: str) -> list[dict[str, str]]:
    try:
        rows = json.loads(raw or "[]")
    except json.JSONDecodeError:
        return []
    clean_rows = []
    if not isinstance(rows, list):
        return []
    for row in rows:
        if not isinstance(row, dict):
            continue
        frequency = str(row.get("frequency") or "").strip()
        period = str(row.get("period") or "").strip()
        if frequency or period:
            clean_rows.append({"frequency": frequency, "period": period})
    return clean_rows


def frequency_period_rows(fields: dict[str, Any]) -> list[dict[str, str]]:
    rows = frequency_period_rows_from_raw(str(fields.get("frequency_period_rows") or "[]"))
    if rows:
        return rows
    frequency_items = [item.strip() for item in str(fields.get("frequency") or "").split("；") if item.strip()]
    period_items = [item.strip() for item in str(fields.get("period") or "").split("；") if item.strip()]
    count = max(len(frequency_items), len(period_items))
    return [
        {
            "frequency": frequency_items[index] if index < len(frequency_items) else "",
            "period": period_items[index] if index < len(period_items) else "",
        }
        for index in range(count)
    ]


def frequency_period_text(fields: dict[str, Any]) -> str:
    rows = frequency_period_rows(fields)
    if not rows:
        return "未填写"
    return "\n".join(f"{index}. 频率：{row['frequency'] or '未填写'}；时段：{row['period'] or '未填写'}" for index, row in enumerate(rows, 1))


def frequency_period_markdown(fields: dict[str, Any]) -> list[str]:
    rows = frequency_period_rows(fields)
    if not rows:
        return ["未填写"]
    lines = ["| 序号 | 频率 | 时段 |", "|:---:|:---:|:---:|"]
    for index, row in enumerate(rows, 1):
        frequency = str(row["frequency"] or "未填写").replace("|", "\\|")
        period = str(row["period"] or "未填写").replace("|", "\\|")
        lines.append(f"| {index} | {frequency} | {period} |")
    return lines


class ProcessRecordImageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.items: list[dict[str, Any]] = []
        self.grid_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {name.lower(): value or "" for name, value in attrs}
        class_names = set(attr.get("class", "").split())
        if tag.lower() == "div" and "image-grid" in class_names:
            self.grid_depth += 1
        if tag.lower() != "img":
            return
        src = attr.get("src", "")
        if not (src.startswith("data:image/") or src.startswith("/process-images/")):
            return
        width = 360
        style_match = re.search(r"width\s*:\s*(\d+)px", attr.get("style", ""), flags=re.I)
        if style_match:
            width = int(style_match.group(1))
        elif attr.get("width", "").isdigit():
            width = int(attr["width"])
        is_grid = self.grid_depth > 0 or attr.get("data-grid") == "true" or "grid-image" in class_names
        if is_grid:
            width = 220
        self.items.append({"src": src, "width": max(120, min(width, 760)), "grid": is_grid})

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "div" and self.grid_depth:
            self.grid_depth -= 1


def process_record_image_items(fields: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    html_values = [fields.get("process_record") or ""]
    for control in custom_controls_from_fields(fields):
        if control.get("type") == "richtext":
            html_values.append(str(fields.get(custom_field_name(control)) or ""))
    for html in html_values:
        parser = ProcessRecordImageParser()
        parser.feed(html)
        items.extend(parser.items)
    return items


def process_record_images_from_fields(fields: dict[str, Any]) -> list[str]:
    return [item["src"] for item in process_record_image_items(fields)]


def store_data_image(data_url: str, prefix: str = "process") -> str | None:
    parsed = parse_data_image(data_url, 1)
    if not parsed:
        return None
    _, image_type, data = parsed
    suffix = ".jpg" if image_type == "jpg" else ".png"
    stored_name = f"{prefix}_{uuid.uuid4().hex}{suffix}"
    target = PROCESS_IMAGES_DIR / stored_name
    PROCESS_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return f"/process-images/{stored_name}"


def migrate_process_record_images(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT id, fields_json FROM logs WHERE fields_json LIKE ?", ("%data:image/%",)).fetchall()
    for row in rows:
        try:
            fields = json.loads(row["fields_json"])
        except json.JSONDecodeError:
            continue
        html = fields.get("process_record") or ""
        if "data:image/" not in html:
            continue

        def replace_src(match: re.Match[str]) -> str:
            quote_char = match.group(1)
            data_url = match.group(2)
            url = store_data_image(data_url, prefix=f"log{row['id']}")
            if not url:
                return match.group(0)
            return f"src={quote_char}{url}{quote_char}"

        new_html = re.sub(r"src=([\"'])(data:image/[^\"']+)\1", replace_src, html)
        if new_html != html:
            fields["process_record"] = new_html
            conn.execute("UPDATE logs SET fields_json = ? WHERE id = ?", (json.dumps(fields, ensure_ascii=False), row["id"]))


def html_to_text(value: str) -> str:
    text = re.sub(r"<\s*br\s*/?\s*>", "\n", value or "", flags=re.I)
    text = re.sub(r"</\s*(div|p)\s*>", "\n", text, flags=re.I)
    text = re.sub(r"<img[^>]*>", "", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&nbsp;", " ")
    return "\n".join(line.strip() for line in text.splitlines() if line.strip()) or "未填写"


ALLOWED_RICH_TAGS = {"div", "p", "br", "strong", "b", "em", "i", "u", "ul", "ol", "li", "figure", "figcaption", "img", "span"}
VOID_RICH_TAGS = {"br", "img"}
BLOCKED_RICH_TAGS = {"script", "style", "iframe", "object", "embed", "svg", "math", "link", "meta"}
ALLOWED_RICH_CLASSES = {"image-grid", "image-caption", "grid-image"}


def sanitize_rich_class(value: str) -> str:
    classes = [item for item in value.split() if item in ALLOWED_RICH_CLASSES]
    return " ".join(classes)


def sanitize_rich_style(value: str) -> str:
    output = []
    for item in value.split(";"):
        if ":" not in item:
            continue
        name, raw_value = [part.strip().lower() for part in item.split(":", 1)]
        if name == "width":
            match = re.fullmatch(r"(\d{1,4})px", raw_value)
            if match:
                width = max(120, min(int(match.group(1)), 760))
                output.append(f"width: {width}px")
        elif name == "max-width" and raw_value == "100%":
            output.append("max-width: 100%")
    return "; ".join(output)


def sanitize_rich_src(value: str) -> str:
    src = value.strip()
    if src.startswith("/process-images/"):
        return src
    if re.match(r"^data:image/(png|jpeg|jpg|gif|webp);base64,[a-z0-9+/=\s]+$", src, flags=re.I):
        return src
    return ""


class RichHtmlSanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self.blocked_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in BLOCKED_RICH_TAGS:
            self.blocked_depth += 1
            return
        if self.blocked_depth or tag not in ALLOWED_RICH_TAGS:
            return
        clean_attrs = self.clean_attrs(tag, attrs)
        attrs_text = "".join(f' {name}="{escape(value, quote=True)}"' for name, value in clean_attrs)
        self.parts.append(f"<{tag}{attrs_text}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in BLOCKED_RICH_TAGS and self.blocked_depth:
            self.blocked_depth -= 1
            return
        if self.blocked_depth or tag not in ALLOWED_RICH_TAGS or tag in VOID_RICH_TAGS:
            return
        self.parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self.blocked_depth:
            self.parts.append(escape(data))

    def handle_entityref(self, name: str) -> None:
        if not self.blocked_depth:
            self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if not self.blocked_depth:
            self.parts.append(f"&#{name};")

    def clean_attrs(self, tag: str, attrs: list[tuple[str, str | None]]) -> list[tuple[str, str]]:
        output = []
        for raw_name, raw_value in attrs:
            name = raw_name.lower()
            value = raw_value or ""
            if name.startswith("on"):
                continue
            if name == "class":
                class_value = sanitize_rich_class(value)
                if class_value:
                    output.append((name, class_value))
            elif name == "style":
                style_value = sanitize_rich_style(value)
                if style_value:
                    output.append((name, style_value))
            elif tag == "img" and name == "src":
                src_value = sanitize_rich_src(value)
                if src_value:
                    output.append((name, src_value))
            elif tag == "img" and name in {"alt", "title"}:
                output.append((name, value[:120]))
            elif tag == "img" and name in {"draggable", "data-grid"}:
                output.append((name, value[:12]))
            elif tag == "img" and name in {"width", "height"} and value.isdigit():
                output.append((name, str(max(1, min(int(value), 1200)))))
        return output

    def html(self) -> str:
        return "".join(self.parts)


def sanitize_process_record_html(value: str) -> str:
    parser = RichHtmlSanitizer()
    parser.feed(value or "")
    return parser.html()


def sanitize_form_display_values(values: dict[str, str]) -> dict[str, str]:
    display_values = dict(values)
    if "process_record" in display_values:
        display_values["process_record"] = sanitize_process_record_html(display_values["process_record"])
    return display_values


def sanitize_existing_process_records(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT id, fields_json FROM logs WHERE fields_json LIKE ?", ("%process_record%",)).fetchall()
    for row in rows:
        try:
            fields = json.loads(row["fields_json"])
        except json.JSONDecodeError:
            continue
        original = fields.get("process_record")
        if not isinstance(original, str) or not original:
            continue
        clean = sanitize_process_record_html(original)
        if clean != original:
            fields["process_record"] = clean
            conn.execute("UPDATE logs SET fields_json = ? WHERE id = ?", (json.dumps(fields, ensure_ascii=False), row["id"]))


def field_text(fields: dict[str, Any], name: str) -> str:
    value = fields.get(name) or ""
    if name == "process_record":
        return html_to_text(value)
    return value or "未填写"


def title_from(log_type: str, fields: dict[str, str]) -> str:
    if log_type == CUSTOM_LOG_TYPE:
        schema = fields.get("_template_schema")
        if isinstance(schema, dict):
            return title_from_custom(schema, fields)
    purpose = fields.get("purpose", "").strip()
    date_text = fields.get("flight_date") or fields.get("date") or "未填日期"
    label = LOG_TYPES[log_type]["label"]
    return f"{date_text} - {purpose or label}"


def get_log_for_action(log_id: int) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM logs WHERE id = ?", (log_id,)).fetchone()
    log = row_to_log(row)
    if not log:
        raise HTTPException(status_code=404, detail="日志不存在")
    return log


def log_with_names(log_id: int) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT logs.*, owner.name AS owner_name, creator.name AS creator_name
            FROM logs
            JOIN users owner ON owner.id = logs.owner_id
            JOIN users creator ON creator.id = logs.creator_id
            WHERE logs.id = ?
            """,
            (log_id,),
        ).fetchone()
    log = row_to_log(row)
    if not log:
        raise HTTPException(status_code=404, detail="日志不存在")
    log["owner_name"] = row["owner_name"]
    log["creator_name"] = row["creator_name"]
    return log


def comments_for_log(log_id: int) -> list[dict[str, Any]]:
    with get_db() as conn:
        comment_rows = conn.execute(
            """
            SELECT comments.*, author.name AS author_name, mentioned.name AS mention_name
            FROM comments
            JOIN users author ON author.id = comments.author_id
            LEFT JOIN users mentioned ON mentioned.id = comments.mention_user_id
            WHERE comments.log_id = ?
            ORDER BY comments.created_at ASC, comments.id ASC
            """,
            (log_id,),
        ).fetchall()
        attachment_rows = conn.execute(
            """
            SELECT comment_attachments.*
            FROM comment_attachments
            JOIN comments ON comments.id = comment_attachments.comment_id
            WHERE comments.log_id = ?
            ORDER BY comment_attachments.id ASC
            """,
            (log_id,),
        ).fetchall()

    comments_by_id = {row["id"]: row_to_comment(row) for row in comment_rows}
    roots: list[dict[str, Any]] = []
    for attachment in attachment_rows:
        comment = comments_by_id.get(attachment["comment_id"])
        if comment:
            comment["attachments"].append(dict(attachment))
    for comment in comments_by_id.values():
        parent_id = comment["parent_id"]
        if parent_id and parent_id in comments_by_id:
            comments_by_id[parent_id]["replies"].append(comment)
        else:
            roots.append(comment)
    return roots


def mark_comment_permissions(comments: list[dict[str, Any]], user: dict[str, Any]) -> None:
    for comment in comments:
        comment["can_delete"] = can_delete_comment(user, comment)
        comment["can_edit"] = can_edit_comment(user, comment)
        comment["mentioned_current_user"] = comment.get("mention_user_id") == user["id"]
        for reply in comment["replies"]:
            reply["can_delete"] = can_delete_comment(user, reply)
            reply["can_edit"] = can_edit_comment(user, reply)
            reply["mentioned_current_user"] = reply.get("mention_user_id") == user["id"]


def mentioned_comment_count(comments: list[dict[str, Any]], user: dict[str, Any]) -> int:
    count = 0
    for comment in comments:
        if comment.get("mention_user_id") == user["id"]:
            count += 1
        count += mentioned_comment_count(comment["replies"], user)
    return count


async def create_comment_from_request(request: Request, log_id: int, parent_id: int | None = None) -> None:
    user = current_user(request)
    if not can_comment(user):
        raise HTTPException(status_code=403, detail="Agent 只读，不能发表评论")
    get_log_for_action(log_id)
    form = await request.form()
    content = str(form.get("content") or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="评论内容不能为空")
    mention_raw = str(form.get("mention_user_id") or "").strip()
    mention_user_id = int(mention_raw) if mention_raw else None
    if parent_id:
        with get_db() as conn:
            parent = conn.execute("SELECT id FROM comments WHERE id = ? AND log_id = ?", (parent_id, log_id)).fetchone()
        if not parent:
            raise HTTPException(status_code=404, detail="父评论不存在")
    timestamp = now_text()
    with get_db() as conn:
        cursor = conn.execute(
            """
            INSERT INTO comments (log_id, parent_id, author_id, content, mention_user_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (log_id, parent_id, user["id"], content, mention_user_id, timestamp),
        )
        comment_id = cursor.lastrowid

    upload = form.get("attachment")
    if upload is not None and getattr(upload, "filename", ""):
        original_name = Path(upload.filename).name
        suffix = Path(original_name).suffix
        stored_name = f"{comment_id}_{uuid.uuid4().hex}{suffix}"
        target = COMMENT_ATTACHMENTS_DIR / stored_name
        with target.open("wb") as file_obj:
            shutil.copyfileobj(upload.file, file_obj)
        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO comment_attachments (comment_id, original_name, stored_name, size, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (comment_id, original_name, stored_name, target.stat().st_size, timestamp),
            )


def descendant_comment_ids(conn: sqlite3.Connection, comment_id: int) -> list[int]:
    ids = [comment_id]
    children = conn.execute("SELECT id FROM comments WHERE parent_id = ?", (comment_id,)).fetchall()
    for child in children:
        ids.extend(descendant_comment_ids(conn, child["id"]))
    return ids


def delete_comment_tree(comment_id: int) -> None:
    with get_db() as conn:
        ids = descendant_comment_ids(conn, comment_id)
        placeholders = ",".join("?" for _ in ids)
        attachments = conn.execute(
            f"SELECT stored_name FROM comment_attachments WHERE comment_id IN ({placeholders})",
            ids,
        ).fetchall()
        conn.execute(f"DELETE FROM comment_attachments WHERE comment_id IN ({placeholders})", ids)
        conn.execute(f"DELETE FROM comments WHERE id IN ({placeholders})", ids)
    for attachment in attachments:
        path = COMMENT_ATTACHMENTS_DIR / attachment["stored_name"]
        if path.exists():
            path.unlink()


def export_filename(log: dict[str, Any], suffix: str) -> str:
    keep = []
    for char in log["title"]:
        keep.append(char if char.isalnum() or char in "-_（）() " else "_")
    stem = "".join(keep).strip()[:80] or f"日志_{log['id']}"
    return f"{stem}.{suffix}"


def export_sections(log: dict[str, Any]) -> list[tuple[str, list[tuple[str, str]]]]:
    sections: list[tuple[str, list[tuple[str, str]]]] = [
        (
            "基本信息",
            [
                ("日志类型", log["type_label"]),
                ("创建人", log["creator_name"]),
                ("负责人", log["owner_name"]),
                ("创建时间", log["created_at"]),
                ("更新时间", log["updated_at"]),
            ],
        )
    ]
    if log["log_type"] == CUSTOM_LOG_TYPE:
        rows = []
        for control in custom_controls_from_fields(log["fields"]):
            if is_data_control(control):
                rows.append((control["label"], custom_display_value(control, log["fields"])))
        sections.append(("模板内容", rows))
        return sections
    config = LOG_TYPES[log["log_type"]]
    for title, fields in [("简报信息", config["brief"]), ("补充信息", config["optional"])]:
        rows = []
        for name, label, _ in fields:
            if log["log_type"] == "sound_wave" and name in {"frequency", "period"}:
                continue
            if name == "process_record":
                value = field_text(log["fields"], name)
            else:
                value = log["fields"].get(name) or "未填写"
            rows.append((label, value))
        sections.append((title, rows))
    return sections


def template_rows(log: dict[str, Any]) -> list[tuple[str, str]]:
    fields = log["fields"]
    if log["log_type"] == CUSTOM_LOG_TYPE:
        rows = []
        current_title = "自定义内容"
        buffer = []
        for control in custom_controls_from_fields(fields):
            if control.get("type") == "heading":
                if buffer:
                    rows.append((current_title, "\n".join(buffer)))
                    buffer = []
                current_title = control.get("label") or "自定义内容"
            elif control.get("type") == "divider":
                continue
            elif control.get("type") == "note":
                buffer.append(control.get("label") or "")
            elif is_data_control(control):
                buffer.append(f"{control['label']}：{custom_display_value(control, fields)}")
        if buffer:
            rows.append((current_title, "\n".join(buffer)))
        return rows or [("自定义内容", "未填写")]
    if log["log_type"] == "uav":
        before = (
            f"试验目的：{fields.get('purpose') or '未填写'}\n"
            f"飞行气象环境条件：{fields.get('weather_environment') or '未填写'}\n"
            f"起飞/降落时间：{fields.get('takeoff_time') or '未填写'} - {fields.get('landing_time') or '未填写'}"
        )
        method = (
            f"是否作业：{fields.get('operation_done') or '未填写'}\n"
            f"作业手段：{fields.get('operation_method') or '未填写'}\n"
            f"作业情况：{fields.get('operation_status') or '未填写'}\n"
            f"作业时间：{fields.get('operation_start_time') or '未填写'} - {fields.get('operation_end_time') or '未填写'}"
        )
        process = (
            f"过程记录：{field_text(fields, 'process_record')}\n"
            f"云底高度：{fields.get('cloud_base_height') or '未填写'}；0℃层高度：{fields.get('zero_degree_height') or '未填写'}；是否入云：{fields.get('entered_cloud') or '未填写'}"
        )
        summary = f"初步结果：{fields.get('initial_result') or '未填写'}\n飞行复盘：{fields.get('review') or '未填写'}"
    else:
        before = (
            f"试验目的：{fields.get('purpose') or '未填写'}\n"
            f"作业天气类型：{fields.get('weather_type') or '未填写'}\n"
            f"观测情况：{fields.get('observation_status') or '未填写'}"
        )
        method = (
            f"作业情况：{fields.get('operation_status') or '未填写'}\n"
            f"频率/时段：\n{frequency_period_text(fields)}\n"
            f"@1m声压级：{fields.get('sound_pressure_1m') or '未填写'}"
        )
        process = (
            f"过程记录：{field_text(fields, 'process_record')}\n"
            f"作业前云底高度：{fields.get('cloud_base_height_before') or '未填写'}；云层厚度：{fields.get('cloud_thickness') or '未填写'}；地面风速：{fields.get('ground_wind_speed') or '未填写'}"
        )
        summary = f"初步结果：{fields.get('initial_result') or '未填写'}\n试验复盘：{fields.get('review') or '未填写'}"
    return [
        ("1、作业前的情况", before),
        ("2、作业信息", method),
        ("3、作业过程记录", process),
        ("4、总结/遇到的问题及改进方案", summary),
    ]


def markdown_export(log: dict[str, Any]) -> str:
    lines = [f"# {log['title']}", ""]
    for section_title, rows in export_sections(log):
        lines.extend([f"## {section_title}", ""])
        for label, value in rows:
            lines.append(f"- **{label}**：{value}")
        lines.append("")
    lines.extend(["## 日志正文", ""])
    for title, text in template_rows(log):
        lines.extend([f"### {title}", ""])
        if log["log_type"] == "sound_wave" and title == "2、作业信息":
            fields = log["fields"]
            lines.extend(
                [
                    f"作业情况：{fields.get('operation_status') or '未填写'}",
                    "",
                    "频率/时段：",
                    "",
                    *frequency_period_markdown(fields),
                    "",
                    f"@1m声压级：{fields.get('sound_pressure_1m') or '未填写'}",
                    "",
                ]
            )
        else:
            lines.extend([text, ""])
    images = process_record_images_from_fields(log["fields"])
    if images:
        lines.append("### 过程记录图片")
        lines.append("")
        for index, image_src in enumerate(images, 1):
            lines.append(f"![过程记录图片{index}]({image_src})")
        lines.append("")
    return "\n".join(lines)


def docx_paragraph(text: str, style: str | None = None) -> str:
    style_xml = f'<w:pStyle w:val="{style}"/>' if style else ""
    runs = []
    parts = str(text).split("\n")
    for index, part in enumerate(parts):
        if index:
            runs.append("<w:r><w:br/></w:r>")
        runs.append(f"<w:r><w:t>{escape(part)}</w:t></w:r>")
    return f"<w:p><w:pPr>{style_xml}</w:pPr>{''.join(runs)}</w:p>"


def docx_cell(content: str, grid_span: int | None = None, shade: str | None = None, bold: bool = False, align: str | None = None) -> str:
    span_xml = f'<w:gridSpan w:val="{grid_span}"/>' if grid_span else ""
    shade_xml = f'<w:shd w:fill="{shade}"/>' if shade else ""
    bold_xml = "<w:b/>" if bold else ""
    paragraphs = []
    for line in str(content).split("\n") or [""]:
        align_xml = f'<w:jc w:val="{align}"/>' if align else ""
        paragraphs.append(f"<w:p><w:pPr>{align_xml}</w:pPr><w:r><w:rPr>{bold_xml}</w:rPr><w:t>{escape(line)}</w:t></w:r></w:p>")
    return f"<w:tc><w:tcPr><w:tcW w:w=\"4680\" w:type=\"dxa\"/>{span_xml}{shade_xml}</w:tcPr>{''.join(paragraphs)}</w:tc>"


def docx_image_paragraph(rid: str, width: int = 4200000, height: int = 2600000) -> str:
    return f"""
<w:p><w:r><w:drawing>
<wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">
<wp:extent cx="{width}" cy="{height}"/><wp:docPr id="1" name="过程记录图片"/>
<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">
<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">
<pic:nvPicPr><pic:cNvPr id="0" name="image"/><pic:cNvPicPr/></pic:nvPicPr>
<pic:blipFill><a:blip xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>
<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{width}" cy="{height}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>
</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>"""


def parse_data_image(data_url: str, index: int) -> tuple[str, str, bytes] | None:
    if "," not in data_url or not data_url.startswith("data:image/"):
        return None
    header, encoded = data_url.split(",", 1)
    image_type = header.split(";")[0].split("/")[-1].lower()
    if image_type == "jpeg":
        image_type = "jpg"
    if image_type not in {"png", "jpg"}:
        return None
    try:
        data = base64.b64decode(encoded)
    except Exception:
        return None
    return f"image{index}.{image_type}", image_type, data


def image_part_from_src(src: str, index: int) -> tuple[str, str, bytes] | None:
    if src.startswith("data:image/"):
        return parse_data_image(src, index)
    if src.startswith("/process-images/"):
        stored_name = Path(src.split("/process-images/", 1)[1]).name
        path = PROCESS_IMAGES_DIR / stored_name
        if not path.exists():
            return None
        suffix = path.suffix.lower().lstrip(".")
        image_type = "jpg" if suffix in {"jpg", "jpeg"} else "png" if suffix == "png" else ""
        if image_type not in {"png", "jpg"}:
            return None
        return f"image{index}.{image_type}", image_type, path.read_bytes()
    return None


def docx_export(log: dict[str, Any]) -> bytes:
    rows = []
    rows.append(f"<w:tr>{docx_cell(log['type_label'], grid_span=3, shade='DDEFEA', bold=True, align='center')}</w:tr>")
    date_text = log["fields"].get("flight_date") or log["fields"].get("date") or "未填写"
    weather = log["fields"].get("weather_environment") or log["fields"].get("weather_type") or "未填写"
    rows.append(
        "<w:tr>"
        + docx_cell(f"填表人：{log['creator_name']}")
        + docx_cell(f"日期：{date_text}")
        + docx_cell(f"天气：{weather}")
        + "</w:tr>"
    )
    image_xml = ""
    image_parts = []
    for index, image_item in enumerate(process_record_image_items(log["fields"]), 1):
        parsed = image_part_from_src(image_item["src"], index)
        if parsed:
            name, image_type, data = parsed
            rid = f"rId{index + 1}"
            image_parts.append((name, image_type, data, rid))
            display_width = 220 if image_item.get("grid") else image_item["width"]
            width = int(display_width * 9525)
            height = int(width * (0.74 if image_item.get("grid") else 0.62))
            image_xml += docx_image_paragraph(rid, width=width, height=height)
    for title, text in template_rows(log):
        if log["log_type"] == "sound_wave" and title == "2、作业信息":
            fields = log["fields"]
            operation_status = fields.get("operation_status") or "未填写"
            sound_pressure = fields.get("sound_pressure_1m") or "未填写"
            method_intro = f"{title}：\n作业情况：{operation_status}\n频率/时段："
            rows.append(f"<w:tr>{docx_cell(method_intro, grid_span=3)}</w:tr>")
            rows.append(
                "<w:tr>"
                + docx_cell("序号", shade="EEF6F3", bold=True, align="center")
                + docx_cell("频率", shade="EEF6F3", bold=True, align="center")
                + docx_cell("时段", shade="EEF6F3", bold=True, align="center")
                + "</w:tr>"
            )
            fp_rows = frequency_period_rows(fields)
            if fp_rows:
                for index, fp_row in enumerate(fp_rows, 1):
                    shade = "FAFCFC" if index % 2 == 0 else None
                    rows.append(
                        "<w:tr>"
                        + docx_cell(str(index), shade=shade, align="center")
                        + docx_cell(fp_row["frequency"] or "未填写", shade=shade, align="center")
                        + docx_cell(fp_row["period"] or "未填写", shade=shade, align="center")
                        + "</w:tr>"
                    )
            else:
                rows.append(
                    "<w:tr>"
                    + docx_cell("1", align="center")
                    + docx_cell("未填写", align="center")
                    + docx_cell("未填写", align="center")
                    + "</w:tr>"
                )
            rows.append(f"<w:tr>{docx_cell(f'@1m声压级：{sound_pressure}', grid_span=3)}</w:tr>")
            continue
        content = f"{title}：\n{text}"
        if (title.startswith("3、") or log["log_type"] == CUSTOM_LOG_TYPE) and image_xml:
            cell = docx_cell(content, grid_span=3)[:-7] + image_xml + "</w:tc>"
            image_xml = ""
        else:
            cell = docx_cell(content, grid_span=3)
        rows.append(f"<w:tr>{cell}</w:tr>")
    table_xml = (
        '<w:tbl><w:tblPr><w:tblW w:w="9360" w:type="dxa"/>'
        '<w:tblBorders><w:top w:val="single" w:sz="8"/><w:left w:val="single" w:sz="8"/>'
        '<w:bottom w:val="single" w:sz="8"/><w:right w:val="single" w:sz="8"/>'
        '<w:insideH w:val="single" w:sz="4"/><w:insideV w:val="single" w:sz="4"/></w:tblBorders></w:tblPr>'
        '<w:tblGrid><w:gridCol w:w="3120"/><w:gridCol w:w="3120"/><w:gridCol w:w="3120"/></w:tblGrid>'
        + "".join(rows)
        + "</w:tbl>"
    )
    document_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    {table_xml}
    <w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>
  </w:body>
</w:document>"""
    image_defaults = "\n".join(
        f'<Default Extension="{image_type}" ContentType="image/{"jpeg" if image_type == "jpg" else image_type}"/>'
        for image_type in sorted({image_type for _, image_type, _, _ in image_parts})
    )
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  IMAGE_DEFAULTS
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>""".replace("  IMAGE_DEFAULTS", image_defaults)
    image_rels = "\n".join(
        f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/{name}"/>'
        for name, _, _, rid in image_parts
    )
    rels = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""
    doc_rels = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
{image_rels}
</Relationships>"""
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/document.xml", document_xml)
        if image_parts:
            archive.writestr("word/_rels/document.xml.rels", doc_rels)
        for name, _, data, _ in image_parts:
            archive.writestr(f"word/media/{name}", data)
    return stream.getvalue()


def attachment_response(content: bytes | str, filename: str, media_type: str) -> Response:
    encoded = quote(filename)
    headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"}
    return Response(content=content, media_type=media_type, headers=headers)


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    user = current_user(request)
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT logs.*, users.name AS owner_name
            FROM logs
            JOIN users ON users.id = logs.owner_id
            ORDER BY logs.updated_at DESC, logs.id DESC
            """
        ).fetchall()
    logs = [row_to_log(row) | {"owner_name": row["owner_name"]} for row in rows]
    return templates.TemplateResponse(request, "index.html", context(request, {"logs": logs, "can_create": user["role"] != "agent"}))


@app.get("/announcements", response_class=HTMLResponse)
def announcements_page(request: Request) -> HTMLResponse:
    user = current_user(request)
    unread_count = unread_mention_notification_count(user)
    return templates.TemplateResponse(
        request,
        "announcements.html",
        context(
            request,
            {
                "announcements": announcements_for(user),
                "mention_notifications": mention_notifications_for(user),
                "unread_mention_count": unread_count,
                "can_manage_announcements": can_manage_announcements(user),
            },
        ),
    )


@app.get("/templates", response_class=HTMLResponse)
def templates_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "templates.html",
        context(request, {"can_manage_templates": can_manage_templates(current_user(request))}),
    )


@app.get("/templates/new", response_class=HTMLResponse)
def new_template_page(request: Request) -> HTMLResponse:
    user = current_user(request)
    if not can_manage_templates(user):
        raise HTTPException(status_code=403, detail="Agent 只读，不能管理模板")
    return templates.TemplateResponse(
        request,
        "template_form.html",
        context(
            request,
            {
                "mode": "new",
                "template": None,
                "schema": {"name": "", "controls": []},
                "errors": [],
                "can_manage_templates": True,
            },
        ),
    )


@app.post("/templates/new", response_class=HTMLResponse)
async def create_template(request: Request) -> Any:
    user = current_user(request)
    if not can_manage_templates(user):
        raise HTTPException(status_code=403, detail="Agent 只读，不能管理模板")
    form = parse_form_body(await request.body())
    try:
        schema = normalize_template_schema(form.get("schema_json", "{}"))
    except HTTPException as exc:
        return templates.TemplateResponse(
            request,
            "template_form.html",
            context(request, {"mode": "new", "template": None, "schema": {"name": form.get("template_name", ""), "controls": []}, "errors": [exc.detail], "can_manage_templates": True}),
            status_code=400,
        )
    timestamp = now_text()
    description = str(form.get("description") or "").strip()
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO log_templates (name, description, schema_json, creator_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (schema["name"], description, json.dumps(schema, ensure_ascii=False), user["id"], timestamp, timestamp),
        )
    return RedirectResponse(f"/templates?user_id={user['id']}", status_code=303)


@app.get("/templates/{template_id}/edit", response_class=HTMLResponse)
def edit_template_page(request: Request, template_id: int) -> HTMLResponse:
    user = current_user(request)
    if not can_manage_templates(user):
        raise HTTPException(status_code=403, detail="Agent 只读，不能管理模板")
    template = get_template(template_id)
    return templates.TemplateResponse(
        request,
        "template_form.html",
        context(request, {"mode": "edit", "template": template, "schema": template["schema"], "errors": [], "can_manage_templates": True}),
    )


@app.post("/templates/{template_id}/edit", response_class=HTMLResponse)
async def edit_template(request: Request, template_id: int) -> Any:
    user = current_user(request)
    if not can_manage_templates(user):
        raise HTTPException(status_code=403, detail="Agent 只读，不能管理模板")
    template = get_template(template_id)
    form = parse_form_body(await request.body())
    try:
        schema = normalize_template_schema(form.get("schema_json", "{}"))
    except HTTPException as exc:
        return templates.TemplateResponse(
            request,
            "template_form.html",
            context(request, {"mode": "edit", "template": template, "schema": template["schema"], "errors": [exc.detail], "can_manage_templates": True}),
            status_code=400,
        )
    description = str(form.get("description") or "").strip()
    with get_db() as conn:
        conn.execute(
            "UPDATE log_templates SET name = ?, description = ?, schema_json = ?, updated_at = ? WHERE id = ?",
            (schema["name"], description, json.dumps(schema, ensure_ascii=False), now_text(), template_id),
        )
    return RedirectResponse(f"/templates?user_id={user['id']}", status_code=303)


@app.post("/templates/{template_id}/delete")
def delete_template(request: Request, template_id: int) -> RedirectResponse:
    user = current_user(request)
    if not can_manage_templates(user):
        raise HTTPException(status_code=403, detail="Agent 只读，不能管理模板")
    get_template(template_id)
    with get_db() as conn:
        conn.execute("DELETE FROM log_templates WHERE id = ?", (template_id,))
    return RedirectResponse(f"/templates?user_id={user['id']}", status_code=303)


@app.post("/announcements")
async def create_announcement(request: Request) -> RedirectResponse:
    user = current_user(request)
    if not can_manage_announcements(user):
        raise HTTPException(status_code=403, detail="没有发布公告的权限")
    form = await request.form()
    title = str(form.get("title") or "").strip()
    content = str(form.get("content") or "").strip()
    if not title or not content:
        raise HTTPException(status_code=400, detail="公告标题和内容不能为空")
    timestamp = now_text()
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO announcements (title, content, author_id, is_active, created_at, updated_at)
            VALUES (?, ?, ?, 1, ?, ?)
            """,
            (title, content, user["id"], timestamp, timestamp),
        )
    return RedirectResponse(f"/announcements?user_id={user['id']}", status_code=303)


@app.post("/announcements/{announcement_id}/edit")
async def edit_announcement(request: Request, announcement_id: int) -> RedirectResponse:
    user = current_user(request)
    if not can_manage_announcements(user):
        raise HTTPException(status_code=403, detail="没有编辑公告的权限")
    form = await request.form()
    title = str(form.get("title") or "").strip()
    content = str(form.get("content") or "").strip()
    if not title or not content:
        raise HTTPException(status_code=400, detail="公告标题和内容不能为空")
    with get_db() as conn:
        row = conn.execute("SELECT id FROM announcements WHERE id = ?", (announcement_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="公告不存在")
        conn.execute(
            "UPDATE announcements SET title = ?, content = ?, updated_at = ? WHERE id = ?",
            (title, content, now_text(), announcement_id),
        )
    return RedirectResponse(f"/announcements?user_id={user['id']}", status_code=303)


@app.post("/announcements/{announcement_id}/toggle")
def toggle_announcement(request: Request, announcement_id: int) -> RedirectResponse:
    user = current_user(request)
    if not can_manage_announcements(user):
        raise HTTPException(status_code=403, detail="没有撤回或恢复公告的权限")
    with get_db() as conn:
        row = conn.execute("SELECT is_active FROM announcements WHERE id = ?", (announcement_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="公告不存在")
        next_active = 0 if row["is_active"] else 1
        conn.execute(
            "UPDATE announcements SET is_active = ?, updated_at = ? WHERE id = ?",
            (next_active, now_text(), announcement_id),
        )
    return RedirectResponse(f"/announcements?user_id={user['id']}", status_code=303)


@app.post("/announcements/mentions/{comment_id}/read")
def read_mention_notification(request: Request, comment_id: int) -> RedirectResponse:
    user = current_user(request)
    with get_db() as conn:
        row = conn.execute(
            "SELECT id FROM comments WHERE id = ? AND mention_user_id = ?",
            (comment_id, user["id"]),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="协作记录不存在或未提到当前用户")
        conn.execute(
            """
            INSERT INTO comment_reads (comment_id, user_id, read_at)
            VALUES (?, ?, ?)
            ON CONFLICT(comment_id, user_id) DO UPDATE SET read_at = excluded.read_at
            """,
            (comment_id, user["id"], now_text()),
        )
    return RedirectResponse(f"/announcements?user_id={user['id']}", status_code=303)


@app.get("/files", response_class=HTMLResponse)
def files_page(request: Request) -> HTMLResponse:
    user = current_user(request)
    filters = data_file_filters_from_request(request)
    files = enrich_data_file_permissions(data_files_for(filters), user)
    with get_db() as conn:
        logs = conn.execute("SELECT id, title FROM logs ORDER BY updated_at DESC, id DESC").fetchall()
    return templates.TemplateResponse(
        request,
        "files.html",
        context(
            request,
            {
                "files": files,
                "filters": filters,
                "logs": [dict(row) for row in logs],
                "can_upload_file": can_upload_data_file(user),
                "max_file_size_mb": MAX_DATA_FILE_SIZE // (1024 * 1024),
                "file_error": request.query_params.get("file_error", ""),
            },
        ),
    )


@app.post("/files/upload")
async def upload_data_file(request: Request) -> RedirectResponse:
    user = current_user(request)
    if not can_upload_data_file(user):
        return file_error_redirect(request, "Agent 只读，不能上传文件")
    form = await request.form()
    upload = form.get("file")
    if upload is None or not getattr(upload, "filename", ""):
        return file_error_redirect(request, "请选择要上传的文件")
    try:
        log_id = parse_optional_log_id(form.get("log_id"))
    except HTTPException as exc:
        return file_error_redirect(request, str(exc.detail))
    if log_id:
        try:
            get_log_for_action(log_id)
        except HTTPException:
            return file_error_redirect(request, "关联日志不存在")
    original_name = Path(upload.filename).name
    timestamp = now_text()
    today = timestamp[:10]
    with get_db() as conn:
        existing_file = conn.execute(
            "SELECT * FROM data_files WHERE uploader_id = ? AND original_name = ?",
            (user["id"], original_name),
        ).fetchone()
        count = conn.execute(
            "SELECT COUNT(*) AS count FROM data_files WHERE uploader_id = ? AND date(created_at) = ?",
            (user["id"], today),
        ).fetchone()["count"]
    if not existing_file and count >= MAX_DAILY_UPLOADS:
        return file_error_redirect(request, f"每日最多上传 {MAX_DAILY_UPLOADS} 个文件", log_id)

    suffix = Path(original_name).suffix
    stored_name = f"{uuid.uuid4().hex}{suffix}"
    target = DATA_FILES_DIR / stored_name
    size = 0
    with target.open("wb") as file_obj:
        while True:
            chunk = await upload.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_DATA_FILE_SIZE:
                file_obj.close()
                target.unlink(missing_ok=True)
                return file_error_redirect(request, f"单文件不能超过 {MAX_DATA_FILE_SIZE // (1024 * 1024)}MB", log_id)
            file_obj.write(chunk)

    with get_db() as conn:
        if existing_file:
            conn.execute(
                """
                UPDATE data_files
                SET log_id = ?, stored_name = ?, size = ?, content_type = ?, created_at = ?
                WHERE id = ?
                """,
                (log_id, stored_name, size, getattr(upload, "content_type", "") or "application/octet-stream", timestamp, existing_file["id"]),
            )
        else:
            conn.execute(
                """
                INSERT INTO data_files (log_id, uploader_id, original_name, stored_name, size, content_type, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (log_id, user["id"], original_name, stored_name, size, getattr(upload, "content_type", "") or "application/octet-stream", timestamp),
            )
    if existing_file:
        old_path = DATA_FILES_DIR / existing_file["stored_name"]
        if old_path != target:
            old_path.unlink(missing_ok=True)
    redirect_target = f"/logs/{log_id}?user_id={user['id']}#data-files" if log_id else f"/files?user_id={user['id']}"
    return RedirectResponse(redirect_target, status_code=303)


@app.get("/files/{file_id}/download")
def download_data_file(request: Request, file_id: int) -> FileResponse:
    user = current_user(request)
    file_row = data_file_by_id(file_id)
    if not can_download_data_file(user, file_row):
        raise HTTPException(status_code=403, detail="没有下载该文件的权限")
    path = DATA_FILES_DIR / file_row["stored_name"]
    if not path.exists():
        raise HTTPException(status_code=404, detail="文件实体不存在")
    return FileResponse(path, filename=file_row["original_name"], media_type=file_row["content_type"])


@app.post("/files/{file_id}/log")
async def update_data_file_log(request: Request, file_id: int) -> RedirectResponse:
    user = current_user(request)
    try:
        file_row = data_file_by_id(file_id)
    except HTTPException as exc:
        return file_error_redirect(request, str(exc.detail))
    form = await request.form()
    try:
        log_id = parse_optional_log_id(form.get("log_id"))
    except HTTPException as exc:
        return file_error_redirect(request, str(exc.detail))
    if not can_update_data_file_log(user, file_row, log_id):
        return file_error_redirect(request, "没有关联或解除关联该文件的权限")
    with get_db() as conn:
        conn.execute("UPDATE data_files SET log_id = ? WHERE id = ?", (log_id, file_id))
    return RedirectResponse(file_action_redirect(request), status_code=303)


@app.post("/files/{file_id}/delete")
def delete_data_file(request: Request, file_id: int) -> RedirectResponse:
    user = current_user(request)
    try:
        file_row = data_file_by_id(file_id)
    except HTTPException as exc:
        return file_error_redirect(request, str(exc.detail))
    if not can_delete_data_file(user, file_row):
        return file_error_redirect(request, "没有删除该文件的权限")
    path = DATA_FILES_DIR / file_row["stored_name"]
    with get_db() as conn:
        conn.execute("DELETE FROM data_files WHERE id = ?", (file_id,))
    path.unlink(missing_ok=True)
    return RedirectResponse(file_action_redirect(request), status_code=303)


@app.get("/api/agent/logs")
def agent_api_logs() -> dict[str, Any]:
    agent_api_user()
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT logs.*, owner.name AS owner_name, creator.name AS creator_name
            FROM logs
            JOIN users owner ON owner.id = logs.owner_id
            JOIN users creator ON creator.id = logs.creator_id
            ORDER BY logs.updated_at DESC, logs.id DESC
            """
        ).fetchall()
    logs = [
        log_to_api(row_to_log(row) | {"owner_name": row["owner_name"], "creator_name": row["creator_name"]})
        for row in rows
    ]
    return {"enabled": TEMP_AGENT_WRITE_API_ENABLED, "logs": logs}


@app.get("/api/agent/logs/{log_id}")
def agent_api_log(log_id: int) -> dict[str, Any]:
    agent_api_user()
    return {"enabled": TEMP_AGENT_WRITE_API_ENABLED, "log": log_to_api(log_with_names(log_id))}


@app.patch("/api/agent/logs/{log_id}")
async def agent_api_update_log(request: Request, log_id: int) -> JSONResponse:
    agent_api_user()
    log = get_log_for_action(log_id)
    try:
        payload = await request.json()
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="请求体必须是 JSON") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    form, owner_id = api_form_from_log_payload(log, payload)
    errors = validate_log_form(log["log_type"], form)
    if errors:
        return JSONResponse({"status": "error", "errors": errors}, status_code=400)
    fields = build_log_payload(log["log_type"], form)
    with get_db() as conn:
        conn.execute(
            """
            UPDATE logs
            SET title = ?, owner_id = ?, fields_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (title_from(log["log_type"], fields), owner_id, json.dumps(fields, ensure_ascii=False), now_text(), log_id),
        )
    return JSONResponse({"status": "ok", "log": log_to_api(log_with_names(log_id))})


@app.get("/logs/new", response_class=HTMLResponse)
def new_log(request: Request, log_type: str = "uav", template_id: int | None = None) -> HTMLResponse:
    user = current_user(request)
    if user["role"] == "agent":
        raise HTTPException(status_code=403, detail="Agent 只读，不能创建日志")
    if template_id is not None:
        template = get_template(template_id)
        return templates.TemplateResponse(
            request,
            "form.html",
            context(
                request,
                {
                    "mode": "new",
                    "log_type": CUSTOM_LOG_TYPE,
                    "template_id": template_id,
                    "log_config": {"label": template["schema"]["name"], "brief": [], "optional": []},
                    "custom_schema": template["schema"],
                    "custom_controls": template["schema"]["controls"],
                    "is_custom_log": True,
                    "fields": [],
                    "values": {},
                    "errors": [],
                    "owner_id": user["id"],
                },
            ),
        )
    if log_type not in LOG_TYPES:
        raise HTTPException(status_code=404, detail="日志类型不存在")
    return templates.TemplateResponse(
        request,
        "form.html",
        context(
            request,
            {
                "mode": "new",
                "log_type": log_type,
                "template_id": None,
                "log_config": LOG_TYPES[log_type],
                "custom_schema": None,
                "custom_controls": [],
                "is_custom_log": False,
                "fields": fields_for(log_type),
                "values": {},
                "errors": [],
                "owner_id": user["id"],
            },
        ),
    )


@app.post("/logs/new", response_class=HTMLResponse)
async def create_log(request: Request, log_type: str = "uav", template_id: int | None = None) -> Any:
    user = current_user(request)
    if user["role"] == "agent":
        raise HTTPException(status_code=403, detail="Agent 只读，不能创建日志")
    if template_id is not None:
        template = get_template(template_id)
        schema = template["schema"]
        form = parse_form_body(await request.body())
        errors = validate_custom_log_form(schema, form)
        owner_id = int(form.get("owner_id") or user["id"])
        if errors:
            return templates.TemplateResponse(
                request,
                "form.html",
                context(
                    request,
                    {
                        "mode": "new",
                        "log_type": CUSTOM_LOG_TYPE,
                        "template_id": template_id,
                        "log_config": {"label": schema["name"], "brief": [], "optional": []},
                        "custom_schema": schema,
                        "custom_controls": schema["controls"],
                        "is_custom_log": True,
                        "fields": [],
                        "values": sanitize_form_display_values(form),
                        "errors": errors,
                        "owner_id": owner_id,
                    },
                ),
                status_code=400,
            )
        fields = build_custom_log_payload(schema, form)
        timestamp = now_text()
        with get_db() as conn:
            cursor = conn.execute(
                """
                INSERT INTO logs (log_type, title, creator_id, owner_id, fields_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (CUSTOM_LOG_TYPE, title_from_custom(schema, fields), user["id"], owner_id, json.dumps(fields, ensure_ascii=False), timestamp, timestamp),
            )
            log_id = cursor.lastrowid
        return RedirectResponse(f"/logs/{log_id}?user_id={user['id']}", status_code=303)
    if log_type not in LOG_TYPES:
        raise HTTPException(status_code=404, detail="日志类型不存在")
    form = parse_form_body(await request.body())
    errors = validate_log_form(log_type, form)
    owner_id = int(form.get("owner_id") or user["id"])
    if errors:
        return templates.TemplateResponse(
            request,
            "form.html",
            context(
                request,
                {
                    "mode": "new",
                    "log_type": log_type,
                    "template_id": None,
                    "log_config": LOG_TYPES[log_type],
                    "custom_schema": None,
                    "custom_controls": [],
                    "is_custom_log": False,
                    "fields": fields_for(log_type),
                    "values": sanitize_form_display_values(form),
                    "errors": errors,
                    "owner_id": owner_id,
                },
            ),
            status_code=400,
        )
    fields = build_log_payload(log_type, form)
    timestamp = now_text()
    with get_db() as conn:
        cursor = conn.execute(
            """
            INSERT INTO logs (log_type, title, creator_id, owner_id, fields_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (log_type, title_from(log_type, fields), user["id"], owner_id, json.dumps(fields, ensure_ascii=False), timestamp, timestamp),
        )
        log_id = cursor.lastrowid
    return RedirectResponse(f"/logs/{log_id}?user_id={user['id']}", status_code=303)


@app.post("/logs/{log_id}/delete")
def delete_log(request: Request, log_id: int) -> RedirectResponse:
    user = current_user(request)
    log = get_log_for_action(log_id)
    if not can_edit(user, log):
        raise HTTPException(status_code=403, detail="没有删除该日志的权限")
    with get_db() as conn:
        attachments = conn.execute(
            """
            SELECT comment_attachments.stored_name
            FROM comment_attachments
            JOIN comments ON comments.id = comment_attachments.comment_id
            WHERE comments.log_id = ?
            """,
            (log_id,),
        ).fetchall()
        conn.execute(
            """
            DELETE FROM comment_attachments
            WHERE comment_id IN (SELECT id FROM comments WHERE log_id = ?)
            """,
            (log_id,),
        )
        conn.execute("DELETE FROM comments WHERE log_id = ?", (log_id,))
        conn.execute("UPDATE data_files SET log_id = NULL WHERE log_id = ?", (log_id,))
        conn.execute("DELETE FROM logs WHERE id = ?", (log_id,))
    for attachment in attachments:
        path = COMMENT_ATTACHMENTS_DIR / attachment["stored_name"]
        if path.exists():
            path.unlink()
    return RedirectResponse(f"/?user_id={user['id']}", status_code=303)


@app.post("/logs/{log_id}/comments")
async def create_comment(request: Request, log_id: int) -> RedirectResponse:
    user = current_user(request)
    await create_comment_from_request(request, log_id)
    return RedirectResponse(f"/logs/{log_id}?user_id={user['id']}#comments", status_code=303)


@app.post("/logs/{log_id}/comments/{comment_id}/reply")
async def create_reply(request: Request, log_id: int, comment_id: int) -> RedirectResponse:
    user = current_user(request)
    await create_comment_from_request(request, log_id, parent_id=comment_id)
    return RedirectResponse(f"/logs/{log_id}?user_id={user['id']}#comments", status_code=303)


@app.post("/logs/{log_id}/comments/{comment_id}/edit")
async def edit_comment(request: Request, log_id: int, comment_id: int) -> RedirectResponse:
    user = current_user(request)
    if not can_comment(user):
        raise HTTPException(status_code=403, detail="Agent 只读，不能编辑评论")
    form = await request.form()
    content = str(form.get("content") or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="评论内容不能为空")
    mention_raw = str(form.get("mention_user_id") or "").strip()
    mention_user_id = int(mention_raw) if mention_raw else None
    with get_db() as conn:
        row = conn.execute("SELECT * FROM comments WHERE id = ? AND log_id = ?", (comment_id, log_id)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="评论不存在")
        comment = dict(row)
        if not can_edit_comment(user, comment):
            raise HTTPException(status_code=403, detail="没有编辑该评论的权限")
        conn.execute(
            "UPDATE comments SET content = ?, mention_user_id = ?, edited_at = ? WHERE id = ?",
            (content, mention_user_id, now_text(), comment_id),
        )
    return RedirectResponse(f"/logs/{log_id}?user_id={user['id']}#comments", status_code=303)


@app.post("/logs/{log_id}/comments/{comment_id}/delete")
def delete_comment(request: Request, log_id: int, comment_id: int) -> RedirectResponse:
    user = current_user(request)
    get_log_for_action(log_id)
    with get_db() as conn:
        row = conn.execute("SELECT * FROM comments WHERE id = ? AND log_id = ?", (comment_id, log_id)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="评论不存在")
    comment = dict(row)
    if not can_delete_comment(user, comment):
        raise HTTPException(status_code=403, detail="没有删除该评论的权限")
    delete_comment_tree(comment_id)
    return RedirectResponse(f"/logs/{log_id}?user_id={user['id']}#comments", status_code=303)


@app.post("/uploads/process-image")
async def upload_process_image(request: Request) -> JSONResponse:
    user = current_user(request)
    if user["role"] == "agent":
        raise HTTPException(status_code=403, detail="Agent 只读，不能上传图片")
    form = await request.form()
    upload = form.get("image")
    if upload is None or not getattr(upload, "filename", ""):
        raise HTTPException(status_code=400, detail="缺少图片文件")
    content_type = getattr(upload, "content_type", "") or ""
    if not content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="只允许上传图片")
    original_name = Path(upload.filename).name
    suffix = Path(original_name).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg"}:
        suffix = ".png" if content_type == "image/png" else ".jpg"
    stored_name = f"{uuid.uuid4().hex}{suffix}"
    target = PROCESS_IMAGES_DIR / stored_name
    with target.open("wb") as file_obj:
        shutil.copyfileobj(upload.file, file_obj)
    return JSONResponse({"url": f"/process-images/{stored_name}"})


@app.get("/logs/{log_id}/export.md")
def export_log_markdown(log_id: int) -> Response:
    log = log_with_names(log_id)
    filename = export_filename(log, "md")
    return attachment_response(markdown_export(log), filename, "text/markdown; charset=utf-8")


@app.get("/logs/{log_id}/export.docx")
def export_log_docx(log_id: int) -> Response:
    log = log_with_names(log_id)
    filename = export_filename(log, "docx")
    return attachment_response(
        docx_export(log),
        filename,
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


@app.get("/logs/{log_id}", response_class=HTMLResponse)
def show_log(request: Request, log_id: int) -> HTMLResponse:
    user = current_user(request)
    log = log_with_names(log_id)
    comments = comments_for_log(log_id)
    mark_comment_permissions(comments, user)
    mention_count = mentioned_comment_count(comments, user)
    data_files = enrich_data_file_permissions(data_files_for(log_id=log_id), user)
    custom_controls = custom_controls_from_fields(log["fields"]) if log["log_type"] == CUSTOM_LOG_TYPE else []
    return templates.TemplateResponse(
        request,
        "detail.html",
        context(
            request,
            {
                "log": log,
                "editable": can_edit(user, log),
                "commentable": can_comment(user),
                "comments": comments,
                "mention_count": mention_count,
                "is_custom_log": log["log_type"] == CUSTOM_LOG_TYPE,
                "custom_controls": custom_controls,
                "process_record_images": process_record_images_from_fields(log["fields"]),
                "data_files": data_files,
                "linkable_data_files": linkable_data_files_for_log(user, log_id),
                "can_upload_file": can_upload_data_file(user),
                "file_error": request.query_params.get("file_error", ""),
                "max_file_size_mb": MAX_DATA_FILE_SIZE // (1024 * 1024),
            },
        ),
    )


@app.get("/logs/{log_id}/edit", response_class=HTMLResponse)
def edit_log(request: Request, log_id: int) -> HTMLResponse:
    user = current_user(request)
    with get_db() as conn:
        row = conn.execute("SELECT * FROM logs WHERE id = ?", (log_id,)).fetchone()
    log = row_to_log(row)
    if not log:
        raise HTTPException(status_code=404, detail="日志不存在")
    if not can_edit(user, log):
        raise HTTPException(status_code=403, detail="没有修改该日志的权限")
    if log["log_type"] == CUSTOM_LOG_TYPE:
        schema = log["fields"].get("_template_schema") if isinstance(log["fields"].get("_template_schema"), dict) else {"name": log["type_label"], "controls": []}
        return templates.TemplateResponse(
            request,
            "form.html",
            context(
                request,
                {
                    "mode": "edit",
                    "log": log,
                    "log_type": CUSTOM_LOG_TYPE,
                    "template_id": None,
                    "log_config": {"label": schema["name"], "brief": [], "optional": []},
                    "custom_schema": schema,
                    "custom_controls": schema["controls"],
                    "is_custom_log": True,
                    "fields": [],
                    "values": log["fields"],
                    "errors": [],
                    "owner_id": log["owner_id"],
                },
            ),
        )
    return templates.TemplateResponse(
        request,
        "form.html",
        context(
            request,
            {
                "mode": "edit",
                "log": log,
                "log_type": log["log_type"],
                "template_id": None,
                "log_config": LOG_TYPES[log["log_type"]],
                "custom_schema": None,
                "custom_controls": [],
                "is_custom_log": False,
                "fields": fields_for(log["log_type"]),
                "values": log["fields"],
                "errors": [],
                "owner_id": log["owner_id"],
            },
        ),
    )


@app.post("/logs/{log_id}/edit", response_class=HTMLResponse)
async def update_log(request: Request, log_id: int) -> Any:
    user = current_user(request)
    with get_db() as conn:
        row = conn.execute("SELECT * FROM logs WHERE id = ?", (log_id,)).fetchone()
    log = row_to_log(row)
    if not log:
        raise HTTPException(status_code=404, detail="日志不存在")
    if not can_edit(user, log):
        raise HTTPException(status_code=403, detail="没有修改该日志的权限")
    form = parse_form_body(await request.body())
    if log["log_type"] == CUSTOM_LOG_TYPE:
        schema = log["fields"].get("_template_schema") if isinstance(log["fields"].get("_template_schema"), dict) else {"name": log["type_label"], "controls": []}
        errors = validate_custom_log_form(schema, form)
        owner_id = int(form.get("owner_id") or log["owner_id"])
        if errors:
            return templates.TemplateResponse(
                request,
                "form.html",
                context(
                    request,
                    {
                        "mode": "edit",
                        "log": log,
                        "log_type": CUSTOM_LOG_TYPE,
                        "template_id": None,
                        "log_config": {"label": schema["name"], "brief": [], "optional": []},
                        "custom_schema": schema,
                        "custom_controls": schema["controls"],
                        "is_custom_log": True,
                        "fields": [],
                        "values": sanitize_form_display_values(form),
                        "errors": errors,
                        "owner_id": owner_id,
                    },
                ),
                status_code=400,
            )
        fields = build_custom_log_payload(schema, form)
        with get_db() as conn:
            conn.execute(
                """
                UPDATE logs
                SET title = ?, owner_id = ?, fields_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (title_from_custom(schema, fields), owner_id, json.dumps(fields, ensure_ascii=False), now_text(), log_id),
            )
        return RedirectResponse(f"/logs/{log_id}?user_id={user['id']}", status_code=303)
    errors = validate_log_form(log["log_type"], form)
    owner_id = int(form.get("owner_id") or log["owner_id"])
    if errors:
        return templates.TemplateResponse(
            request,
            "form.html",
            context(
                request,
                {
                    "mode": "edit",
                    "log": log,
                    "log_type": log["log_type"],
                    "template_id": None,
                    "log_config": LOG_TYPES[log["log_type"]],
                    "custom_schema": None,
                    "custom_controls": [],
                    "is_custom_log": False,
                    "fields": fields_for(log["log_type"]),
                    "values": sanitize_form_display_values(form),
                    "errors": errors,
                    "owner_id": owner_id,
                },
            ),
            status_code=400,
        )
    fields = build_log_payload(log["log_type"], form)
    with get_db() as conn:
        conn.execute(
            """
            UPDATE logs
            SET title = ?, owner_id = ?, fields_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (title_from(log["log_type"], fields), owner_id, json.dumps(fields, ensure_ascii=False), now_text(), log_id),
        )
    return RedirectResponse(f"/logs/{log_id}?user_id={user['id']}", status_code=303)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
