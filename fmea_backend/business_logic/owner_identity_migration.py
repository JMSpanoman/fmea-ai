"""One-time rebinding of the known dev owner subject to a verified Auth0 subject.

The source row is selected by auth0_id == dev:john@fotonconsulting.com.
A matching email on a different account is not a source and is not merged.
The internal user id, and therefore project ownership, stays the same. If the
verified owner's Auth0 account already exists, a narrow audited link preserves
both records and makes the legacy workspace available to that owner only.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging

from sqlalchemy import update
from sqlalchemy.orm import Session

from auth.entitlements import DEV_OWNER_AUTH0_ID, OWNER_VERIFIED_EMAIL, VerifiedIdentity, is_verified_owner_identity
from crud import user as user_crud
from models.account_entitlement import AccountEntitlement, ENTITLEMENT_UNLIMITED, IdentityMigration
from models.user import User

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MigrationResult:
    status: str
    user_id: str | None = None


def _applied(db: Session, user_id: str) -> IdentityMigration | None:
    return (
        db.query(IdentityMigration)
        .filter(IdentityMigration.user_id == user_id, IdentityMigration.status == "applied")
        .order_by(IdentityMigration.created_at.desc())
        .first()
    )


def _existing_link(db: Session, user_id: str) -> IdentityMigration | None:
    return db.query(IdentityMigration).filter(
        IdentityMigration.user_id == user_id,
        IdentityMigration.source_auth0_id == DEV_OWNER_AUTH0_ID,
        IdentityMigration.status.in_(("linked_existing", "rolled_back")),
    ).order_by(IdentityMigration.created_at.desc(), IdentityMigration.id.desc()).first()


def apply_owner_identity_migration(db: Session, identity: VerifiedIdentity) -> MigrationResult:
    if not is_verified_owner_identity(identity):
        return MigrationResult("rejected")

    source = user_crud.get_user_by_auth0_id(db, DEV_OWNER_AUTH0_ID)
    target = user_crud.get_user_by_auth0_id(db, identity.subject)

    if source is None:
        if target is not None and _applied(db, target.id) and _applied(db, target.id).target_subject == identity.subject:
            return MigrationResult("already_applied", target.id)
        return MigrationResult("not_applicable")

    if target is not None and target.id != source.id:
        link = _existing_link(db, source.id)
        if (link is not None and link.status == "linked_existing"
                and link.target_issuer == identity.issuer and link.target_subject == identity.subject):
            return MigrationResult("already_linked", target.id)
        db.add(
            IdentityMigration(
                user_id=source.id,
                source_auth0_id=DEV_OWNER_AUTH0_ID,
                target_issuer=identity.issuer or "",
                target_subject=identity.subject,
                status="conflict",
            )
        )
        db.commit()
        return MigrationResult("conflict", source.id)

    source.auth0_id = identity.subject
    db.add(
        IdentityMigration(
            user_id=source.id,
            source_auth0_id=DEV_OWNER_AUTH0_ID,
            target_issuer=identity.issuer or "",
            target_subject=identity.subject,
            status="applied",
        )
    )
    db.commit()
    db.refresh(source)
    return MigrationResult("applied", source.id)


def link_existing_owner_accounts(db: Session, identity: VerifiedIdentity) -> MigrationResult:
    """Resolve the known owner's duplicate login without merging users or moving data."""
    if not is_verified_owner_identity(identity):
        return MigrationResult("rejected")
    source = user_crud.get_user_by_auth0_id(db, DEV_OWNER_AUTH0_ID)
    target = user_crud.get_user_by_auth0_id(db, identity.subject)
    if source is None or target is None or source.id == target.id:
        logger.warning("Owner link recovery could not find both expected account records")
        return MigrationResult("conflict")
    # Serialize recovery attempts on both SQLite and PostgreSQL.
    db.execute(update(User).where(User.id == source.id).values(id=source.id))
    db.refresh(source)
    db.refresh(target)
    link = _existing_link(db, source.id)
    if link is not None:
        if (link.status == "linked_existing" and link.target_issuer == identity.issuer
                and link.target_subject == identity.subject):
            db.commit()
            return MigrationResult("already_linked", target.id)
        db.rollback()
        logger.warning("Owner link recovery refused a different or revoked identity binding")
        return MigrationResult("conflict")
    if (source.auth0_id != DEV_OWNER_AUTH0_ID or target.auth0_id != identity.subject
            or source.email.strip().lower() != OWNER_VERIFIED_EMAIL
            or target.email.strip().lower() != OWNER_VERIFIED_EMAIL
            or source.team_owner_id or target.team_owner_id):
        db.rollback()
        logger.warning("Owner link recovery requires matching owner metadata and standalone workspaces")
        return MigrationResult("conflict")
    pinned = db.query(AccountEntitlement).filter_by(
        kind=ENTITLEMENT_UNLIMITED, provisioned_email=OWNER_VERIFIED_EMAIL, permanent=True,
    ).first()
    if pinned is not None and (pinned.issuer != identity.issuer or pinned.subject != identity.subject):
        db.rollback()
        logger.warning("Owner link recovery refused an identity different from the established owner grant")
        return MigrationResult("conflict")
    db.add(IdentityMigration(
        user_id=source.id, source_auth0_id=DEV_OWNER_AUTH0_ID,
        target_issuer=identity.issuer, target_subject=identity.subject, status="linked_existing",
    ))
    db.commit()
    logger.info("Legacy owner workspace linked to the verified Auth0 owner account")
    return MigrationResult("linked_existing", target.id)


def rollback_owner_identity_migration(db: Session, user_id: str) -> MigrationResult:
    row = _applied(db, user_id)
    if row is None:
        link = _existing_link(db, user_id)
        if link is not None and link.status == "linked_existing":
            link.status = "rolled_back"
            link.rolled_back_at = datetime.now(timezone.utc)
            db.commit()
            return MigrationResult("rolled_back", user_id)
        return MigrationResult("nothing_to_roll_back", user_id)
    user = user_crud.get_user_by_id(db, user_id)
    if user is None or user.auth0_id != row.target_subject:
        return MigrationResult("conflict", user_id)
    holder = user_crud.get_user_by_auth0_id(db, DEV_OWNER_AUTH0_ID)
    if holder is not None and holder.id != user.id:
        return MigrationResult("conflict", user_id)
    user.auth0_id = DEV_OWNER_AUTH0_ID
    row.status = "rolled_back"
    row.rolled_back_at = datetime.now(timezone.utc)
    db.commit()
    return MigrationResult("rolled_back", user.id)
