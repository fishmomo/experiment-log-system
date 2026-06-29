# 修改代码需先获得用户明确同意。

# AGENTS.md

## 项目目标

本项目建设“试验日志记录系统”，优先完成日志系统主流程，再逐步实现评论、导出、文件存储、公告栏和 Agent 只读 MCP 能力。

## 当前技术路线

- Python 环境：`byw_py314`
- Web 框架：FastAPI
- 模板：Jinja2
- 数据库：SQLite
- 前端：服务端渲染页面，少量原生 JavaScript

## 开发原则

- 日志系统优先，其他模块后置。
- 当前存在临时 MCP 写入能力用于联调，后续应关闭写入或改为正式鉴权。
- 每次实现后更新人工校验记录。
- 简报信息为必填，但应符合业务逻辑条件，不能为了字段完整而强制作业时间等不适用内容。
- Agent 角色只读，不能创建、编辑、删除或上传。
- 优先保持实现简单、可运行、可人工测评。

## 运行命令

```powershell
.\run_server.cmd
```

或：

```powershell
conda run -n byw_py314 uvicorn app:app --host 127.0.0.1 --port 28020 --reload
```

## 校验命令

```powershell
conda run -n byw_py314 python smoke_test.py
```

如果 `conda run` 受到 PowerShell profile 影响，可使用：

```powershell
C:\Users\YUJIE\.conda\envs\byw_py314\python.exe smoke_test.py
```

## 重要文档

- `试验日志记录系统需求.md`：需求主文档。
- `实施步骤与人工测评清单.md`：分阶段实施与验收标准。
- `人工校验.md`：人工测评记录、问题提交和解决情况。

## 变更要求

- 修改业务逻辑时，同步更新 `smoke_test.py` 或补充新的可复现校验。
- 修改人工测评发现的问题时，同步更新 `人工校验.md`。
- 不提交运行产物：`data/*.db`、`tmp/`、`__pycache__/`、日志文件。
