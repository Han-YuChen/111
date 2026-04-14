## 城市空气质量时空分析与预测智能决策平台

本项目为“大数据实践赛（环境与人类发展大数据领域）”设计的完整示例代码框架，包含：

- 后端：FastAPI + SQLite/MySQL（可切换），JWT 身份认证，MD5 密码摘要封装、操作日志与数据审计、多源数据采集、异常检测、混合预测模型（LSTM + Prophet 预留接口）、污染溯源与情景模拟接口、AI 大模型调用封装。
- 前端：预留 `frontend/` 目录（后续补充 React + ECharts + Three.js/DataV 等 2D/3D 可视化驾驶舱页面）。

### 1. 快速开始（后端）

```bash
# 1. 创建虚拟环境（可选）
python -m venv .venv

# 2. 激活虚拟环境（Windows PowerShell）
.venv\Scripts\Activate.ps1

# 3. 安装依赖
pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 4. 运行后端服务
uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload
```

访问：`http://127.0.0.1:8000/docs` 查看自动生成的 Swagger 接口文档。

### 2. 目录规划（初版）

- `backend/`
  - `main.py`：FastAPI 入口，路由汇总、中间件配置。
  - `config.py`：基础配置（和风天气、通义千问、JWT 等参数）。
  - `database.py`：数据库引擎 / 会话。
  - `models.py`：SQLAlchemy ORM 模型（用户、角色、操作日志、环境数据缓存等）。
  - `schemas.py`：Pydantic 模型（入参 / 出参）。
  - `auth.py`：登录、注册、JWT、密码摘要封装、权限校验依赖。
  - `logging_middleware.py`：操作日志 / 数据审计中间件。
  - `routers/`：各业务子模块路由：
    - `auth.py`：登录 / 注册 / 刷新 Token。
    - `aqi.py`：实时空气质量 & 多源数据采集。
    - `analysis.py`：时空特征挖掘相关接口。
    - `forecast.py`：混合预测模型接口。
    - `source.py`：污染溯源与传输路径分析。
    - `scenario.py`：减排情景模拟。
    - `admin.py`：用户与权限管理、操作日志查询。
    - `health.py`：个性化健康建议。
  - `services/`：数据采集、异常检测、特征构建、预测、AI 调用等业务逻辑。

- `frontend/`（稍后补充）
  - 计划使用 Vite + React + TypeScript + ECharts + Three.js/DataV 搭建多页面驾驶舱和 3D 时空可视化。

### 3. 说明

当前为第一版脚手架，重点先保证：

- 后端服务可正常启动；
- 完成用户注册 / 登录 / 角色权限的基础流程；
- 完成和风天气 API 的基础封装与示例调用；
- 预留预测、溯源、情景模拟、AI 分析等接口骨架，便于后续按需细化。

你可以根据比赛具体要求继续扩展前端页面和算法细节，我也可以在你需要时继续帮你完善每个模块。

