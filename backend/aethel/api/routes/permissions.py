"""Settings → Permissions: which folders and commands Aethel may use without asking (~/.aethel/permissions.yaml).

What is always refused isn't editable here, only shown: loosening that is a decision to make in the file itself."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from ...runtime.store import TERMINAL_STATES
from ...safety.permissions import PermissionsInvalid
from ...services import Services
from ..deps import get_services, require_auth

router = APIRouter(prefix="/api/permissions", dependencies=[Depends(require_auth)])


class PermissionLists(BaseModel):
    model_config = ConfigDict(extra="forbid")  # forbidden paths and patterns can't be sent
    read_paths: list[str]
    write_paths: list[str]
    allowed_commands: list[str]


class Refused(BaseModel):
    what: str
    reason: str


class PermissionsOut(PermissionLists):
    always_refused: list[Refused]
    blocked_commands: list[str]
    file: str
    problem: str | None    # why the file couldn't be read (nothing is allowed without asking until it's fixed)
    task_running: bool


def _out(svc: Services) -> PermissionsOut:
    p = svc.permissions
    fs, sh = p.manifest.filesystem, p.manifest.shell
    return PermissionsOut(
        read_paths=fs.allowed_read_paths, write_paths=fs.allowed_write_paths, allowed_commands=sh.allowed_commands,
        always_refused=[Refused(what=w, reason=r) for w, r in p.always_refused()],
        blocked_commands=[s.strip() for s in sh.forbidden_patterns], file=str(p.path), problem=p.problem,
        task_running=any(t.state not in TERMINAL_STATES and t.state != "paused" for t in svc.tasks.recent(50)))


@router.get("")
def get_permissions(svc: Services = Depends(get_services)) -> PermissionsOut:
    return _out(svc)


@router.put("")
def put_permissions(body: PermissionLists, svc: Services = Depends(get_services)) -> PermissionsOut:
    """Saved and in force at once: the next thing a running task does is judged by it."""
    try:
        svc.permissions.save(read=body.read_paths, write=body.write_paths, commands=body.allowed_commands)
    except PermissionsInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _out(svc)


@router.post("/reset")
def reset_permissions(svc: Services = Depends(get_services)) -> PermissionsOut:
    """The folders and commands Aethel came with. What is always refused stays as it is in the file."""
    svc.permissions.reset()
    return _out(svc)
