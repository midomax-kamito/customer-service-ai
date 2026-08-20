"""Server-side pagination helpers.

Project rule: lists, search and sorting are computed in SQL and the API returns
one page. No endpoint may ship the whole table for the client to filter.
"""

from dataclasses import dataclass
from typing import Any

from fastapi import Query
from pydantic import BaseModel
from sqlalchemy import Select, func, select

MAX_PAGE_SIZE = 100


@dataclass(slots=True)
class PageParams:
    page: int = 1
    size: int = 20
    sort: str | None = None
    q: str | None = None

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.size


def page_params(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=MAX_PAGE_SIZE),
    sort: str | None = Query(None, description="field or -field for descending"),
    q: str | None = Query(None, max_length=200),
) -> PageParams:
    return PageParams(page=page, size=size, sort=sort, q=q)


class Page[T](BaseModel):
    items: list[T]
    total: int
    page: int
    size: int

    @property
    def pages(self) -> int:
        return (self.total + self.size - 1) // self.size if self.size else 0


def apply_sort(
    stmt: Select, model: Any, sort: str | None, allowed: set[str], default: str
) -> Select:
    """Whitelist-based ORDER BY — the client never names a column directly."""
    raw = sort or default
    descending = raw.startswith("-")
    field = raw.lstrip("-")
    if field not in allowed:
        field = default.lstrip("-")
        descending = default.startswith("-")
    column = getattr(model, field)
    return stmt.order_by(column.desc() if descending else column.asc())


async def paginate(session, stmt: Select, params: PageParams) -> tuple[list[Any], int]:
    """Run a COUNT and one page of rows for the given statement."""
    count_stmt = select(func.count()).select_from(stmt.order_by(None).subquery())
    total = (await session.execute(count_stmt)).scalar_one()
    rows = (await session.execute(stmt.limit(params.size).offset(params.offset))).scalars().all()
    return list(rows), int(total)
