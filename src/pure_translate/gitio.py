"""All git and gh access, in one place.

Two rules shape this module:

1. **The read path never touches a working tree.** ``git show <sha>:<path>``
   reads a blob straight out of the object database, so loading the grid cannot
   disturb whatever branch you happen to have checked out, needs no lock, and
   caches perfectly against the SHA it came from.

2. **The write path uses a throwaway worktree.** ``git worktree add`` gives us a
   separate checkout that shares the repo's object store and remotes. Your
   working tree, your branch, and your uncommitted changes are untouched, and
   the push still goes to the real remote. The worktree is removed afterwards
   even when something fails.

Nothing here ever prompts: ``GIT_TERMINAL_PROMPT=0`` means a missing credential
fails fast instead of hanging a request forever.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .settings import Settings

__all__ = [
    "GitError",
    "GitNotFound",
    "CommandRun",
    "WriteReport",
    "Git",
]


class GitError(RuntimeError):
    """A git or gh command failed."""

    def __init__(self, args: list[str], code: int, stderr: str) -> None:
        pretty = " ".join(args)
        super().__init__(f"`{pretty}` exited {code}: {stderr.strip() or '(no output)'}")
        self.args_run = args
        self.code = code
        self.stderr = stderr


class GitNotFound(RuntimeError):
    pass


@dataclass(slots=True)
class CommandRun:
    """A command we ran (or would have run), for showing the user."""

    command: str
    ran: bool
    ok: bool = True
    output: str = ""


@dataclass(slots=True)
class WriteReport:
    base_sha: str
    branch: str
    files: list[str] = field(default_factory=list)
    diff: str = ""
    diffstat: str = ""
    commands: list[CommandRun] = field(default_factory=list)
    pushed: bool = False
    commit_sha: str | None = None
    pr_url: str | None = None
    dry_run: bool = True


_SAFE_BRANCH = re.compile(r"[^A-Za-z0-9._/-]+")


def safe_branch_component(text: str) -> str:
    """Make *text* safe for a git ref, without surprising the user."""
    cleaned = _SAFE_BRANCH.sub("-", text.strip()).strip("-./")
    return cleaned or "anon"


class Git:
    def __init__(self, settings: Settings) -> None:
        self.s = settings
        git = shutil.which("git")
        if not git:
            raise GitNotFound(
                "git is not on PATH. Install Git and reopen your shell."
            )
        self.git = git
        self.gh = shutil.which("gh")

    # -- plumbing ------------------------------------------------------------

    def _env(self) -> dict[str, str]:
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["LC_ALL"] = "C.UTF-8"
        # Never let a global hooks path or pager interfere with a scripted run.
        env["GIT_PAGER"] = "cat"
        env.pop("GIT_DIR", None)
        env.pop("GIT_WORK_TREE", None)
        return env

    def _run_raw(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        check: bool = True,
        timeout: int = 120,
        stdin: bytes | None = None,
    ) -> tuple[int, bytes, str]:
        proc = subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            input=stdin,
            capture_output=True,
            env=self._env(),
            timeout=timeout,
        )
        stderr = proc.stderr.decode("utf-8", "replace")
        if check and proc.returncode != 0:
            raise GitError(args, proc.returncode, stderr)
        return proc.returncode, proc.stdout, stderr

    def run(
        self,
        *args: str,
        cwd: Path | None = None,
        check: bool = True,
        timeout: int = 120,
    ) -> str:
        """Run git in the repo (or *cwd*) and return stdout as text."""
        cmd = [self.git, "-C", str(cwd or self.s.repo), *args]
        _, out, _ = self._run_raw(cmd, check=check, timeout=timeout)
        return out.decode("utf-8", "replace")

    # -- read path -----------------------------------------------------------

    def rev_parse(self, ref: str) -> str:
        return self.run("rev-parse", ref).strip()

    def ref_exists(self, ref: str) -> bool:
        code, _, _ = self._run_raw(
            [self.git, "-C", str(self.s.repo), "rev-parse", "--verify", "--quiet", ref],
            check=False,
        )
        return code == 0

    def fetch(self, timeout: int = 120) -> CommandRun:
        """Refresh the remote ref. Refs only -- no working tree is touched."""
        cmd = [
            self.git,
            "-C",
            str(self.s.repo),
            "fetch",
            "--quiet",
            self.s.remote,
            self.s.line,
        ]
        code, _, stderr = self._run_raw(cmd, check=False, timeout=timeout)
        return CommandRun(
            command="git " + " ".join(cmd[3:]),
            ran=True,
            ok=code == 0,
            output=stderr.strip(),
        )

    def show_text(self, ref: str, repo_path: str) -> str:
        """Read a file's contents at *ref*. Decoded strictly as UTF-8."""
        cmd = [self.git, "-C", str(self.s.repo), "show", f"{ref}:{repo_path}"]
        _, out, _ = self._run_raw(cmd)
        return out.decode("utf-8")

    def path_exists(self, ref: str, repo_path: str) -> bool:
        code, _, _ = self._run_raw(
            [self.git, "-C", str(self.s.repo), "cat-file", "-e", f"{ref}:{repo_path}"],
            check=False,
        )
        return code == 0

    def head_summary(self) -> dict[str, str]:
        return {
            "branch": self.run("rev-parse", "--abbrev-ref", "HEAD").strip(),
            "sha": self.rev_parse("HEAD")[:10],
        }

    def last_change(self, ref: str, repo_path: str) -> dict[str, str] | None:
        """Most recent commit touching *repo_path*, for the file-level footer."""
        out = self.run(
            "log", "-1", "--format=%h%x1f%an%x1f%ad%x1f%s", "--date=short", ref,
            "--", repo_path, check=False,
        ).strip()
        if not out:
            return None
        parts = out.split("\x1f")
        if len(parts) != 4:
            return None
        return {"sha": parts[0], "author": parts[1], "date": parts[2], "subject": parts[3]}

    def grep(self, pattern: str, ref: str, *paths: str) -> list[str]:
        """`git grep` over tracked files at *ref*. Returns raw `path:line:text`."""
        args = [
            "grep",
            "--no-color",
            "-n",
            "-I",
            "-E",
            pattern,
            ref,
            "--",
            *paths,
        ]
        code, out, _ = self._run_raw(
            [self.git, "-C", str(self.s.repo), *args], check=False, timeout=180
        )
        if code not in (0, 1):  # 1 == no matches
            return []
        return out.decode("utf-8", "replace").splitlines()

    # -- write path ----------------------------------------------------------

    def _new_worktree_dir(self) -> Path:
        self.s.worktree_root.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        return self.s.worktree_root / f"wt-{stamp}-{os.getpid()}"

    def _remove_worktree(self, path: Path) -> None:
        self._run_raw(
            [self.git, "-C", str(self.s.repo), "worktree", "remove", "--force", str(path)],
            check=False,
            timeout=120,
        )
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
        self._run_raw(
            [self.git, "-C", str(self.s.repo), "worktree", "prune"],
            check=False,
        )

    def write_changes(
        self,
        *,
        files: dict[str, str],
        branch: str,
        message: str,
        author_name: str,
        author_email: str,
        base_sha: str | None = None,
        push: bool = False,
        pr_title: str | None = None,
        pr_body: str | None = None,
    ) -> WriteReport:
        """Commit *files* (repo-relative path -> full new text) on a new branch.

        With ``push=False`` this stops after building the commit and returns the
        exact patch that *would* land, then cleans up completely -- no branch, no
        remote change. That is the default, so a misconfigured console cannot
        write to anybody's repository by accident.
        """
        if not files:
            raise ValueError("no files to write")

        base_sha = base_sha or self.rev_parse(self.s.base_ref)
        report = WriteReport(base_sha=base_sha, branch=branch, dry_run=not push)
        wt = self._new_worktree_dir()

        try:
            self.run(
                "worktree", "add", "--quiet", "--detach", str(wt), base_sha,
                timeout=300,
            )
            report.commands.append(
                CommandRun(f"git worktree add --detach {wt.name} {base_sha[:10]}", True)
            )

            self.run("checkout", "--quiet", "-b", branch, cwd=wt, timeout=120)
            report.commands.append(CommandRun(f"git checkout -b {branch}", True))

            for repo_path, text in files.items():
                target = wt / repo_path
                if not target.parent.exists():
                    raise GitError(
                        ["write", repo_path], 1, f"{target.parent} missing in worktree"
                    )
                # newline="" so the '\n' we composed is written verbatim: no
                # CRLF translation, on any platform.
                with open(target, "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
                report.files.append(repo_path)

            self.run("add", "--", *report.files, cwd=wt)
            report.diff = self.run("diff", "--cached", "--no-color", cwd=wt)
            report.diffstat = self.run("diff", "--cached", "--stat", "--no-color", cwd=wt).strip()

            if not report.diff.strip():
                raise ValueError("the submitted values match the base ref exactly")

            self.run(
                "-c", f"user.name={author_name}",
                "-c", f"user.email={author_email}",
                "commit", "--quiet",
                "-m", message,
                "--author", f"{author_name} <{author_email}>",
                cwd=wt,
            )
            report.commit_sha = self.run("rev-parse", "HEAD", cwd=wt).strip()
            report.commands.append(
                CommandRun(f"git commit --author '{author_name} <{author_email}>'", True)
            )

            if not push:
                report.commands.append(
                    CommandRun(f"git push -u {self.s.remote} {branch}", False)
                )
                report.commands.append(CommandRun("gh pr create", False))
                return report

            self.run("push", "--quiet", "-u", self.s.remote, branch, cwd=wt, timeout=300)
            report.pushed = True
            report.commands.append(CommandRun(f"git push -u {self.s.remote} {branch}", True))

            report.pr_url = self._create_pr(
                cwd=wt,
                branch=branch,
                title=pr_title or message,
                body=pr_body or "",
            )
            report.commands.append(
                CommandRun("gh pr create", True, output=report.pr_url or "")
            )
            return report
        finally:
            self._remove_worktree(wt)
            if not report.pushed:
                # The branch only ever existed inside the worktree; drop the
                # local ref so a dry run leaves absolutely nothing behind.
                self._run_raw(
                    [self.git, "-C", str(self.s.repo), "branch", "-D", branch],
                    check=False,
                )

    def _create_pr(self, *, cwd: Path, branch: str, title: str, body: str) -> str | None:
        if not self.gh:
            return None
        args = [
            self.gh,
            "pr",
            "create",
            "--base",
            self.s.line,
            "--head",
            branch,
            "--title",
            title,
            "--body-file",
            "-",
        ]
        if self.s.github_repo:
            args += ["--repo", self.s.github_repo]
        code, out, stderr = self._run_raw(
            args, cwd=cwd, check=False, timeout=180, stdin=body.encode("utf-8")
        )
        text = out.decode("utf-8", "replace").strip()
        if code != 0:
            raise GitError(["gh", "pr", "create"], code, stderr or text)
        for line in text.splitlines():
            if line.startswith("http"):
                return line.strip()
        return text or None

    def gh_available(self) -> bool:
        return self.gh is not None

    def gh_account(self) -> str | None:
        if not self.gh:
            return None
        code, out, stderr = self._run_raw(
            [self.gh, "auth", "status"], check=False, timeout=60
        )
        if code != 0:
            return None
        blob = (out.decode("utf-8", "replace") + stderr).strip()
        match = re.search(r"account\s+(\S+)", blob)
        return match.group(1) if match else None
