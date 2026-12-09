"""Account administration backed by identity-bound server grants."""
from fastapi import HTTPException
from sqlalchemy.orm import Session

from auth.entitlements import OWNER_VERIFIED_EMAIL, trusted_issuer
from models.account_entitlement import (
    AccountEntitlement, AccountRoleAudit, ENTITLEMENT_ADMIN, ENTITLEMENT_UNLIMITED,
)
from models.user import User


def admin_grant(db: Session, user: User):
    issuer = trusted_issuer()
    if not issuer or not user.auth0_id or user.auth0_id.startswith("dev:"):
        return None
    return db.query(AccountEntitlement).filter_by(
        issuer=issuer, subject=user.auth0_id, kind=ENTITLEMENT_ADMIN, permanent=True,
    ).first()


def user_summary(db: Session, user: User, caller: User) -> dict:
    role = "admin" if admin_grant(db, user) is not None else "user"
    if user.id == caller.id and getattr(caller, "role", None) == "admin":
        role = "admin"
    return {"id": user.id, "email": user.email, "name": user.email.split("@")[0], "roles": [role]}


def list_users(db: Session, caller: User, skip: int, limit: int) -> list[dict]:
    users = db.query(User).order_by(User.created_at, User.id).offset(skip).limit(limit).all()
    return [user_summary(db, user, caller) for user in users]


def update_roles(db: Session, caller: User, user_id: str, roles: list[str]) -> dict:
    requested = set(roles)
    if not requested.issubset({"admin", "user"}):
        raise HTTPException(422, "Supported roles are admin and user")
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(404, "User not found")
    issuer = trusted_issuer()
    if not issuer or not target.auth0_id or target.auth0_id.startswith("dev:"):
        raise HTTPException(409, "Role management requires an authenticated Auth0 account")
    grant = admin_grant(db, target)
    before_role = "admin" if grant is not None else "user"
    after_role = "admin" if "admin" in requested else "user"
    owner = db.query(AccountEntitlement).filter_by(
        issuer=issuer, subject=target.auth0_id, kind=ENTITLEMENT_UNLIMITED,
        provisioned_email=OWNER_VERIFIED_EMAIL, permanent=True,
    ).first()
    if after_role != "admin" and (owner is not None or target.id == caller.id):
        raise HTTPException(409, "The owner or current administrator cannot be demoted here")
    if after_role != before_role:
        if after_role == "admin":
            db.add(AccountEntitlement(
                issuer=issuer, subject=target.auth0_id, provisioned_email=target.email,
                kind=ENTITLEMENT_ADMIN, permanent=True,
            ))
        elif grant is not None:
            db.delete(grant)
        db.add(AccountRoleAudit(
            actor_id=caller.id, target_id=target.id,
            before_role=before_role, after_role=after_role,
        ))
        db.commit()
    return user_summary(db, target, caller)
