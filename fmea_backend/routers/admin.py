from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from auth.dependencies import require_admin
from business_logic import account_administration
from database import get_db
from models.user import User

router = APIRouter(prefix="/admin", tags=["Administration"])


@router.get("/users")
def list_users(
    skip: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500),
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    return account_administration.list_users(db, user, skip, limit)


@router.put("/users/{user_id}/roles")
def update_roles(
    user_id: str, roles: list[str],
    user: User = Depends(require_admin), db: Session = Depends(get_db),
):
    return account_administration.update_roles(db, user, user_id, roles)
