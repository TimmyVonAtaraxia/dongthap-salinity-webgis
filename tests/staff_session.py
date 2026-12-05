"""Test helper: act as a staff reader of values withheld from visitors (dependency mock, not a login)."""
from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.main import app


def act_as_staff(case):
    app.dependency_overrides[read_optional_user] = lambda: AuthenticatedUser(
        '0', 'synthetic', 'Synthetic', Role.FIELD_STAFF)
    case.addCleanup(app.dependency_overrides.pop, read_optional_user, None)
