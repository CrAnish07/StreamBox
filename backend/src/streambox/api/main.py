from fastapi import FastAPI

from streambox.api.auth import router as auth_router
from streambox.api.playback import router as playback_router
from streambox.api.rooms import router as rooms_router
from streambox.api.uploads import router as uploads_router
from streambox.api.videos import router as videos_router

app = FastAPI(title="StreamBox API", version="0.1.0")
app.include_router(videos_router)
app.include_router(uploads_router)
app.include_router(playback_router)
app.include_router(auth_router)
app.include_router(rooms_router)


@app.get("/health", tags=["operations"])
def health_check() -> dict[str, str]:
    return {"status": "ok"}
