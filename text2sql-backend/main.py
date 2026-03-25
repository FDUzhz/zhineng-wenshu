from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# 引入所有组装好的核心路由
from routers import auth, chat, database, knowledge
# 引入 state 用于触发系统启动时的初始化加载
import core.state 

app = FastAPI(title="小蜂助手 API")

# Allowed origins (adjust to your frontend URL)
origins = [
    "http://1.117.204.112:8000",  # your frontend origin
    "http://localhost:8000",  # your frontend origin
    "http://localhost:5173/",  # your frontend origin
    # add other origins if needed
]

# 配置中间件
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)

# 挂载路由 (按照业务模块解耦)
app.include_router(auth.router)
app.include_router(chat.router)
app.include_router(database.router)
app.include_router(knowledge.router)

if __name__ == "__main__":
    import uvicorn
    # 在生产环境中，通过 `uvicorn main:app --host 0.0.0.0 --port 8080` 启动
    uvicorn.run(app, host="0.0.0.0", port=8080)