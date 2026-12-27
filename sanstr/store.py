"""Configuration and the named-template store.

Nothing is created on disk until a template is actually saved, so read-only
commands never have side effects.  Locations::

    $SANSTR_HOME            (default ~/.sanstr)
      templates/NAME.tmpl
    ~/.sanstrrc             INI: [DEFAULT] template_dir = … , default_editor = …
"""

from __future__ import annotations

import configparser
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from .errors import SanstrError
from .strings import did_you_mean

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")


class Config:
    def __init__(self, home: Optional[Path] = None, rc: Optional[Path] = None) -> None:
        user_home = Path.home()
        self.home = Path(home or os.environ.get("SANSTR_HOME") or user_home / ".sanstr")
        self.rc = Path(rc or os.environ.get("SANSTRRC") or user_home / ".sanstrrc")
        self._cp = configparser.ConfigParser()
        if self.rc.is_file():
            try:
                self._cp.read(self.rc, encoding="utf-8")
            except configparser.Error as e:
                raise SanstrError(f"cannot parse {self.rc}: {e}")

    @property
    def template_dir(self) -> Path:
        v = self._cp.get("DEFAULT", "template_dir", fallback="")
        return Path(os.path.expanduser(v)) if v else self.home / "templates"

    @property
    def editor(self) -> str:
        for env in ("VISUAL", "EDITOR"):
            if os.environ.get(env):
                return os.environ[env]
        v = self._cp.get("DEFAULT", "default_editor", fallback="")
        if v:
            return v
        if sys.platform == "win32":
            return "notepad"
        return "nano" if shutil.which("nano") else "vi"


class TemplateStore:
    def __init__(self, config: Optional[Config] = None) -> None:
        self.config = config or Config()

    @property
    def dir(self) -> Path:
        return self.config.template_dir

    def _path(self, name: str) -> Path:
        if name.endswith(".tmpl"):
            name = name[:-5]
        if not _NAME.match(name):
            raise SanstrError(f"invalid template name {name!r}",
                              hint="use letters, digits, '.', '_' and '-' (no slashes)")
        return self.dir / f"{name}.tmpl"

    def list(self) -> List[str]:
        if not self.dir.is_dir():
            return []
        return sorted(p.stem for p in self.dir.glob("*.tmpl"))

    def exists(self, name: str) -> bool:
        try:
            return self._path(name).is_file()
        except SanstrError:
            return False

    def path(self, name: str) -> Path:
        p = self._path(name)
        if not p.is_file():
            raise SanstrError(f"template {name!r} not found", hint=did_you_mean(name, self.list())
                              or f"saved templates live in {self.dir}")
        return p

    def read(self, name: str) -> str:
        return self.path(name).read_text(encoding="utf-8")

    def save(self, name: str, content: str, overwrite: bool = False) -> Path:
        p = self._path(name)
        if p.exists() and not overwrite:
            raise SanstrError(f"template {name!r} already exists", hint="pass --force to replace it")
        p.parent.mkdir(parents=True, exist_ok=True)
        from .fs import atomic_write
        atomic_write(p, content.encode("utf-8"))
        return p

    def delete(self, name: str) -> None:
        self.path(name).unlink()

    def edit(self, name: str) -> None:
        p = self._path(name)
        if not p.exists():
            self.save(name, "")
        import shlex
        cmd = shlex.split(self.config.editor) + [str(p)]
        try:
            subprocess.run(cmd, check=True)
        except (OSError, subprocess.CalledProcessError) as e:
            raise SanstrError(f"could not run editor {self.config.editor!r}: {e}",
                              hint="set $EDITOR or default_editor in ~/.sanstrrc")
