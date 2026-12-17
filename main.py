from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from opinions_app.router import router

from opinions_app.users_router import users_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(title="Что посмотреть?", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(users_router)
app.include_router(router)