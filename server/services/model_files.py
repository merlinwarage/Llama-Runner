"""Which files on disk belong to one models.ini section (for 'Delete + model file')."""
import os

from server.args import join_base
from server.services.ini_store import IGNORE_TOKEN_RE, MODEL_EXTS, PART_RE


def model_file(value, base_dir):
    """Absolute path of an ini value that holds a path ('' when unset); relative paths resolve against base_dir."""
    p = join_base(value, base_dir)
    return os.path.normpath(os.path.abspath(p)) if p else ""


def deletion_plan(path):
    """(folder, files, others) for an existing model file: the folder, the files that could go with it, and
    what the folder keeps besides them (others = 0 meaning it ends up empty).

    Candidates are the file itself (listed first), its shards and the mmproj/mtp/dflash sidecars - all inside
    the model's own folder on purpose: projectors, drafts and engram models kept in a shared folder belong to
    other sections and are never offered.
    """
    folder = os.path.dirname(path)
    stem, _ = os.path.splitext(os.path.basename(path))
    base = PART_RE.sub("", stem).strip().lower()
    shards = PART_RE.search(stem)
    total = shards.group(2) if shards else None
    files, others = [], 0
    with os.scandir(folder) as it:
        for e in it:
            try:
                if not e.is_file():
                    others += 1  # a sub-folder keeps the model folder non-empty too
                    continue
                s, ext = os.path.splitext(e.name)
                part = PART_RE.search(s)
                shard = bool(part) and part.group(2) == total and PART_RE.sub("", s).strip().lower() == base
                is_model = ext.lower() in MODEL_EXTS
                if os.path.normcase(e.path) == os.path.normcase(path) or (is_model and (shard or IGNORE_TOKEN_RE.search(s))):
                    files.append(e.path)
                else:
                    others += 1
            except OSError:
                others += 1
    files.sort(key=lambda p: (os.path.normcase(p) != os.path.normcase(path), p.lower()))
    return folder, files, others