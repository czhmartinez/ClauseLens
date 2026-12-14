"""便捷启动：在 backend/ 目录下 `python run.py`。

避免 `uvicorn app.main:app` 控制台脚本不把当前目录加入 sys.path 导致的
ModuleNotFoundError: No module named 'app'。这里以脚本方式运行，sys.path[0] 即 backend/。
"""
import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
