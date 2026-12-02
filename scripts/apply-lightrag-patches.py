"""Apply the missing suffix of a pinned, ordered text-patch chain.

Later patches can alter files created by earlier ones, so checking each patch
in reverse against the final tree does not establish idempotence. Reconstruct
only the touched paths from the pinned commit and compare exact intermediate
states before changing the real working tree.
"""
import subprocess
import sys
import tempfile
from pathlib import Path, PurePosixPath


def git(repo, *args, **kwargs):
    return subprocess.run(["git", "-C", str(repo), *map(str, args)], check=True, **kwargs)


def touched_paths(repo, patches):
    paths = set()
    for patch in patches:
        output = git(repo, "apply", "--numstat", "-z", patch, capture_output=True).stdout
        for entry in output.split(b"\0"):
            if not entry:
                continue
            parts = entry.split(b"\t", 2)
            if len(parts) != 3 or not parts[2] or parts[0] == b"-" or parts[1] == b"-":
                raise RuntimeError("Only ordinary text patches without renames are supported")
            name = parts[2].decode("utf-8")
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts:
                raise RuntimeError("Unsafe patch path")
            paths.add(name)
    return sorted(paths)


def snapshot(root, paths):
    result = {}
    for name in paths:
        path = root / name
        if path.is_symlink() or any(p.is_symlink() for p in path.parents if p != root):
            raise RuntimeError(f"Refusing symlink in patch path: {name}")
        if path.exists():
            if not path.is_file():
                raise RuntimeError(f"Not an ordinary file: {name}")
            result[name] = path.read_bytes()
        else:
            result[name] = None
    return result


def apply_chain(repo, pin, patches):
    paths = touched_paths(repo, patches)
    actual = snapshot(repo, paths)
    with tempfile.TemporaryDirectory(prefix="unstruct-patch-check-") as tmp:
        scratch = Path(tmp)
        git(scratch, "init", "-q")
        for name in paths:
            blob = subprocess.run(["git", "-C", str(repo), "show", f"{pin}:{name}"],
                                  capture_output=True)
            if blob.returncode == 0:
                path = scratch / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(blob.stdout)
            elif git(repo, "ls-tree", pin, "--", name, capture_output=True).stdout:
                raise RuntimeError(f"Unable to read pinned file: {name}")
        prefix = 0 if snapshot(scratch, paths) == actual else None
        for index, patch in enumerate(patches, 1):
            git(scratch, "apply", "--check", patch)
            git(scratch, "apply", patch)
            if snapshot(scratch, paths) == actual:
                prefix = index
        if prefix is None:
            raise RuntimeError("Patched files differ from every known patch-chain state; preserve and review local edits before applying")
        if snapshot(repo, paths) != actual:
            raise RuntimeError("Working tree changed during patch validation")
        for patch in patches[:prefix]:
            print(f"Already applied: {patch}", flush=True)
        for patch in patches[prefix:]:
            git(repo, "apply", "--check", patch)
            git(repo, "apply", patch)
            print(f"Applied: {patch}", flush=True)
        if snapshot(repo, paths) != snapshot(scratch, paths):
            raise RuntimeError("Patch-chain verification failed")


if __name__ == "__main__":
    try:
        repo = Path(sys.argv[1]).resolve()
        pin = sys.argv[2]
        patches = [Path(p).resolve() for p in sys.argv[3:]]
        apply_chain(repo, pin, patches)
    except (OSError, subprocess.CalledProcessError, RuntimeError) as exc:
        sys.exit(f"LightRAG patch chain: {exc}")
