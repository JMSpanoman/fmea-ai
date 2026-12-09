from sqlalchemy.orm import Session
from models.project import Project
from schemas.project import ProjectCreate, ProjectUpdate
from typing import List, Optional
from fastapi import HTTPException
from business_logic.team_access import workspace_owner_id, workspace_project_owner_ids, lock_owner
import uuid


def _next_sequential_project_name(db: Session, *, user_id: str, prefix: str = "FMEA") -> str:
    """
    Returns the next sequential project name for a user in the format: PREFIX-<n>
    Example: FMEA-1, FMEA-2, ...
    """
    # Note: keep this deterministic and lightweight (SQLite friendly).
    like_prefix = f"{prefix}-%"
    rows = (
        db.query(Project.name)
        .filter(Project.user_id.in_(workspace_project_owner_ids(db, user_id)), Project.name.like(like_prefix))
        .all()
    )

    max_n = 0
    for (name,) in rows:
        if not name:
            continue
        if not name.startswith(f"{prefix}-"):
            continue
        suffix = name[len(prefix) + 1 :].strip()
        try:
            n = int(suffix)
            if n > max_n:
                max_n = n
        except Exception:
            continue
    return f"{prefix}-{max_n + 1}"

def create_project(db: Session, project: ProjectCreate, user_id: str, *, commit: bool = True) -> Project:
    """Create a new project"""
    try:
        user_id = workspace_owner_id(db, user_id)
        owner = lock_owner(db, user_id)
        from auth.entitlements import user_has_permanent_unlimited
        if not user_has_permanent_unlimited(db, owner) and (owner.trial_ends_at or owner.subscription_status):
            from auth.plan import get_user_plan, enforce_trial_project_limit
            if get_user_plan(owner) != "pro":
                raise HTTPException(403, "Upgrade to create a project")
            enforce_trial_project_limit(owner, db.query(Project).filter(Project.user_id == user_id).count())
        name = (project.name or "").strip()
        if not name:
            name = _next_sequential_project_name(db, user_id=user_id, prefix="FMEA")

        db_project = Project(
            id=str(uuid.uuid4()),
            name=name,
            description=project.description,
            user_id=user_id
        )
        db.add(db_project)
        if commit:
            db.commit()
        else:
            db.flush()
        db.refresh(db_project)
        return db_project
    except Exception as e:
        db.rollback()
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"Database error creating project: {str(e)}", exc_info=True)
        raise

def get_projects_by_user(db: Session, user_id: str) -> List[Project]:
    """Get all projects for a user"""
    return db.query(Project).filter(Project.user_id.in_(workspace_project_owner_ids(db, user_id))).all()

def get_project(db: Session, project_id: str, user_id: str) -> Optional[Project]:
    """Get a specific project by ID for a user"""
    return db.query(Project).filter(
        Project.id == project_id,
        Project.user_id.in_(workspace_project_owner_ids(db, user_id))
    ).first()


def get_project_by_id(db: Session, project_id: str) -> Optional[Project]:
    """Resolve a project by primary key only (internal jobs, document generation)."""
    return db.query(Project).filter(Project.id == project_id).first()

def update_project(db: Session, project_id: str, project: ProjectUpdate, user_id: str) -> Optional[Project]:
    """Update a project"""
    db_project = get_project(db, project_id, user_id)
    if not db_project:
        return None
    
    # Pydantic v2 compatibility
    if hasattr(project, 'model_dump'):
        update_data = project.model_dump(exclude_unset=True)
    else:
        update_data = project.dict(exclude_unset=True)
    for field, value in update_data.items():
        setattr(db_project, field, value)
    
    db.commit()
    db.refresh(db_project)
    return db_project

def delete_project(db: Session, project_id: str, user_id: str) -> bool:
    """Delete a project"""
    db_project = get_project(db, project_id, user_id)
    if not db_project:
        return False
    
    db.delete(db_project)
    db.commit()
    return True
