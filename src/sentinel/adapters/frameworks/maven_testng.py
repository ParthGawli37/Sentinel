"""Java + TestNG frameworks run by Maven: what is in the folder, and how to run a suite.

Nothing in the folder is changed. ``detect`` only reads files; ``MavenRunner`` starts one
fixed command (``mvn test`` with a suite from ``detect``), never a command from a model.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from pydantic import BaseModel

from sentinel.core.errors import ConfigError
from sentinel.runtime.cancellation import CancellationToken

_SUITE_FILE = re.compile(r"<suiteXmlFile>\s*([^<]+?)\s*</suiteXmlFile>")
_PROPERTY = re.compile(r"\$\{([\w.\-]+)\}")
_SAFE = re.compile(r"^[\w .\-]+$")
_SAFE_URL = re.compile(r"^https?://[\w.\-:/~]+$")
_USER = r"(?:LOGIN|USERNAME|USER|EMAIL)"
_PASS = r"(?:PASSWORD|PASSWD|PASS|PWD)"  # noqa: S105 - a pattern of names
_ACCOUNT = re.compile(rf"\b([A-Z][A-Z0-9_]*?)_({_USER}|{_PASS})\b")
_ACCOUNT_KEY = re.compile(rf"^\s*#?\s*([a-z][\w.\-]*?)[.\-]({_USER}|{_PASS})\s*=", re.I | re.M)
_CASE = re.compile(r"\bid\s*=\s*\"([^\"]+)\"[^;{}]*?(?:\{[^{};]*\}[^;{}]*?)*?\bvoid\s+(\w+)\s*\(")
_LOCAL = ("localhost", "127.0.0.1", "[::1]")
_SKIP_DIRS = {"target", ".git", "node_modules", "build", ".idea", ".settings"}
_MAX_FILE = 2_000_000


class FrameworkSuite(BaseModel):
    name: str  # what the runner is given
    title: str = ""  # the suite's own name
    about: str = ""  # the first comment in its file
    mobile: bool = False


class Account(BaseModel):
    """A login the framework reads from environment variables (names only)."""

    title: str  # "Society Manager", or the variable prefix in words
    prefix: str  # MANAGER
    user_var: str
    password_var: str


class Framework(BaseModel):
    root: str
    suites: list[FrameworkSuite]
    suite_property: str = ""  # -D<name>=<suite>; "" passes the suite file itself
    suite_pattern: str  # src/test/resources/suites/{}.xml
    environments: list[str] = []
    environment: str = ""  # the default one
    sites: dict[str, dict[str, str]] = {}  # environment -> setting -> address
    accounts: list[Account] = []
    tests: int = 0
    case_ids: dict[str, str] = {}

    def suite(self, said: str) -> FrameworkSuite:
        want = _plain(said)
        for s in self.suites:
            if want and want in (_plain(s.name), _plain(s.title)):
                return s
        known = ", ".join(s.name for s in self.suites)
        raise ConfigError(
            f"The framework has no suite {said.strip() or '(no name)'}. It has: {known}."
        )

    def environment_for(self, suite: str) -> str:
        """A suite with settings of its own (selftest) uses them; others the default."""
        return suite if suite in self.environments else self.environment


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _read(path: Path) -> str:
    try:
        if path.stat().st_size > _MAX_FILE:
            return ""
        return path.read_text("utf-8", errors="replace")
    except OSError:
        return ""


def _files(root: Path, *endings: str) -> list[Path]:
    found: list[Path] = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS]
        found += [Path(folder) / n for n in names if n.endswith(endings)]
    return sorted(found)


def detect(folder: str | Path) -> Framework:
    """Read a framework folder. Raises ConfigError, in plain words, when it is not one
    Sentinel can run yet."""
    root = Path(str(folder).strip().strip("\"'")).expanduser()
    if not root.is_dir():
        raise ConfigError(f"There is no folder {root}.")
    pom = _read(root / "pom.xml")
    if not pom:
        raise ConfigError(
            f"{root} has no pom.xml. I can run Java frameworks built with Maven and TestNG; "
            "give me the folder that holds pom.xml."
        )
    if "testng" not in pom.lower():
        raise ConfigError(f"{root} does not use TestNG, the only Java test runner I know so far.")
    pattern, prop, suites = _suites(root, pom)
    if not suites:
        raise ConfigError(f"I found no TestNG suite files for {root / 'pom.xml'}.")
    java = _files(root / "src", ".java")
    environments, default, sites = _settings(root)
    sources = {p: _read(p) for p in java}
    return Framework(
        root=str(root.resolve()),
        suites=suites,
        suite_property=prop,
        suite_pattern=pattern,
        environments=environments,
        environment=default,
        sites=sites,
        accounts=_accounts(root, list(sources.values())),
        tests=sum(len(re.findall(r"^\s*@Test\b", t, re.M)) for t in sources.values()),
        case_ids={
            f"{p.stem}.{m.group(2)}": m.group(1) for p, t in sources.items()
            for m in _CASE.finditer(t)
        },
    )  # fmt: skip


def _suites(root: Path, pom: str) -> tuple[str, str, list[FrameworkSuite]]:
    """(file pattern, Maven property, suites) from the pom's ``<suiteXmlFile>``."""
    listed = _SUITE_FILE.findall(pom)
    for entry in listed:
        entry = entry.replace("${project.basedir}/", "").replace("${basedir}/", "")
        if len(props := _PROPERTY.findall(entry)) == 1:
            pattern = _PROPERTY.sub("{}", entry)
            files = sorted(root.glob(_PROPERTY.sub("*", entry)))
            return pattern, props[0], [s for f in files if (s := _suite(f, f.stem))]
    fixed = [root / e for e in listed if "$" not in e]
    if not fixed:
        fixed = [p for p in _files(root / "src", ".xml") if "<suite" in _read(p)]
        fixed += sorted(root.glob("testng*.xml"))
    by_name = {f.relative_to(root).as_posix(): f for f in fixed if f.is_file()}
    return "{}", "", [s for name, f in by_name.items() if (s := _suite(f, name))]


def _suite(path: Path, name: str) -> FrameworkSuite | None:
    text = _read(path)
    title = re.search(r"<suite\b[^>]*?\bname\s*=\s*\"([^\"]*)\"", text)
    if title is None or not _SAFE.match(name.replace("/", "")):
        return None
    comment = re.search(r"<!--(.*?)-->", text, re.S)
    about = " ".join(comment.group(1).split()) if comment else ""
    mobile = bool(re.search(r"\b(android|appium|mobile|ios)\b", f"{name} {title[1]} {about}", re.I))
    return FrameworkSuite(name=name, title=title.group(1), about=about[:200], mobile=mobile)


def _properties(text: str) -> dict[str, str]:
    pairs = re.findall(r"^\s*([^#!\s=:][^=:\s]*)\s*[=:]\s*(.*?)\s*$", text, re.M)
    return {k: v.replace("\\:", ":").replace("\\=", "=") for k, v in pairs}


def _settings(root: Path) -> tuple[list[str], str, dict[str, dict[str, str]]]:
    """(environments, the default one, their site addresses) from the properties files.
    A file that sets ``env`` holds the shared defaults; the files next to it are one
    environment each. Without one, every file counts as shared."""
    files = {p: _properties(_read(p)) for p in _files(root / "src", ".properties")}
    shared = next((p for p, v in files.items() if v.get("env")), None)
    if shared is None:
        merged = {k: v for values in files.values() for k, v in values.items()}
        return [], "", {"": _addresses(merged)}
    per = {p.stem: v for p, v in files.items() if p.parent == shared.parent and p != shared}
    default = files[shared]["env"]
    names = sorted({*per, default})
    return names, default, {n: _addresses({**files[shared], **per.get(n, {})}) for n in names}


def _addresses(values: dict[str, str]) -> dict[str, str]:
    """The web addresses the tests use. Servers on this PC (Appium, a Selenium grid) are
    tools, not the site under test."""
    return {
        k: v for k, v in values.items()
        if _SAFE_URL.match(v) and not any(f"//{h}" in v for h in _LOCAL)
    }  # fmt: skip


def _accounts(root: Path, sources: list[str]) -> list[Account]:
    """Logins read from ``X_LOGIN`` and ``X_PASSWORD``. Only names are read, no values."""
    props = [_read(p) for p in _files(root / "src", ".properties")]
    texts = [*sources, *props, _read(root / "README.md"), _read(root / "Jenkinsfile")]
    names: dict[str, dict[str, str]] = {}

    def add(prefix: str, ending: str) -> None:
        kind = "password" if re.fullmatch(_PASS, ending) else "user"
        names.setdefault(prefix, {}).setdefault(kind, f"{prefix}_{ending}")

    for text in texts:
        for m in _ACCOUNT.finditer(text):
            add(m.group(1), m.group(2))
        for m in _ACCOUNT_KEY.finditer(text):
            add(re.sub(r"[.\-]", "_", m.group(1)).upper(), m.group(2).upper())
    out: list[Account] = []
    for prefix, got in sorted(names.items()):
        if len(got) != 2:
            continue
        title = prefix.replace("_", " ").title()
        said = re.compile(rf"\"{re.escape(prefix.lower())}\"\s*,\s*\"([^\"]{{2,40}})\"")
        for text in sources:
            if m := said.search(text):
                title = m.group(1)
                break
        out.append(Account(title=title, prefix=prefix, user_var=got["user"],
                           password_var=got["password"]))  # fmt: skip
    return out


# -- running ---------------------------------------------------------------------------
class MavenRun(BaseModel):
    command: list[str]
    exit_code: int | None  # None: stopped before it ended
    stopped: str = ""  # why it was stopped
    log: str
    results_xml: str = ""  # "" when no test ran
    seconds: float


_WINDOWS_PLACES = (
    "Apache/apache-maven*/bin/mvn.cmd", "apache-maven*/bin/mvn.cmd", "Maven/*/bin/mvn.cmd",
    "Maven/bin/mvn.cmd", "JetBrains/*/plugins/maven/lib/maven3/bin/mvn.cmd",
)  # fmt: skip


def find_maven(root: Path, env: Mapping[str, str]) -> str:
    """The framework's own wrapper, then PATH, then the usual places."""
    name = "mvn.cmd" if sys.platform == "win32" else "mvn"
    wrapper = root / ("mvnw.cmd" if sys.platform == "win32" else "mvnw")
    if wrapper.is_file():
        return str(wrapper)
    if found := shutil.which("mvn", path=env.get("PATH")):
        return found
    for home in (env.get("MAVEN_HOME"), env.get("M2_HOME")):
        if home and (Path(home) / "bin" / name).is_file():
            return str(Path(home) / "bin" / name)
    bases = [env.get("ProgramFiles"), env.get("ProgramFiles(x86)"), env.get("SystemDrive")]
    for base in (b for b in bases if b):
        for place in _WINDOWS_PLACES:
            if hits := sorted(Path(base + "/").glob(place)):
                return str(hits[-1])
    raise ConfigError(
        "I cannot find Maven, which runs this framework. Install it "
        "(https://maven.apache.org/install.html), check that `mvn -v` works in a new "
        "terminal, then start me again."
    )


class MavenRunner:
    """Starts ``mvn test`` for one suite and waits for it. ``env`` is this program's own
    environment (tests pass another)."""

    def __init__(self, env: Mapping[str, str] | None = None, poll: float = 0.3) -> None:
        self._env = dict(os.environ if env is None else env)
        self._poll = poll

    def command(self, fw: Framework, suite: str, environment: str) -> list[str]:
        """Only names and addresses ``detect`` read go in, each checked again here: on
        Windows ``mvn.cmd`` runs in a command shell."""
        name = fw.suite(suite).name
        cmd = [find_maven(Path(fw.root), self._env), "-B", "test"]
        file = fw.suite_pattern.replace("{}", name)
        prop = f"-D{fw.suite_property}={name}" if fw.suite_property else (
            f"-Dsurefire.suiteXmlFiles={file}")  # fmt: skip
        cmd.append(prop)
        if environment:
            if not _SAFE.match(environment):
                raise ConfigError(f"I cannot pass the environment name {environment} on.")
            cmd.append(f"-Denv={environment}")
        # The address is said out loud, so the run cannot go to another site than the one
        # that was checked, whatever this PC's environment variables say.
        for key, url in sorted(fw.sites.get(environment, {}).items()):
            if re.fullmatch(r"[\w.\-]+", key) and _SAFE_URL.match(url):
                cmd.append(f"-D{key}={url}")
        return cmd

    def run(
        self,
        fw: Framework,
        suite: str,
        environment: str,
        *,
        extra_env: Mapping[str, str],
        drop: Sequence[str],
        cancel: CancellationToken,
        progress: Callable[[str], None],
        timeout: float = 3600,
    ) -> MavenRun:
        root = Path(fw.root)
        cmd = self.command(fw, suite, environment)
        env = {k: v for k, v in self._env.items() if k not in set(drop)} | dict(extra_env)
        started, begun = time.time(), time.monotonic()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen(  # noqa: S603 - fixed command, values checked above
                cmd, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, creationflags=flags,
                start_new_session=sys.platform != "win32",
            )  # fmt: skip
        except OSError as exc:
            raise ConfigError(f"Maven did not start: {exc}") from exc
        lines: list[str] = []
        testing = threading.Event()

        def read() -> None:
            assert proc.stdout is not None  # noqa: S101 - PIPE was asked for
            for raw in proc.stdout:
                line = raw.decode("utf-8", errors="replace").rstrip()
                lines.append(line)
                if "T E S T S" in line:
                    testing.set()

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        stopped, said_testing, next_note = "", False, 60.0
        progress("Building the framework")
        while proc.poll() is None:
            waited = time.monotonic() - begun
            if cancel.wait(self._poll):
                stopped = cancel.reason
            elif waited > timeout:
                stopped = f"no end after {timeout / 60:.0f} minutes"
            if stopped:
                _end(proc)
                break
            if testing.is_set() and not said_testing:
                said_testing = True
                progress("Tests are running")
            if waited > next_note:
                progress(f"Still running, {waited / 60:.0f} min so far")
                next_note += 60
        reader.join(5)
        results = root / "target" / "surefire-reports" / "testng-results.xml"
        fresh = results.is_file() and results.stat().st_mtime >= started - 2
        return MavenRun(
            command=cmd,
            exit_code=None if stopped else proc.returncode,
            stopped=stopped,
            log="\n".join(list(lines)),
            results_xml=results.read_text("utf-8", errors="replace") if fresh else "",
            seconds=time.monotonic() - begun,
        )


def _end(proc: subprocess.Popen[bytes]) -> None:
    """Stop the run and everything it started (the test JVM, the browsers)."""
    if sys.platform == "win32":  # pragma: no cover - Windows only
        subprocess.run(  # noqa: S603
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],  # noqa: S607
            capture_output=True, check=False, timeout=30,
        )  # fmt: skip
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(5)
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
    proc.wait(30)


def own_reports(root: str, since: float, limit: int = 4) -> list[str]:
    """The framework's own HTML and Excel reports written since ``since``."""
    folder = Path(root) / "reports"
    if not folder.is_dir():
        return []
    found = [p for p in _files(folder, ".html", ".xlsx") if "history" not in p.parts]
    fresh = [p for p in found if p.stat().st_mtime >= since - 2]
    return [str(p) for p in fresh[:limit]]
