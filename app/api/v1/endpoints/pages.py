from fastapi import APIRouter, HTTPException, Query

from app.core.config import settings
from app.core.services import page_service

router = APIRouter(prefix="/pages", tags=["Pages"])


@router.get("/")
async def get_pages(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
):
    pages, has_next = page_service.get_pages(
        page=page,
        page_size=settings.PAGINATIONSIZE,
    )
    return {
        "pages": pages,
        "page": page,
        "page_size": settings.PAGINATIONSIZE,
        "has_next": has_next,
    }


@router.get("/{page_name}")
def get_page_info(page_name: str):
    """Return every page whose name is ``page_name``, each with its content.

    Page names are not unique in the graph, so this returns a list.
    """
    pages = page_service.get_pages_by_name(page_name)

    if not pages:
        raise HTTPException(status_code=404, detail="Page not found")

    return pages
