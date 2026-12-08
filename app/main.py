from fastapi import FastAPI
from app.routes import router as api_router
# from app.database import engine, Base
# import app.models # Uncomment to ensure models are registered

app = FastAPI(
    title="Erus AI",
    description="API for Erus AI",
    version="1.0.0"
)

# Include your routes
app.include_router(api_router)

@app.get("/")
def read_root():
    return {"status": "healthy", "message": "Erus AI is running on Vercel"}

# Optional: Create database tables on startup (if using SQLAlchemy)
# @app.on_event("startup")
# async def startup():
#     async with engine.begin() as conn:
#         await conn.run_sync(Base.metadata.create_all)
