"""ddipack: one versioned, single-file (SQLite) form of a DDI table folder.

Pure stdlib. Public API:
    ddipack.open(path) -> Pack          read-only .ddipack file
    ddipack.source(path_or_dir)         same .table_id/.release/.rows(name) for a folder or a pack
    python3 -m ddipack.build --table DIR --out FILE.ddipack
"""
from .pack import (PACK_FORMAT, Pack, FolderSource, PackError, VerifyError,
                   open, source, sha256_file)

__all__ = ["PACK_FORMAT", "Pack", "FolderSource", "PackError", "VerifyError",
           "open", "source", "sha256_file"]
