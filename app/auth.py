"""Login, sessions, role switching, tenant scoping (R-AUTH-*, R-TEN-*, R-ROLE-*)."""
from __future__ import annotations

from dataclasses import dataclass

import bcrypt
from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Role, User, Visit
from app.workflow import Actor


class LoginRequired(Exception):
    pass


@dataclass
class Ctx:
    user: User
    role: str

    @property
    def actor(self) -> Actor:
        return Actor(self.user.name, self.role)

    @property
    def agency_id(self) -> int:
        return self.user.agency_id

    @property
    def is_manager(self) -> bool:
        return self.role == Role.MANAGER


def authenticate(s: Session, email: str, password: str) -> User | None:
    user = s.scalar(select(User).where(User.email == (email or "").strip().lower()))
    if not user or not password:
        return None
    try:
        ok = bcrypt.checkpw(password.encode(), user.password_hash.encode())
    except ValueError:
        ok = False
    return user if ok else None


def current(request: Request, s: Session) -> Ctx:
    uid = request.session.get("user_id")
    if not uid:
        raise LoginRequired()
    user = s.get(User, uid)
    if not user:
        request.session.clear()
        raise LoginRequired()
    role = request.session.get("role", Role.AGENCY)
    if role not in Role.SWITCHABLE:
        role = Role.AGENCY
    return Ctx(user=user, role=role)


def require_role(ctx: Ctx, *roles: str) -> None:
    if ctx.role not in roles:
        names = " or ".join(Role.LABEL[r] for r in roles)
        raise HTTPException(403, f"Switch to {names} to do this.")


def load_visit(s: Session, ctx: Ctx, visit_id: int, write: bool = False) -> Visit:
    """Tenant-scoped visit fetch. Manager may read any agency's visit, never write (R-DASH-04)."""
    visit = s.get(Visit, visit_id)
    if not visit:
        raise HTTPException(404, "Chart not found.")
    if visit.agency_id != ctx.agency_id:
        if ctx.is_manager and not write:
            return visit
        raise HTTPException(404, "Chart not found.")  # don't reveal other sandboxes
    if write and ctx.is_manager:
        raise HTTPException(403, "The Manager view is read-only.")
    return visit
