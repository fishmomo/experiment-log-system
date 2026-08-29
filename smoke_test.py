from __future__ import annotations

import asyncio
import json
import tempfile
import zipfile
import base64
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient

import app
import mcp_server


def main() -> None:
    tiny_png = (
        "data:image/png;base64,"
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII="
    )
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
        app.DATA_DIR = Path(temp_dir)
        app.DB_PATH = Path(temp_dir) / "app.db"
        app.COMMENT_ATTACHMENTS_DIR = Path(temp_dir) / "comment_attachments"
        app.COMMENT_ATTACHMENTS_DIR.mkdir(parents=True, exist_ok=True)
        app.PROCESS_IMAGES_DIR = Path(temp_dir) / "process_images"
        app.PROCESS_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        app.DATA_FILES_DIR = Path(temp_dir) / "data_files"
        app.DATA_FILES_DIR.mkdir(parents=True, exist_ok=True)
        app.init_db()

        with TestClient(app.app) as client:
            response = client.get("/")
            assert response.status_code == 200
            assert "日志列表" in response.text
            assert "styles.css?v=" in response.text

            templates_page = client.get("/templates?user_id=1")
            assert templates_page.status_code == 200
            assert "自定义日志模板" in templates_page.text
            assert "日志模板" in templates_page.text
            agent_template_page = client.get("/templates/new?user_id=6")
            assert agent_template_page.status_code == 403
            custom_schema = {
                "name": "外场自定义模板",
                "controls": [
                    {"id": "section", "type": "heading", "label": "简报信息"},
                    {"id": "task", "type": "text", "label": "任务名称", "required": True},
                    {"id": "work_date", "type": "date", "label": "作业日期", "required": True},
                    {"id": "weather", "type": "select", "label": "天气类型", "options": ["晴", "阴", "雨"]},
                    {"id": "record", "type": "richtext", "label": "过程记录", "wide": True},
                    {"id": "params", "type": "table", "label": "参数表", "columns": ["频率", "时段"], "wide": True},
                ],
            }
            create_template = client.post(
                "/templates/new?user_id=1",
                data={"schema_json": json.dumps(custom_schema, ensure_ascii=False), "description": "用于外场快速记录"},
                follow_redirects=False,
            )
            assert create_template.status_code == 303
            templates_page = client.get("/templates?user_id=2")
            assert "外场自定义模板" in templates_page.text
            assert "用于外场快速记录" in templates_page.text
            template_id = app.get_template(1)["id"]
            custom_new_page = client.get(f"/logs/new?template_id={template_id}&user_id=2")
            assert custom_new_page.status_code == 200
            assert "任务名称" in custom_new_page.text
            assert "参数表" in custom_new_page.text
            custom_created = client.post(
                f"/logs/new?template_id={template_id}&user_id=2",
                data={
                    "owner_id": "2",
                    "custom_task": "自定义模板冒烟",
                    "custom_work_date": "2026-07-02",
                    "custom_weather": "阴",
                    "custom_record": "<div>自定义过程记录</div>",
                    "custom_params": json.dumps([{"频率": "100Hz", "时段": "10:00-10:10"}], ensure_ascii=False),
                },
                follow_redirects=False,
            )
            assert custom_created.status_code == 303
            custom_detail = client.get(custom_created.headers["location"])
            assert custom_detail.status_code == 200
            assert "外场自定义模板" in custom_detail.text
            assert "自定义模板冒烟" in custom_detail.text
            assert "100Hz" in custom_detail.text
            custom_md = client.get(custom_created.headers["location"].split("?")[0] + "/export.md")
            assert custom_md.status_code == 200
            assert "参数表" in custom_md.text
            assert "自定义过程记录" in custom_md.text
            custom_docx = client.get(custom_created.headers["location"].split("?")[0] + "/export.docx")
            assert custom_docx.status_code == 200
            assert "wordprocessingml.document" in custom_docx.headers["content-type"]

            uploaded_image = client.post(
                "/uploads/process-image?user_id=1",
                files={"image": ("process.png", base64.b64decode(tiny_png.split(",", 1)[1]), "image/png")},
            )
            assert uploaded_image.status_code == 200
            image_url = uploaded_image.json()["url"]

            payload = {
                "owner_id": "1",
                "flight_date": "2026-06-26",
                "purpose": "阶段一冒烟测试",
                "takeoff_time": "09:00",
                "landing_time": "10:00",
                "operation_done": "是",
                "operation_method": "声波发生器",
                "operation_start_time": "09:10",
                "operation_end_time": "09:50",
                "operation_status": "测试作业情况",
                "process_record": (
                    '过程记录文字<br>'
                    '<script>alert(1)</script><img src="/process-images/bad.png" onerror="alert(1)">'
                    '<svg onload="alert(2)"></svg><a href="javascript:alert(3)">危险链接</a>'
                    f'<div class="image-grid"><figure><img src="{image_url}" style="width:420px;max-width:100%" alt="过程记录图片">'
                    '<div class="image-caption">图注：测试图片</div></figure></div>'
                ),
                "weather_environment": "测试气象条件",
                "initial_result": "测试初步结果",
            }
            created = client.post("/logs/new?log_type=uav&user_id=1", data=payload, follow_redirects=False)
            assert created.status_code == 303

            detail = client.get(created.headers["location"])
            assert detail.status_code == 200
            assert "阶段一冒烟测试" in detail.text
            assert "声波发生器" in detail.text
            assert image_url in detail.text
            assert "data:image/png;base64" not in detail.text
            assert "图注：测试图片" in detail.text
            assert "alert(1)" not in detail.text.lower()
            assert "onerror" not in detail.text.lower()
            assert "javascript:" not in detail.text.lower()
            assert "<svg" not in detail.text.lower()
            assert "可编辑" in detail.text
            assert "/image-viewer?src=" not in detail.text
            assert "data-image-dialog" in detail.text
            assert "data-image-zoom=\"in\"" in detail.text

            agent_detail = client.get(created.headers["location"].replace("user_id=1", "user_id=6"))
            assert agent_detail.status_code == 200
            assert "只读" in agent_detail.text

            agent_api_list = client.get("/api/agent/logs")
            assert agent_api_list.status_code == 200
            assert agent_api_list.json()["enabled"] is True
            assert agent_api_list.json()["logs"][0]["title"] == "2026-06-26 - 阶段一冒烟测试"

            log_id = created.headers["location"].split("/logs/")[1].split("?")[0]
            agent_api_detail = client.get(f"/api/agent/logs/{log_id}")
            assert agent_api_detail.status_code == 200
            assert agent_api_detail.json()["log"]["fields"]["purpose"] == "阶段一冒烟测试"
            agent_api_invalid = client.patch(
                f"/api/agent/logs/{log_id}",
                json={"fields": {"purpose": ""}},
            )
            assert agent_api_invalid.status_code == 400
            assert "试验目的为必填项" in agent_api_invalid.text
            agent_api_edit = client.patch(
                f"/api/agent/logs/{log_id}",
                json={
                    "owner_id": 2,
                    "fields": {
                        "purpose": "Agent 接口编辑测试",
                        "process_record": (
                            '过程记录文字<script>alert(1)</script>'
                            f'<div class="image-grid"><figure><img src="{image_url}" style="width:420px;max-width:100%" alt="过程记录图片">'
                            '<div class="image-caption">图注：测试图片</div></figure></div>'
                        ),
                    },
                },
            )
            assert agent_api_edit.status_code == 200
            edited_log = agent_api_edit.json()["log"]
            assert edited_log["owner_id"] == 2
            assert edited_log["title"] == "2026-06-26 - Agent 接口编辑测试"
            assert "过程记录文字" in edited_log["fields"]["process_record"]
            assert image_url in edited_log["fields"]["process_record"]
            assert "alert(1)" not in agent_api_edit.text

            mcp_tools = asyncio.run(mcp_server.mcp.list_tools())
            assert "edit_log" in {tool.name for tool in mcp_tools}
            asyncio.run(
                mcp_server.mcp.call_tool(
                    "edit_log",
                    {
                        "log_id": int(log_id),
                        "owner_id": 1,
                        "fields": {
                            "purpose": "MCP 编辑测试",
                            "process_record": (
                                '过程记录文字<script>alert(1)</script>'
                                f'<div class="image-grid"><figure><img src="{image_url}" style="width:420px;max-width:100%" alt="过程记录图片">'
                                '<div class="image-caption">图注：测试图片</div></figure></div>'
                            ),
                        },
                    },
                )
            )
            mcp_payload = mcp_server.get_log_data(int(log_id))
            assert mcp_payload["log"]["title"] == "2026-06-26 - MCP 编辑测试"
            try:
                asyncio.run(mcp_server.mcp.call_tool("edit_log", {"log_id": int(log_id), "fields": {"purpose": ""}}))
            except Exception as exc:
                assert "试验目的为必填项" in str(exc)
            else:
                raise AssertionError("MCP edit_log should reject missing purpose")

            data_upload = client.post(
                "/files/upload?user_id=1",
                data={"log_id": log_id},
                files={"file": ("sample.txt", b"sample data", "text/plain")},
                follow_redirects=False,
            )
            assert data_upload.status_code == 303
            files_page = client.get("/files?user_id=1")
            assert files_page.status_code == 200
            assert "sample.txt" in files_page.text
            assert f"/logs/{log_id}?user_id=1" in files_page.text
            log_files = client.get(f"/logs/{log_id}?user_id=1")
            assert 'id="data-files"' in log_files.text
            assert "sample.txt" in log_files.text
            download = client.get("/files/1/download?user_id=6")
            assert download.status_code == 200
            assert download.content == b"sample data"
            same_name_overwrite = client.post(
                "/files/upload?user_id=1",
                data={"log_id": ""},
                files={"file": ("sample.txt", b"replacement data", "text/plain")},
                follow_redirects=False,
            )
            assert same_name_overwrite.status_code == 303
            overwritten_download = client.get("/files/1/download?user_id=1")
            assert overwritten_download.status_code == 200
            assert overwritten_download.content == b"replacement data"
            overwritten_page = client.get("/files?user_id=1")
            assert "未关联" in overwritten_page.text
            with app.get_db() as conn:
                sample_count = conn.execute(
                    "SELECT COUNT(*) AS count FROM data_files WHERE uploader_id = 1 AND original_name = 'sample.txt'"
                ).fetchone()["count"]
            assert sample_count == 1
            old_daily_limit = app.MAX_DAILY_UPLOADS
            app.MAX_DAILY_UPLOADS = 1
            daily_limit_upload = client.post(
                "/files/upload?user_id=1",
                files={"file": ("daily-limit.txt", b"x", "text/plain")},
                follow_redirects=False,
            )
            app.MAX_DAILY_UPLOADS = old_daily_limit
            assert daily_limit_upload.status_code == 303
            daily_limit_page = client.get(daily_limit_upload.headers["location"])
            assert "操作失败" in daily_limit_page.text
            assert "每日最多上传" in daily_limit_page.text
            agent_upload = client.post(
                "/files/upload?user_id=6",
                files={"file": ("agent.txt", b"x", "text/plain")},
                follow_redirects=False,
            )
            assert agent_upload.status_code == 303
            agent_upload_page = client.get(agent_upload.headers["location"])
            assert "操作失败" in agent_upload_page.text
            assert "Agent 只读，不能上传文件" in agent_upload_page.text
            invalid_upload_log = client.post(
                "/files/upload?user_id=1",
                data={"log_id": "abc"},
                files={"file": ("bad-log.txt", b"x", "text/plain")},
                follow_redirects=False,
            )
            assert invalid_upload_log.status_code == 303
            invalid_upload_page = client.get(invalid_upload_log.headers["location"])
            assert "操作失败" in invalid_upload_page.text
            assert "日志 ID 无效" in invalid_upload_page.text
            old_limit = app.MAX_DATA_FILE_SIZE
            app.MAX_DATA_FILE_SIZE = 4
            too_large_upload = client.post(
                "/files/upload?user_id=1",
                files={"file": ("too-large.txt", b"12345", "text/plain")},
                follow_redirects=False,
            )
            app.MAX_DATA_FILE_SIZE = old_limit
            assert too_large_upload.status_code == 303
            too_large_page = client.get(too_large_upload.headers["location"])
            assert "操作失败" in too_large_page.text
            assert "单文件不能超过" in too_large_page.text
            denied_file_unlink = client.post(
                "/files/1/log?user_id=3",
                data={"log_id": ""},
                follow_redirects=False,
            )
            assert denied_file_unlink.status_code == 303
            denied_file_unlink_page = client.get(denied_file_unlink.headers["location"])
            assert "操作失败" in denied_file_unlink_page.text
            assert "没有关联或解除关联该文件的权限" in denied_file_unlink_page.text
            uploader_file_unlink = client.post(
                "/files/1/log?user_id=1",
                data={"log_id": ""},
                follow_redirects=False,
            )
            assert uploader_file_unlink.status_code == 303
            uploader_file_relink = client.post(
                "/files/1/log?user_id=1",
                data={"log_id": log_id},
                follow_redirects=False,
            )
            assert uploader_file_relink.status_code == 303
            agent_file_link = client.post(
                "/files/1/log?user_id=6",
                data={"log_id": log_id},
                follow_redirects=False,
            )
            assert agent_file_link.status_code == 303
            agent_file_link_page = client.get(agent_file_link.headers["location"])
            assert "操作失败" in agent_file_link_page.text
            assert "没有关联或解除关联该文件的权限" in agent_file_link_page.text
            invalid_file_link = client.post(
                "/files/1/log?user_id=1",
                data={"log_id": "abc"},
                follow_redirects=False,
            )
            assert invalid_file_link.status_code == 303
            invalid_link_page = client.get(invalid_file_link.headers["location"])
            assert "操作失败" in invalid_link_page.text
            assert "日志 ID 无效" in invalid_link_page.text
            admin_delete_upload = client.post(
                "/files/upload?user_id=2",
                files={"file": ("admin-delete.txt", b"delete me", "text/plain")},
                follow_redirects=False,
            )
            assert admin_delete_upload.status_code == 303
            admin_file_delete = client.post("/files/2/delete?user_id=5", follow_redirects=False)
            assert admin_file_delete.status_code == 303
            deleted_file_download = client.get("/files/2/download?user_id=5")
            assert deleted_file_download.status_code == 404
            owner_delete_upload = client.post(
                "/files/upload?user_id=1",
                files={"file": ("owner-delete.txt", b"delete mine", "text/plain")},
                follow_redirects=False,
            )
            assert owner_delete_upload.status_code == 303
            owner_file_delete = client.post("/files/3/delete?user_id=1", follow_redirects=False)
            assert owner_file_delete.status_code == 303
            agent_file_delete = client.post("/files/1/delete?user_id=6", follow_redirects=False)
            assert agent_file_delete.status_code == 303
            agent_file_delete_page = client.get(agent_file_delete.headers["location"])
            assert "操作失败" in agent_file_delete_page.text
            assert "没有删除该文件的权限" in agent_file_delete_page.text
            shared_file_upload = client.post(
                "/files/upload?user_id=2",
                files={"file": ("shared.txt", b"shared", "text/plain")},
                follow_redirects=False,
            )
            assert shared_file_upload.status_code == 303
            log_owner_link = client.post(
                "/files/4/log?user_id=1",
                data={"log_id": log_id},
                follow_redirects=False,
            )
            assert log_owner_link.status_code == 303
            log_owner_unlink = client.post(
                "/files/4/log?user_id=1",
                data={"log_id": ""},
                follow_redirects=False,
            )
            assert log_owner_unlink.status_code == 303
            log_owner_delete_other_file = client.post("/files/4/delete?user_id=1", follow_redirects=False)
            assert log_owner_delete_other_file.status_code == 303
            log_owner_delete_page = client.get(log_owner_delete_other_file.headers["location"])
            assert "操作失败" in log_owner_delete_page.text
            assert "没有删除该文件的权限" in log_owner_delete_page.text
            files_after_actions = client.get("/files?user_id=1")
            assert 'class="data-file-card is-management"' in files_after_actions.text
            assert "data-file-linked-log" in files_after_actions.text
            assert 'action="/files/1/log?user_id=1&next=/files%3Fuser_id=1"' in files_after_actions.text
            assert 'action="/files/1/delete?user_id=1&next=/files%3Fuser_id=1"' in files_after_actions.text
            comment = client.post(
                f"/logs/{log_id}/comments?user_id=1",
                data={"content": "第一条评论", "mention_user_id": "2"},
                files={"attachment": ("note.txt", b"attachment text", "text/plain")},
                follow_redirects=False,
            )
            assert comment.status_code == 303
            commented_detail = client.get(f"/logs/{log_id}?user_id=1")
            assert "第一条评论" in commented_detail.text
            assert "@用户2" in commented_detail.text
            assert "note.txt" in commented_detail.text
            mentioned_detail = client.get(f"/logs/{log_id}?user_id=2")
            assert "当前有 1 条记录提到了你" in mentioned_detail.text
            assert "is-mentioned" in mentioned_detail.text
            denied_comment_edit = client.post(
                f"/logs/{log_id}/comments/1/edit?user_id=2",
                data={"content": "越权编辑", "mention_user_id": "1"},
                follow_redirects=False,
            )
            assert denied_comment_edit.status_code == 403
            author_comment_edit = client.post(
                f"/logs/{log_id}/comments/1/edit?user_id=1",
                data={"content": "第一条评论已编辑", "mention_user_id": "2"},
                follow_redirects=False,
            )
            assert author_comment_edit.status_code == 303
            edited_detail = client.get(f"/logs/{log_id}?user_id=1")
            assert "第一条评论已编辑" in edited_detail.text
            assert "已编辑" in edited_detail.text
            assert 'class="comment-actions"' in edited_detail.text
            assert 'data-toggle-comment-panel="reply-1"' in edited_detail.text
            assert 'data-toggle-comment-panel="edit-1"' in edited_detail.text
            assert 'class="comment-panel is-hidden"' in edited_detail.text
            assert 'class="comment-action danger-action"' in edited_detail.text

            reply = client.post(
                f"/logs/{log_id}/comments/1/reply?user_id=2",
                data={"content": "回复评论", "mention_user_id": "1"},
                follow_redirects=False,
            )
            assert reply.status_code == 303
            replied_detail = client.get(f"/logs/{log_id}?user_id=1")
            assert "回复评论" in replied_detail.text
            assert "@用户1" in replied_detail.text

            announcements_user2 = client.get("/announcements?user_id=2")
            assert announcements_user2.status_code == 200
            assert "公告栏" in announcements_user2.text
            assert "未读" in announcements_user2.text
            assert "这条协作记录提到了你" in announcements_user2.text
            assert "第一条评论已编辑" not in announcements_user2.text
            assert "MCP 编辑测试" in announcements_user2.text
            assert 'title="未读 @ 协作记录">1</strong>' in announcements_user2.text
            assert 'title="未读 @ 协作记录">1</span>' in announcements_user2.text
            nav_with_badge = client.get("/?user_id=2")
            assert 'title="未读 @ 协作记录">1</strong>' in nav_with_badge.text
            read_mention = client.post("/announcements/mentions/1/read?user_id=2", follow_redirects=False)
            assert read_mention.status_code == 303
            announcements_user2_read = client.get("/announcements?user_id=2")
            assert "已阅" in announcements_user2_read.text
            assert "第一条评论已编辑" in announcements_user2_read.text
            assert "查看日志" in announcements_user2_read.text
            nav_after_read = client.get("/?user_id=2")
            assert 'class="nav-badge"' not in nav_after_read.text
            forbidden_read = client.post("/announcements/mentions/1/read?user_id=3", follow_redirects=False)
            assert forbidden_read.status_code == 404

            denied_announcement = client.post(
                "/announcements?user_id=1",
                data={"title": "普通用户公告", "content": "不应允许"},
                follow_redirects=False,
            )
            assert denied_announcement.status_code == 403
            created_announcement = client.post(
                "/announcements?user_id=5",
                data={"title": "阶段公告", "content": "请关注今日复盘。"},
                follow_redirects=False,
            )
            assert created_announcement.status_code == 303
            announcement_page = client.get("/announcements?user_id=1")
            assert "阶段公告" in announcement_page.text
            assert "请关注今日复盘。" in announcement_page.text
            edited_announcement = client.post(
                "/announcements/1/edit?user_id=5",
                data={"title": "阶段公告更新", "content": "复盘时间调整。"},
                follow_redirects=False,
            )
            assert edited_announcement.status_code == 303
            updated_announcement_page = client.get("/announcements?user_id=1")
            assert "阶段公告更新" in updated_announcement_page.text
            assert "复盘时间调整。" in updated_announcement_page.text
            retracted_announcement = client.post("/announcements/1/toggle?user_id=5", follow_redirects=False)
            assert retracted_announcement.status_code == 303
            regular_after_retract = client.get("/announcements?user_id=1")
            assert "阶段公告更新" not in regular_after_retract.text
            admin_after_retract = client.get("/announcements?user_id=5")
            assert "阶段公告更新" in admin_after_retract.text
            assert "已撤回" in admin_after_retract.text

            agent_comment = client.post(f"/logs/{log_id}/comments?user_id=6", data={"content": "Agent 评论"})
            assert agent_comment.status_code == 403

            denied_comment_delete = client.post(f"/logs/{log_id}/comments/1/delete?user_id=2", follow_redirects=False)
            assert denied_comment_delete.status_code == 403

            author_reply_delete = client.post(f"/logs/{log_id}/comments/2/delete?user_id=2", follow_redirects=False)
            assert author_reply_delete.status_code == 303
            after_reply_delete = client.get(f"/logs/{log_id}?user_id=1")
            assert "回复评论" not in after_reply_delete.text
            assert "第一条评论已编辑" in after_reply_delete.text

            admin_comment_delete = client.post(f"/logs/{log_id}/comments/1/delete?user_id=5", follow_redirects=False)
            assert admin_comment_delete.status_code == 303
            after_comment_delete = client.get(f"/logs/{log_id}?user_id=1")
            assert "第一条评论" not in after_comment_delete.text

            export_comment = client.post(
                f"/logs/{log_id}/comments?user_id=1",
                data={"content": "导出评论", "mention_user_id": "2"},
                follow_redirects=False,
            )
            assert export_comment.status_code == 303
            markdown = client.get(f"/logs/{log_id}/export.md")
            assert markdown.status_code == 200
            assert "text/markdown" in markdown.headers["content-type"]
            assert "MCP 编辑测试" in markdown.text
            assert "测试初步结果" in markdown.text
            assert "过程记录文字" in markdown.text
            assert "图注：测试图片" in markdown.text
            assert "![过程记录图片1](/process-images/" in markdown.text
            assert "<img" not in markdown.text
            assert "image-grid" not in markdown.text
            assert "[图片]" not in markdown.text
            assert "导出评论" not in markdown.text

            docx = client.get(f"/logs/{log_id}/export.docx")
            assert docx.status_code == 200
            assert "wordprocessingml.document" in docx.headers["content-type"]
            with zipfile.ZipFile(BytesIO(docx.content)) as archive:
                document_xml = archive.read("word/document.xml").decode("utf-8")
                media_names = [name for name in archive.namelist() if name.startswith("word/media/")]
            assert "MCP 编辑测试" in document_xml
            assert "测试初步结果" in document_xml
            assert "过程记录文字" in document_xml
            assert "导出评论" not in document_xml
            assert "[图片]" not in document_xml
            assert "2、作业信息" in document_xml
            assert '<w:jc w:val="center"/>' in document_xml
            assert 'cx="2095500"' in document_xml
            assert media_names

            sound_payload = {
                "owner_id": "1",
                "date": "2026-06-28",
                "purpose": "声波表格测试",
                "weather_type": "晴",
                "operation_status": "正常",
                "observation_status": "正常",
                "initial_result": "正常",
                "frequency_period_rows": '[{"frequency":"20Hz","period":"09:00-09:10"},{"frequency":"30Hz","period":"10:00-10:10"}]',
                "sound_pressure_1m": "80dB",
            }
            sound_created = client.post("/logs/new?log_type=sound_wave&user_id=1", data=sound_payload, follow_redirects=False)
            assert sound_created.status_code == 303
            sound_log_id = sound_created.headers["location"].split("/logs/")[1].split("?")[0]
            sound_detail = client.get(sound_created.headers["location"])
            assert "20Hz" in sound_detail.text
            assert "09:00-09:10" in sound_detail.text
            assert "30Hz" in sound_detail.text
            sound_markdown = client.get(f"/logs/{sound_log_id}/export.md")
            assert "| 序号 | 频率 | 时段 |" in sound_markdown.text
            assert "|:---:|:---:|:---:|" in sound_markdown.text
            assert "| 1 | 20Hz | 09:00-09:10 |" in sound_markdown.text
            assert "| 2 | 30Hz | 10:00-10:10 |" in sound_markdown.text
            sound_docx = client.get(f"/logs/{sound_log_id}/export.docx")
            assert sound_docx.status_code == 200
            with zipfile.ZipFile(BytesIO(sound_docx.content)) as archive:
                sound_document_xml = archive.read("word/document.xml").decode("utf-8")
            assert "频率" in sound_document_xml
            assert "时段" in sound_document_xml
            assert "20Hz" in sound_document_xml
            assert "09:00-09:10" in sound_document_xml
            assert "30Hz" in sound_document_xml

            no_operation_payload = {
                "owner_id": "1",
                "flight_date": "2026-06-27",
                "purpose": "未作业日志测试",
                "takeoff_time": "09:00",
                "landing_time": "10:00",
                "operation_done": "否",
                "weather_environment": "测试气象条件",
                "initial_result": "测试初步结果",
            }
            no_operation = client.post("/logs/new?log_type=uav&user_id=1", data=no_operation_payload, follow_redirects=False)
            assert no_operation.status_code == 303

            missing_end_time = dict(payload)
            missing_end_time["operation_end_time"] = ""
            failed = client.post("/logs/new?log_type=uav&user_id=1", data=missing_end_time)
            assert failed.status_code == 400
            assert "作业结束时间为必填项" in failed.text
            assert "alert(1)" not in failed.text.lower()
            assert "onerror" not in failed.text.lower()
            assert "javascript:" not in failed.text.lower()

            missing_method = dict(payload)
            missing_method["operation_method"] = ""
            failed_method = client.post("/logs/new?log_type=uav&user_id=1", data=missing_method)
            assert failed_method.status_code == 400
            assert "作业手段为必填项" in failed_method.text

            new_form = client.get("/logs/new?log_type=uav&user_id=1")
            assert new_form.status_code == 200
            assert "暖云焰条（长）" in new_form.text
            assert "吸湿剂粉剂" in new_form.text
            assert 'class="form-section full wide-field"' in new_form.text

            deletable = client.post("/logs/new?log_type=uav&user_id=1", data=payload, follow_redirects=False)
            assert deletable.status_code == 303
            deletable_log_id = deletable.headers["location"].split("/logs/")[1].split("?")[0]
            linked_delete_file = client.post(
                "/files/upload?user_id=1",
                data={"log_id": deletable_log_id},
                files={"file": ("linked-delete.txt", b"keep file", "text/plain")},
                follow_redirects=False,
            )
            assert linked_delete_file.status_code == 303
            denied = client.post(f"/logs/{deletable_log_id}/delete?user_id=2", follow_redirects=False)
            assert denied.status_code == 403
            deleted = client.post(f"/logs/{deletable_log_id}/delete?user_id=5", follow_redirects=False)
            assert deleted.status_code == 303
            deleted_detail = client.get(f"/logs/{deletable_log_id}?user_id=5")
            assert deleted_detail.status_code == 404
            files_after_log_delete = client.get("/files?user_id=1")
            assert "linked-delete.txt" in files_after_log_delete.text
            assert "未关联" in files_after_log_delete.text

    print("smoke test passed")


if __name__ == "__main__":
    main()
