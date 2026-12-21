from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from app.config import settings


@lru_cache
def engine() -> Engine:
    return create_engine(
        settings().database_url.get_secret_value(),
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 3},
    )


def session() -> Iterator[Session]:
    with Session(engine(), expire_on_commit=False) as db:
        yield db


DB = Annotated[Session, Depends(session)]
