#!/usr/bin/env python3
"""Packs a MyDGX checkout without git (copied folder, zip download) into a tar.gz.

Follows the .gitignore files of the tree, so the archive matches `git ls-files --cached --others
--exclude-standard`. .git and .env files other than .env.example are never packed, whatever the
.gitignore says.
    scripts/pack-tree.py REPO ARCHIVE
"""
import fnmatch
import gzip
import os
import sys
import tarfile


def never_packed(name, is_dir):
    if is_dir:
        return name == ".git"
    return name == ".env" or (name.startswith(".env.") and name != ".env.example")


def read_rules(directory, base):
    try:
        with open(os.path.join(directory, ".gitignore"), encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return []
    rules = []
    for line in lines:
        line = line.rstrip()
        if not line or line.startswith("#"):
            continue
        negate = line.startswith("!")
        if negate:
            line = line[1:]
        dir_only = line.endswith("/")
        line = line.rstrip("/")
        anchored = "/" in line
        rules.append((base, line.lstrip("/"), negate, dir_only, anchored))
    return rules


def ignored(rel, is_dir, rules):
    result = False
    for base, pattern, negate, dir_only, anchored in rules:
        if dir_only and not is_dir:
            continue
        local = rel[len(base) + 1:] if base else rel
        target = local if anchored else os.path.basename(local)
        if fnmatch.fnmatchcase(target, pattern):
            result = not negate
    return result


def main():
    repo, archive = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
    rules_for = {"": read_rules(repo, "")}
    files = []
    for root, dirs, names in os.walk(repo):
        rel_root = os.path.relpath(root, repo)
        rel_root = "" if rel_root == "." else rel_root
        rules = rules_for[rel_root]
        kept = []
        for name in sorted(dirs):
            rel = f"{rel_root}/{name}" if rel_root else name
            path = os.path.join(root, name)
            if never_packed(name, True) or ignored(rel, True, rules):
                continue
            if os.path.islink(path):
                files.append(rel)
                continue
            rules_for[rel] = rules + read_rules(path, rel)
            kept.append(name)
        dirs[:] = kept
        for name in sorted(names):
            rel = f"{rel_root}/{name}" if rel_root else name
            path = os.path.join(root, name)
            if never_packed(name, False) or os.path.abspath(path) == archive or ignored(rel, False, rules):
                continue
            files.append(rel)
    # Fixed gzip header and owners: the same tree always gives the same bytes, so install.sh can
    # tell whether the installed copy is current.
    def normalize(info):
        info.mtime = int(info.mtime)
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        return info

    with open(archive, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as packed:
        with tarfile.open(fileobj=packed, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for rel in files:
                tar.add(os.path.join(repo, rel), arcname=rel, recursive=False, filter=normalize)
    print(len(files))


if __name__ == "__main__":
    main()
