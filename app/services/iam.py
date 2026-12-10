"""S2-IAM stub.

The production platform resolves the caller through S2-IAM (identity, role and
data scope). This ticket only needs three facts, so the stub below returns them
from an in-process directory:

* who the caller is (user id, org),
* which role the caller holds,
* who the supervisor of a given site (club) is.

Integration point: replace IamStub.authenticate with the S2-IAM token check and
manager_of with the S2-IAM org/site directory lookup. The rest of the service
only depends on the Principal and SiteManagerDirectory shapes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Protocol

ROLE_ORG_ADMIN = "org_admin"
ROLE_SOP_ADMIN = "sop_admin"
ROLE_SITE_MANAGER = "site_manager"
ROLE_OPERATOR = "operator"

HEADER_USER = "X-Stub-User"


class IamAuthError(Exception):
    """Raised when the caller cannot be identified."""


@dataclass(frozen=True)
class Principal:
    user_id: str
    org_id: str
    role: str
    display_name: str
    site_ids: tuple[str, ...] = ()

    @property
    def can_run_scan(self) -> bool:
        return self.role in (ROLE_ORG_ADMIN, ROLE_SOP_ADMIN)

    @property
    def is_manager(self) -> bool:
        return self.role == ROLE_SITE_MANAGER


@dataclass(frozen=True)
class DemoUser:
    user_id: str
    org_id: str
    display_name: str
    role: str
    site_ids: tuple[str, ...] = ()


class SiteManagerDirectory(Protocol):
    def manager_of(self, site_id: str) -> str | None:
        ...


class IamStub:
    """In-memory directory used by tests, the demo and local runs."""

    def __init__(
        self,
        users: list[DemoUser] | tuple[DemoUser, ...] = (),
        site_managers: Mapping[str, str] | None = None,
        site_names: Mapping[str, str] | None = None,
    ) -> None:
        self._users = {user.user_id: user for user in users}
        self._site_managers = dict(site_managers or {})
        self._site_names = dict(site_names or {})

    def authenticate(self, raw_header: str | None) -> Principal:
        if raw_header is None or not raw_header.strip():
            raise IamAuthError("missing " + HEADER_USER)
        user = self._users.get(raw_header.strip())
        if user is None:
            raise IamAuthError("unknown user")
        return Principal(
            user_id=user.user_id,
            org_id=user.org_id,
            role=user.role,
            display_name=user.display_name,
            site_ids=tuple(user.site_ids),
        )

    def manager_of(self, site_id: str) -> str | None:
        return self._site_managers.get(site_id)

    def site_name(self, site_id: str) -> str:
        return self._site_names.get(site_id, site_id)

    @classmethod
    def demo(cls) -> "IamStub":
        users = [
            DemoUser("u-alice", "org-demo", "执行人甲（虚构）", ROLE_OPERATOR, ("site-river",)),
            DemoUser("u-bob", "org-demo", "主管乙（虚构）", ROLE_SITE_MANAGER, ("site-river",)),
            DemoUser("u-carol", "org-demo", "主管丙（虚构）", ROLE_SITE_MANAGER, ("site-hill",)),
            DemoUser("u-dave", "org-demo", "SOP 管理员（虚构）", ROLE_SOP_ADMIN, ("site-river", "site-hill")),
        ]
        return cls(
            users=users,
            site_managers={"site-river": "u-bob", "site-hill": "u-carol"},
            site_names={"site-river": "江畔会所（虚构）", "site-hill": "山麓会所（虚构）"},
        )
