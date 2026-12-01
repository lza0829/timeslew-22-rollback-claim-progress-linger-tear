from __future__ import annotations
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from app.config import PROJECT_NAME
from app.routers import align, devices, drifts, rules, sources, stamps, steps, slews, syncs
from app.seed import seed_if_empty
from app.services.rollback import RollbackAborted

seed_if_empty()

app = FastAPI(title=PROJECT_NAME)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
for mod in (devices, sources, syncs, steps, slews, stamps, drifts, align, rules):
    app.include_router(mod.router, prefix="/api")


@app.exception_handler(RollbackAborted)
def rollback_guard(request: Request, exc: RollbackAborted):
    # 回滚内部后置条件不成立时，事务已整笔 ROLLBACK；这里明确告诉调用方
    # 「本次回滚作废、数据回到回滚前」，而不是让一半改动落地后再 500。
    return JSONResponse(
        status_code=409,
        content={"detail": f"回滚作废，数据已回到回滚前：{exc}", "回滚结果": "作废"},
    )


@app.get("/api/健康")
def health_check():
    return {"产品": PROJECT_NAME, "状态": "正常"}
