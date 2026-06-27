from __future__ import annotations

import tempfile
import zipfile
import base64
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient

import app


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
        app.init_db()

        with TestClient(app.app) as client:
            response = client.get("/")
            assert response.status_code == 200
            assert "日志列表" in response.text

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
            assert "可编辑" in detail.text

            agent_detail = client.get(created.headers["location"].replace("user_id=1", "user_id=4"))
            assert agent_detail.status_code == 200
            assert "只读" in agent_detail.text

            log_id = created.headers["location"].split("/logs/")[1].split("?")[0]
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

            reply = client.post(
                f"/logs/{log_id}/comments/1/reply?user_id=2",
                data={"content": "回复评论", "mention_user_id": "1"},
                follow_redirects=False,
            )
            assert reply.status_code == 303
            replied_detail = client.get(f"/logs/{log_id}?user_id=1")
            assert "回复评论" in replied_detail.text
            assert "@用户1" in replied_detail.text

            agent_comment = client.post(f"/logs/{log_id}/comments?user_id=4", data={"content": "Agent 评论"})
            assert agent_comment.status_code == 403

            denied_comment_delete = client.post(f"/logs/{log_id}/comments/1/delete?user_id=2", follow_redirects=False)
            assert denied_comment_delete.status_code == 403

            author_reply_delete = client.post(f"/logs/{log_id}/comments/2/delete?user_id=2", follow_redirects=False)
            assert author_reply_delete.status_code == 303
            after_reply_delete = client.get(f"/logs/{log_id}?user_id=1")
            assert "回复评论" not in after_reply_delete.text
            assert "第一条评论" in after_reply_delete.text

            admin_comment_delete = client.post(f"/logs/{log_id}/comments/1/delete?user_id=3", follow_redirects=False)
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
            assert "阶段一冒烟测试" in markdown.text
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
            assert "阶段一冒烟测试" in document_xml
            assert "测试初步结果" in document_xml
            assert "过程记录文字" in document_xml
            assert "导出评论" not in document_xml
            assert "[图片]" not in document_xml
            assert "2、作业信息" in document_xml
            assert '<w:jc w:val="center"/>' in document_xml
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
            denied = client.post(f"/logs/{deletable_log_id}/delete?user_id=2", follow_redirects=False)
            assert denied.status_code == 403
            deleted = client.post(f"/logs/{deletable_log_id}/delete?user_id=3", follow_redirects=False)
            assert deleted.status_code == 303
            deleted_detail = client.get(f"/logs/{deletable_log_id}?user_id=3")
            assert deleted_detail.status_code == 404

    print("smoke test passed")


if __name__ == "__main__":
    main()
