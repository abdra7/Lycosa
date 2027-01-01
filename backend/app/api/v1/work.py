from fastapi import APIRouter

from app.api.deps import DbDep, PrincipalDep
from app.services import work

router = APIRouter(tags=["system"])


@router.get("/work", response_model=work.Work)
async def what_works(principal: PrincipalDep, db: DbDep) -> work.Work:
    """How much works on this controller now. An update of the app stops it (ADR-094)."""
    return await work.now(db)
