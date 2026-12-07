"""An in-process stand-in for Flock's provisioning API, behind the client factory. It keeps the rules
Suite Cloud relies on: one project for each site UUID and environment, a secret only in the answer
that creates it, compare-and-rotate, and archiving for good."""

import hashlib
import secrets
from contextlib import contextmanager
from unittest.mock import patch

from suite_cloud.flock import FlockRejectedError, FlockUnavailableError


class FakeFlock:
    def __init__(self) -> None:
        self.projects: dict[tuple, dict] = {}
        self.receipts: dict[tuple, str] = {}
        self.calls: list[tuple] = []
        self.down = False
        self.lose_next_answer = False

    @contextmanager
    def install(self):
        with patch("suite_cloud.flock.get_flock_client", return_value=self):
            yield self

    # --- helpers for tests --------------------------------------------------------

    def names(self) -> list[str]:
        return [call[0] for call in self.calls]

    def called(self, name: str, **arguments) -> None:
        if self.down:
            raise FlockUnavailableError("down")
        self.calls.append((name, arguments))

    def find(self, site_uuid: str, environment: str) -> dict:
        if (site_uuid, environment) not in self.projects:
            raise FlockRejectedError("mapping_not_found", "mapping_not_found", 403)
        return self.projects[(site_uuid, environment)]

    def only(self) -> dict:
        (project,) = self.projects.values()
        return project

    def issue(self, project: dict) -> dict:
        secret = secrets.token_hex(32)
        project["secret"], project["hash"], project["revoked"] = (
            secret,
            hashlib.sha256(secret.encode()).hexdigest(),
            False,
        )
        answer = {
            "project": project["project"],
            "credential_hash": project["hash"],
            "output_state": "created",
            "credential": {"id": project["project"], "secret": secret},
        }
        if self.lose_next_answer:
            self.lose_next_answer = False
            raise FlockUnavailableError("answer lost")
        return answer

    # --- the client's methods -------------------------------------------------------

    def ping(self) -> dict:
        self.called("ping")
        return {"provisioner": "suite-cloud"}

    def bootstrap(self, site_uuid: str, environment: str, operation_id: str, label: str = "") -> dict:
        self.called("bootstrap", site_uuid=site_uuid, operation_id=operation_id, label=label)
        key = (site_uuid, environment)
        project = self.projects.get(key)
        if project and project["status"] == "archived":
            raise FlockRejectedError("project_inactive", "project_inactive", 403)
        if project:
            if project["revoked"]:
                raise FlockRejectedError("credential_inactive", "credential_inactive", 403)
            self.receipts.setdefault((key, operation_id), project["hash"])
            return {
                "project": project["project"],
                "credential_hash": project["hash"],
                "output_state": "not_replayed",
            }
        project = self.projects[key] = {
            "project": f"p-{len(self.projects) + 1}",
            "status": "active",
            "label": label,
        }
        self.receipts[(key, operation_id)] = "created"
        return self.issue(project)

    def rotate(self, site_uuid: str, environment: str, operation_id: str, expected_credential: str) -> dict:
        self.called("rotate", site_uuid=site_uuid, operation_id=operation_id)
        project = self.find(site_uuid, environment)
        if project["status"] == "archived":
            raise FlockRejectedError("project_inactive", "project_inactive", 403)
        if project["hash"] != expected_credential:
            raise FlockRejectedError("credential_conflict", "credential_conflict", 403)
        return self.issue(project)

    def describe(self, site_uuid: str, environment: str) -> dict:
        self.called("describe", site_uuid=site_uuid)
        project = self.find(site_uuid, environment)
        return {
            "project": project["project"],
            "status": project["status"],
            "credential_hash": project["hash"],
        }

    def set_status(self, action: str, site_uuid: str, environment: str) -> dict:
        self.called(action, site_uuid=site_uuid)
        project = self.find(site_uuid, environment)
        target = {"suspend": "suspended", "resume": "active", "archive": "archived"}[action]
        if project["status"] == "archived" and target != "archived":
            raise FlockRejectedError("project_archived", "project_archived", 403)
        project["status"] = target
        if target == "archived":
            project["revoked"] = True
        return {"project": project["project"], "status": target}
