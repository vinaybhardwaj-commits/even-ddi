"""engine_version / resolver_version = the version of the release that runs:
1. the installed package version (importlib.metadata, distribution "ddi-checker"), else
2. the one-word VERSION file at the root of a checkout or clone, else
3. "unknown".
The same value on an installed package, a clone and the container image. package_version() (the git tree id of a
package directory) is kept as a helper; module_version() does not use it."""
import os
import subprocess

_cache = {}


def _git(args, cwd):
    r = subprocess.run(["git"] + args, cwd=cwd, capture_output=True, text=True, timeout=5)
    return r.stdout.strip() if r.returncode == 0 else None


def package_version(pkg_dir):
    pkg_dir = os.path.abspath(pkg_dir)
    if pkg_dir in _cache:
        return _cache[pkg_dir]
    out = "unknown"
    try:
        top = _git(["rev-parse", "--show-toplevel"], pkg_dir)
        if top:
            rel = os.path.relpath(pkg_dir, top)
            tree = _git(["rev-parse", "HEAD:" + rel], top)
            if tree:
                dirty = _git(["status", "--porcelain", "--", rel], top)
                out = tree[:12] + ("-dirty" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        pass
    _cache[pkg_dir] = out
    return out


def _version_file(directory):
    """A VERSION file at the repo root (written at image build where there is no .git)."""
    try:
        with open(os.path.join(os.path.dirname(directory), "VERSION"), encoding="utf-8") as f:
            v = f.read().strip()
        return v if v and len(v) <= 40 and v.replace("-", "").replace(".", "").isalnum() else None
    except OSError:
        return None


def _installed_version():
    try:
        from importlib import metadata
        v = metadata.version("ddi-checker")
    except Exception:       # not installed (a clone), or no metadata
        return None
    return v if v and len(v) <= 40 else None


def module_version(mod):
    d = os.path.dirname(os.path.abspath(getattr(mod, "__file__", ".")))
    return _installed_version() or _version_file(d) or "unknown"
