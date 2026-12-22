"""The user's permission manifest (~/.aethel/permissions.yaml, same format as
v1). Every filesystem and shell action is checked here first."""
import logging
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field

from ..paths import PROJECT_ROOT, aethel_home
from ..tools.paths import real_path

log = logging.getLogger("aethel.permissions")
Verdict = Literal["allow", "ask", "deny"]


@dataclass
class Decision:
    verdict: Verdict
    reason: str


class FilesystemPermissions(BaseModel):
    allowed_read_paths: list[str] = Field(default_factory=list)
    allowed_write_paths: list[str] = Field(default_factory=list)
    forbidden_paths: list[str] = Field(default_factory=list)


class ShellPermissions(BaseModel):
    allowed_commands: list[str] = Field(default_factory=list)
    forbidden_patterns: list[str] = Field(default_factory=list)
    forbidden_arguments: list[str] = Field(default_factory=list)


class Manifest(BaseModel):
    filesystem: FilesystemPermissions = Field(default_factory=FilesystemPermissions)
    shell: ShellPermissions = Field(default_factory=ShellPermissions)


FORBIDDEN_ARGUMENTS = ["-c", "-e", "-m", "--exec", "-command", "-encodedcommand",
                       "|", ";", "&&", "&", "`", "$(", ">", ">>", "<"]


def default_manifest() -> dict:
    home = Path.home()
    return {
        "filesystem": {
            "allowed_read_paths": [str(home / "Documents"), str(home / "Downloads"), str(home / "Desktop"),
                                   str(PROJECT_ROOT)],
            "allowed_write_paths": [str(home / "Documents" / "Aethel"), str(aethel_home() / "scratch")],
            "forbidden_paths": ["C:/Windows", "C:/Program Files", "C:/Program Files (x86)",
                                str(home / ".ssh"), str(home / ".aws")],
        },
        "shell": {
            "allowed_commands": ["git status", "git log", "git diff", "dir", "echo", "type", "where"],
            "forbidden_patterns": ["rm -rf", "format ", "del /f", "del /s", "rd /s", "mkfs", "dd if=",
                                   "shutdown", "reg delete", "icacls", "takeown", "bcdedit"],
            "forbidden_arguments": FORBIDDEN_ARGUMENTS,
        },
    }


# Programs that run arbitrary code or launch other programs: never auto-allowed,
# even when the manifest lists them.
INTERPRETERS = frozenset({"python", "python3", "py", "pythonw", "node", "deno", "bun", "powershell", "pwsh", "cmd",
                          "wscript", "cscript", "mshta", "rundll32", "regsvr32", "bash", "sh", "wsl", "start"})
# Options that make an allowed command write its output to a file (token or token prefix).
OUTPUT_FLAGS = ("--output", "-o")
_SWITCH_RE = re.compile(r"^/[a-z0-9?]{1,2}(:[^\\/]*)?$", re.IGNORECASE)  # cmd switches: /s, /a:h, /?


def _split_command(cmd: str) -> list[str]:
    """Split like cmd.exe does: whitespace, ',', ';' and '=' separate words except
    inside double quotes; the quotes and ^ escapes are dropped."""
    words, current, quoted = [], [], False
    for ch in cmd:
        if ch == '"':
            quoted = not quoted
        elif ch == "^" and not quoted:
            continue
        elif (ch.isspace() or ch in ",;=") and not quoted:
            if current:
                words.append("".join(current))
                current = []
        else:
            current.append(ch)
    if current:
        words.append("".join(current))
    return words


def _program(word: str) -> str:
    name = re.split(r"[\\/]", re.sub(r"[\"'^`]", "", word).lower())[-1]
    name = name[:-4] if name.endswith(".exe") else name
    return re.sub(r"[\d.]+$", "", name) or name  # python3.11 -> python


def _matches(low: str, allowed: str) -> bool:
    return allowed == "*" or low == allowed or low.startswith(allowed + " ")


def _looks_like_path(word: str) -> bool:
    if word.startswith("-") or _SWITCH_RE.match(word):
        return False
    return any(c in word for c in "\\/:%") or word.startswith((".", "~"))


def _names_home_file(word: str) -> bool:
    """A bare word like `_netrc` is still a file when the command runs in home."""
    if word.startswith("-") or _SWITCH_RE.match(word):
        return False
    try:
        return (Path.home() / word).exists()
    except (OSError, ValueError):
        return False


def _expand_arg(word: str) -> str:
    """Resolve an argument the way the shell will see it: %VAR% and ~ expanded,
    relative paths against the shell's working directory (the home folder)."""
    expanded = os.path.expanduser(os.path.expandvars(word))
    return expanded if os.path.isabs(expanded) else str(Path.home() / expanded)


def _norm(p: str) -> str:
    return os.path.normcase(real_path(os.path.expanduser(p)))


def _inside(child: str, parent: str) -> bool:
    try:
        return os.path.commonpath([child, parent]) == parent
    except ValueError:  # different drives
        return False


_DB_FILES = ("aethel.db", "aethel.db-wal", "aethel.db-shm", "aethel.db-journal")


def _protected(target: str, mode: Literal["read", "write"]) -> Decision | None:
    """Hard rules the manifest can't override: the agent may never change its
    own configuration, database or source, drop a .env, or add a startup
    program, and it may never read the database or a .env file."""
    home = aethel_home()
    if target.startswith(("\\\\?\\", "\\\\.\\")):
        return Decision("deny", "Use a normal path (no \\\\?\\ or \\\\.\\ prefix).")
    if re.match(r"^\\\\[^\\]+\\[^\\]*\$(\\|$)", target):
        return Decision("deny", "Administrative network shares (like \\\\host\\C$) are off-limits.")
    # Windows ignores trailing dots and spaces and treats name::$DATA (or any
    # name:stream) as the same file, so compare on the name Windows will use.
    name = os.path.basename(target).split(":", 1)[0].rstrip(". ")
    canonical = os.path.join(os.path.dirname(target), name)
    if name == ".env" or name.startswith(".env."):  # .env.local, .env.production...
        return Decision("deny", ".env files hold secrets and are off-limits.")
    if mode == "read":
        if any(canonical == _norm(str(home / db)) for db in _DB_FILES):
            return Decision("deny", "Aethel's own database is off-limits.")
        return None
    if _inside(target, _norm(str(home))) and not _inside(target, _norm(str(home / "scratch"))):
        return Decision("deny", "Aethel's own settings and data can't be changed by a task.")
    if _inside(target, _norm(str(PROJECT_ROOT))):
        return Decision("deny", "Aethel's own program files can't be changed by a task.")
    appdata = os.environ.get("APPDATA")
    if appdata:
        startup = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup")
        if _inside(target, _norm(startup)):
            return Decision("deny", "Programs that run at sign-in can't be added by a task.")
    return None


class PermissionsInvalid(ValueError):
    """The words are for the user."""


def _whole(path: str) -> str:
    return os.path.expanduser(os.path.expandvars(path.strip()))


class Permissions:
    def __init__(self, path: Path):
        self.path = path
        self.problem: str | None = None  # why the file couldn't be used, for Settings
        try:
            self.manifest = self._load()
        except Exception as exc:  # a typo in the file must not stop Aethel starting, nor allow anything
            log.error("permissions.yaml can't be used, so everything will be asked about: %s", exc)
            self.problem = f"{path.name} couldn't be read, so I ask before everything. {str(exc)[:300]}"
            self.manifest = self._strict()

    @staticmethod
    def _strict() -> Manifest:
        d = default_manifest()
        d["filesystem"].update(allowed_read_paths=[], allowed_write_paths=[])
        d["shell"]["allowed_commands"] = []
        return Manifest.model_validate(d)

    def always_refused(self) -> list[tuple[str, str]]:
        """What no setting or approval opens up, and why (_protected, and the manifest's forbidden paths)."""
        return [("Aethel's own settings, database and program files", "A task can't change what it's allowed to do."),
                (".env files", "They hold passwords and keys."),
                ("The Startup folder", "A task can't add programs that run when you sign in."),
                *((p, "On the off-limits list in permissions.yaml.") for p in self.manifest.filesystem.forbidden_paths)]

    def save(self, *, read: list[str], write: list[str], commands: list[str]) -> None:
        """Checks the lists, writes only them (whatever else is in the file stays) and applies them."""
        fs, sh = self.manifest.filesystem, self.manifest.shell
        # The defaults are always accepted: the installed app is one of them, and it lives in Program Files.
        default = default_manifest()["filesystem"]
        read = self._checked_paths(read, "read", [*fs.allowed_read_paths, *default["allowed_read_paths"]])
        write = self._checked_paths(write, "write", [*fs.allowed_write_paths, *default["allowed_write_paths"]])
        commands = self._checked_commands(commands, sh.allowed_commands)
        try:
            data = yaml.safe_load(self.path.read_text(encoding="utf-8"))
            Manifest.model_validate({k: v for k, v in data.items() if k in ("filesystem", "shell")})
        except Exception:  # unreadable or gone: start again from the defaults, keeping what was there to look at
            if self.path.is_file():
                shutil.copyfile(self.path, self.path.with_suffix(".broken.yaml"))
            data = default_manifest()
        data.setdefault("filesystem", {}).update(allowed_read_paths=read, allowed_write_paths=write)
        data.setdefault("shell", {})["allowed_commands"] = commands
        manifest = Manifest.model_validate({k: data[k] for k in ("filesystem", "shell")})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        os.replace(temp, self.path)  # never a half-written file
        self.manifest, self.problem = manifest, None

    def reset(self) -> None:
        d = default_manifest()
        self.save(read=d["filesystem"]["allowed_read_paths"], write=d["filesystem"]["allowed_write_paths"],
                  commands=d["shell"]["allowed_commands"])

    def _checked_paths(self, paths: list[str], mode: Literal["read", "write"], current: list[str]) -> list[str]:
        out, seen = [], set()
        for path in paths:
            path = path.strip()
            if path == "*" and path in current:  # only by hand in the file, but then it can stay
                out.append(path)
                continue
            whole = _whole(path)
            if not path or not os.path.isabs(whole) or (os.name == "nt" and not os.path.splitdrive(whole)[0]):
                raise PermissionsInvalid(f"“{path}” isn't a full folder path, like C:\\Users\\you\\Documents.")
            norm = _norm(whole)
            if norm in seen:
                raise PermissionsInvalid(f"{path} is on the list twice.")
            seen.add(norm)
            if path not in current:  # what's already there is left alone
                refused = None if norm == _norm(str(aethel_home() / "scratch")) else _protected(norm, mode)
                off = next((f for f in self.manifest.filesystem.forbidden_paths if _inside(norm, _norm(f))), None)
                if refused is not None or off is not None:
                    raise PermissionsInvalid(f"{path} can't be allowed. "
                                             + (refused.reason if refused is not None else f"{off} is off-limits."))
            out.append(whole if "%" in path else path)  # %VARIABLES% are only read here
        return out

    @staticmethod
    def _checked_commands(commands: list[str], current: list[str]) -> list[str]:
        out = []
        for command in (" ".join(c.split()) for c in commands):
            if command not in current:
                if not command or command == "*":
                    raise PermissionsInvalid("Name the command to allow, like “git status”.")
                if _program(command.split()[0]) in INTERPRETERS:
                    raise PermissionsInvalid(f"“{command}” can run any code, so I always ask first.")
            if command.lower() in (c.lower() for c in out):
                raise PermissionsInvalid(f"“{command}” is on the list twice.")
            out.append(command)
        return out

    def _load(self) -> Manifest:
        if not self.path.is_file():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(yaml.safe_dump(default_manifest(), sort_keys=False), encoding="utf-8")
        data = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        return Manifest.model_validate({k: v for k, v in data.items() if k in ("filesystem", "shell")})

    def reload(self) -> None:
        self.manifest, self.problem = self._load(), None

    def check_path(self, path: str, mode: Literal["read", "write"]) -> Decision:
        if not path:
            return Decision("deny", "No path given.")
        target = _norm(path)
        protected = _protected(target, mode)
        if protected is not None:
            return protected
        fs = self.manifest.filesystem
        for forbidden in fs.forbidden_paths:
            if _inside(target, _norm(forbidden)):
                return Decision("deny", f"{forbidden} is off-limits.")
        allowed = fs.allowed_write_paths if mode == "write" else fs.allowed_read_paths
        if mode == "read" and _inside(target, _norm(str(aethel_home() / "scratch"))):
            return Decision("allow", "Inside Aethel's own scratch folder.")  # its own working files
        if "*" in allowed or any(_inside(target, _norm(a)) for a in allowed):
            return Decision("allow", f"Inside your allowed {mode} folders.")
        return Decision("ask", f"Outside the folders I'm allowed to {mode} without asking.")

    def check_command(self, command: str) -> Decision:
        cmd = command.strip()
        low = cmd.lower()
        if not cmd:
            return Decision("deny", "Empty command.")
        sh = self.manifest.shell
        for pattern in sh.forbidden_patterns:
            if pattern.lower() in low:
                return Decision("deny", f"Commands containing '{pattern.strip()}' are blocked.")
        # Normalize quotes and escape chars before tokenizing, but keep original for substring checks
        plain = re.sub(r"[\"'^`]", "", low)
        tokens = plain.split()
        for bad in sh.forbidden_arguments or FORBIDDEN_ARGUMENTS:
            b = bad.lower()
            if b.startswith("-"):
                # Flag-style: match exact token or token prefix (on normalized text)
                if any(t == b or t.startswith(b) for t in tokens):
                    return Decision("deny", f"'{bad}' would let a command run arbitrary code or chain commands.")
            else:
                # Non-flag: substring match on original to catch literal |, backticks, etc.
                if b in low:
                    return Decision("deny", f"'{bad}' would let a command run arbitrary code or chain commands.")
        if any(t.startswith(flag) for t in tokens for flag in OUTPUT_FLAGS):
            return Decision("deny", "Options that write output to a file are blocked.")
        # cmd also expands %CD%, %=C:%, %VAR:~n% and %VAR:a=b%, which we can't
        # resolve here; a %...% pair left after expanding env vars could be any path.
        if os.path.expandvars(cmd).count("%") >= 2:
            return Decision("deny", "Only plain %VARIABLE% references are allowed in commands.")
        words = _split_command(cmd)
        matched = next((a for a in sh.allowed_commands if _matches(low, a.strip().lower())), None)
        # The program itself is never checked as a path; for an allowed command,
        # neither are the words that matched the allowlist entry.
        skip = max(1, len(matched.split())) if matched is not None and matched.strip() != "*" else 1
        path_verdicts = [self.check_path(arg, "read")
                         for arg in (_expand_arg(w) for w in words[skip:] if _looks_like_path(w) or _names_home_file(w))]
        denied = next((d for d in path_verdicts if d.verdict == "deny"), None)
        if denied is not None:
            return denied
        if matched is None:
            return Decision("ask", "Not on the list of commands I may run without asking.")
        if _program(os.path.expandvars(words[0]) if words else "") in INTERPRETERS:
            return Decision("ask", "This starts a program that can run any code, so I check first.")
        if any(d.verdict == "ask" for d in path_verdicts):
            return Decision("ask", "It reads outside the folders I'm allowed to read without asking.")
        return Decision("allow", f"Matches allowed command '{matched}'.")
