import importlib.util
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from auth.dependencies import get_current_user
from database import Base, get_db
from models.account_entitlement import AccountEntitlement, AccountRoleAudit, ENTITLEMENT_ADMIN
from models.user import User
spec = importlib.util.spec_from_file_location("sr1_admin_test_router", Path(__file__).parents[1] / "routers" / "admin.py")
admin_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(admin_module)
router = admin_module.router


@pytest.fixture
def administration(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("AUTH0_DOMAIN", "tenant.example.auth0.com")
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as db:
        owner = User(id="owner-id", auth0_id="auth0|owner", email="john@fotonconsulting.com", plan="pro")
        member = User(id="member-id", auth0_id="auth0|member", email="member@example.com", plan="lite")
        db.add_all([owner, member])
        db.commit()
        owner.role = "admin"
        member.role = "user"
        current = {"user": owner}
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_current_user] = lambda: current["user"]
        app.dependency_overrides[get_db] = lambda: db
        with TestClient(app) as client:
            yield client, db, current, owner, member


def test_regular_user_cannot_list_or_manage_roles(administration):
    client, db, current, owner, member = administration
    member.email = "john@fotonconsulting.com"
    current["user"] = member
    assert client.get("/admin/users").status_code == 403
    assert client.put("/admin/users/member-id/roles", json=["admin"]).status_code == 403
    assert db.query(AccountEntitlement).count() == 0


def test_admin_lists_users_and_persists_audited_role_changes(administration):
    client, db, current, owner, member = administration
    listed = client.get("/admin/users")
    assert listed.status_code == 200
    assert {row["id"] for row in listed.json()} == {"owner-id", "member-id"}
    assert all(set(row) == {"id", "email", "name", "roles"} for row in listed.json())
    response = client.put("/admin/users/member-id/roles", json=["admin"])
    assert response.status_code == 200
    assert response.json()["roles"] == ["admin"]
    grant = db.query(AccountEntitlement).filter_by(kind=ENTITLEMENT_ADMIN).one()
    assert grant.issuer == "https://tenant.example.auth0.com/"
    assert grant.subject == "auth0|member"
    assert member.plan == "lite"
    assert client.put("/admin/users/member-id/roles", json=["user"]).status_code == 200
    assert db.query(AccountEntitlement).count() == 0
    audit = db.query(AccountRoleAudit).order_by(AccountRoleAudit.created_at, AccountRoleAudit.id).all()
    assert len(audit) == 2
    assert {(row.before_role, row.after_role) for row in audit} == {("user", "admin"), ("admin", "user")}
    assert all(row.actor_id == owner.id and row.target_id == member.id for row in audit)


def test_admin_cannot_demote_self_or_assign_unknown_roles(administration):
    client, db, current, owner, member = administration
    assert client.put("/admin/users/owner-id/roles", json=["user"]).status_code == 409
    assert client.put("/admin/users/member-id/roles", json=["superuser"]).status_code == 422
    assert client.put("/admin/users/missing/roles", json=["admin"]).status_code == 404
    assert db.query(AccountRoleAudit).count() == 0


def test_admin_api_requires_authentication():
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        assert client.get("/admin/users").status_code in (401, 403)
