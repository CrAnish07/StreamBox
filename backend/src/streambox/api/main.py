from fastapi import FastAPI

from streambox.api.videos import router as videos_router

app = FastAPI(title="StreamBox API", version="0.1.0")
app.include_router(videos_router)


@app.get("/health", tags=["operations"])
def health_check() -> dict[str, str]:
    return {"status": "ok"}
