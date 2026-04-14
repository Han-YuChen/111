# 城市空气质量平台打包脚本（文件夹模式，稳定不丢依赖）
import PyInstaller.__main__
import os
import sys

# 定义打包核心参数
PACK_ARGS = [
    # 1. 指定FastAPI入口文件（必须和你的项目目录对齐）
    "backend/main.py",
    # 2. 可执行文件名称（自定义，方便识别）
    "--name", "AQI_Platform",
    # 3. 打包成文件夹模式（重点：替代单文件，解决依赖缺失）
    "--onedir",
    # 4. 包含backend目录（Windows用;分隔，Mac/Linux自动适配为:）
    "--add-data", "backend;backend" if sys.platform == "win32" else "backend:backend",
    # 5. 补全所有必要依赖（解决ModuleNotFoundError）
    "--hidden-import", "uvicorn",
    "--hidden-import", "uvicorn.logging",
    "--hidden-import", "uvicorn.protocols.http",
    "--hidden-import", "uvicorn.protocols.websockets",
    "--hidden-import", "sqlalchemy",
    "--hidden-import", "sqlalchemy.ext.declarative",
    "--hidden-import", "sqlalchemy.orm",
    "--hidden-import", "pydantic",
    "--hidden-import", "pydantic_core",
    "--hidden-import", "fastapi",
    "--hidden-import", "fastapi.staticfiles",
    "--hidden-import", "starlette",
    "--hidden-import", "typing_extensions",
    "--hidden-import", "python_dotenv",
    # 6. 清理打包缓存，避免旧文件干扰
    "--clean",
    # 7. 打包输出目录（和之前的01文件夹对齐）
    "--distpath", "作品编号-01作品与答辩材料/平台轻量化演示包",
    # 8. 移除不必要的控制台日志（可选，不影响功能）
    "--log-level", "WARN",
]

# 执行打包逻辑
if __name__ == "__main__":
    # 先创建输出目录（避免打包时目录不存在报错）
    output_dir = "作品编号-01作品与答辩材料/平台轻量化演示包"
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)
        print(f"✅ 已创建输出目录：{output_dir}")
    
    # 执行PyInstaller打包
    try:
        PyInstaller.__main__.run(PACK_ARGS)
        print("\n🎉 打包成功！")
        print(f"👉 可执行文件位置：{output_dir}/AQI_Platform/AQI_Platform.exe")
        print("📌 运行方式：双击上述exe文件即可")
    except Exception as e:
        print(f"\n❌ 打包失败：{str(e)}")