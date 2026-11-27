import asyncio
import logging
import sys
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from sqlalchemy.orm import Session

from .database import SessionLocal, engine
from .models import Base
from .observability import REQUEST_DURATION, REQUESTS
from .schemas import TodoCreate, TodoOut, TodoUpdate

# 所有日志输出到 stdout/stderr，由 docker json-file 驱动收集，禁止写文件
logging.basicConfig(
    stream=sys.stdout,
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("todo-api")


def db_alive() -> bool:
    """真实探测 PostgreSQL，禁止空检查。"""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:
        logger.error("database probe failed: %s", exc)
        return False


@asynccontextmanager
async def lifespan(_: FastAPI):
    # 启动时真实探测 PostgreSQL，最多等待 30 秒
    ready = False
    for attempt in range(1, 31):
        if db_alive():
            ready = True
            break
        logger.warning("waiting for postgresql, attempt %d/30", attempt)
        await asyncio.sleep(1)

    if ready:
        Base.metadata.create_all(bind=engine)
        logger.info("database ready, schema initialized")
    else:
        # 不阻止进程启动，由 /healthz 反映 503，避免容器反复重启掩盖故障
        logger.error("postgresql unreachable at startup, /healthz will report 503")

    yield

    # 优雅关闭：停止接收新请求后释放连接池
    logger.info("shutting down, disposing db connections")
    engine.dispose()


app = FastAPI(title="todo-api", lifespan=lifespan)


@app.middleware("http")
async def prometheus_middleware(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    # 用路由模板而非原始路径打标签，避免 /todos/123 造成指标基数爆炸
    route = request.scope.get("route")
    path = getattr(route, "path", request.url.path)
    REQUESTS.labels(request.method, path, str(response.status_code)).inc()
    REQUEST_DURATION.labels(request.method, path).observe(time.perf_counter() - start)
    return response


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------- 运维端点 ----------


@app.get("/healthz")
def healthz():
    if not db_alive():
        raise HTTPException(status_code=503, detail="database unreachable")
    return {"status": "ok"}


@app.get("/metrics")
def metrics():
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/version")
def version():
    from .config import settings

    return {"version": settings.app_version}


# ---------- 业务端点 ----------


@app.get("/todos", response_model=list[TodoOut])
def list_todos(db: Session = Depends(get_db)):
    from .models import Todo

    return db.query(Todo).order_by(Todo.id).all()


@app.post("/todos", response_model=TodoOut, status_code=201)
def create_todo(payload: TodoCreate, db: Session = Depends(get_db)):
    from .models import Todo

    todo = Todo(title=payload.title)
    db.add(todo)
    db.commit()
    db.refresh(todo)
    return todo


@app.get("/todos/{todo_id}", response_model=TodoOut)
def get_todo(todo_id: int, db: Session = Depends(get_db)):
    from .models import Todo

    todo = db.get(Todo, todo_id)
    if todo is None:
        raise HTTPException(status_code=404, detail="todo not found")
    return todo


@app.patch("/todos/{todo_id}", response_model=TodoOut)
def update_todo(todo_id: int, payload: TodoUpdate, db: Session = Depends(get_db)):
    from .models import Todo

    todo = db.get(Todo, todo_id)
    if todo is None:
        raise HTTPException(status_code=404, detail="todo not found")
    todo.done = payload.done
    db.commit()
    db.refresh(todo)
    return todo


@app.delete("/todos/{todo_id}", status_code=204)
def delete_todo(todo_id: int, db: Session = Depends(get_db)):
    from .models import Todo

    todo = db.get(Todo, todo_id)
    if todo is None:
        raise HTTPException(status_code=404, detail="todo not found")
    db.delete(todo)
    db.commit()
    return Response(status_code=204)
