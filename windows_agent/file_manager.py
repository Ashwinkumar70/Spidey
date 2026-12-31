"""Restricted, path-validated file and folder manager for Spidey Stage 2."""

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import shutil
from typing import Any, Dict, List, Optional, Tuple


def default_allowed_roots() -> List[Path]:
    home = Path.home()
    candidates = [
        home / 'Desktop',
        home / 'OneDrive' / 'Desktop',
        home / 'Documents',
        home / 'Downloads',
    ]
    roots: List[Path] = []
    for p in candidates:
        if p.exists():
            roots.append(p.resolve())
    if not roots:
        roots.append(home.resolve())
    return roots


PROTECTED_SUBSTRINGS = (
    '\\windows\\',
    '\\program files',
    '\\appdata\\',
    '\\programdata\\',
)


def _send_to_recycle_bin(path: Path) -> bool:
    """Use Windows SHFileOperationW with FOF_ALLOWUNDO for reversible deletion."""
    if not hasattr(ctypes, 'windll'):
        return False
    shell32 = ctypes.windll.shell32

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ('hwnd', wintypes.HWND),
            ('wFunc', wintypes.UINT),
            ('pFrom', wintypes.LPCWSTR),
            ('pTo', wintypes.LPCWSTR),
            ('fFlags', ctypes.c_ushort),
            ('fAnyOperationsAborted', wintypes.BOOL),
            ('hNameMappings', ctypes.c_void_p),
            ('lpszProgressTitle', wintypes.LPCWSTR),
        ]

    FO_DELETE = 3
    FOF_ALLOWUNDO = 0x0040
    FOF_NOCONFIRMATION = 0x0010
    FOF_SILENT = 0x0004
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = str(path) + '\0\0'
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT
    res = shell32.SHFileOperationW(ctypes.byref(op))
    return res == 0 and not op.fAnyOperationsAborted


class FileManager:
    """Performs safe file operations strictly inside configured user directories."""

    def __init__(self, allowed_roots: Optional[List[Path]] = None):
        self.allowed_roots: List[Path] = [Path(r).resolve() for r in (allowed_roots or default_allowed_roots())]

    def set_allowed_roots(self, roots: List[str]) -> None:
        resolved = []
        for r in roots:
            p = Path(os.path.expandvars(r)).expanduser()
            if p.is_dir() and not self._is_protected_system_path(p.resolve()):
                resolved.append(p.resolve())
        if resolved:
            self.allowed_roots = resolved

    def _is_protected_system_path(self, resolved: Path) -> bool:
        s = str(resolved).lower() + '\\'
        return any(prot in s for prot in PROTECTED_SUBSTRINGS)

    def resolve_safe_path(self, raw_path: str, base_dir: Optional[Path] = None) -> Tuple[bool, Optional[Path], str]:
        if not raw_path or '..' in Path(raw_path).parts:
            return False, None, 'Path traversal ("..") is not permitted.'
        candidate = Path(os.path.expandvars(raw_path)).expanduser()
        if not candidate.is_absolute():
            anchor = base_dir if base_dir is not None else self.allowed_roots[0]
            if base_dir is None and candidate.parts:
                for root in self.allowed_roots:
                    if root.name.casefold() == candidate.parts[0].casefold():
                        anchor = root
                        candidate = Path(*candidate.parts[1:])
                        break
            candidate = anchor / candidate
        try:
            resolved = candidate.resolve(strict=False)
        except Exception as exc:
            return False, None, f'Invalid path: {exc}'

        if self._is_protected_system_path(resolved):
            return False, None, 'Access to Windows system or AppData directories is blocked.'

        for root in self.allowed_roots:
            try:
                resolved.relative_to(root)
                return True, resolved, ''
            except ValueError:
                continue
        return False, None, f'Path "{resolved}" is outside allowed directories.'

    def search_files(
        self,
        query: str,
        extension: Optional[str] = None,
        directory: Optional[str] = None,
        latest_only: bool = False,
        limit: int = 20,
    ) -> Tuple[bool, str, Dict[str, Any]]:
        roots = self.allowed_roots
        if directory:
            ok, target_dir, err = self.resolve_safe_path(directory)
            if not ok or not target_dir or not target_dir.is_dir():
                return False, err or 'Directory not found.', {}
            roots = [target_dir]

        q_lower = (query or '').strip().lower()
        ext = (extension or '').strip().lower()
        if ext and not ext.startswith('.'):
            ext = '.' + ext

        matches: List[Tuple[float, Path]] = []
        for root in roots:
            if not root.exists():
                continue
            for dirpath, _dirnames, filenames in os.walk(root):
                dp = Path(dirpath)
                if not self.resolve_safe_path(str(dp))[0]:
                    _dirnames.clear()
                    continue
                if len(dp.parts) - len(root.parts) >= 4:
                    _dirnames.clear()
                else:
                    _dirnames[:] = [d for d in _dirnames if self.resolve_safe_path(str(dp / d))[0]]
                for fn in filenames:
                    if ext and not fn.lower().endswith(ext):
                        continue
                    if q_lower and q_lower not in ('*', 'latest', 'all') and q_lower not in fn.lower():
                        continue
                    fp = dp / fn
                    try:
                        if fp.is_symlink() and not self.resolve_safe_path(str(fp))[0]:
                            continue
                        matches.append((fp.stat().st_mtime, fp))
                    except OSError:
                        continue
                    if len(matches) >= 200:
                        break

        matches.sort(key=lambda x: x[0], reverse=True)
        top = [str(m[1]) for m in matches[: (1 if latest_only else limit)]]
        if not top:
            return True, 'No matching files found in allowed folders.', {'files': []}
        return True, f'Found {len(top)} matching file(s).', {'files': top}

    def list_directory(self, directory: Optional[str] = None) -> Tuple[bool, str, Dict[str, Any]]:
        target = self.allowed_roots[0]
        if directory:
            ok, resolved, err = self.resolve_safe_path(directory)
            if not ok or not resolved:
                return False, err, {}
            target = resolved
        if not target.is_dir():
            return False, f'Directory "{target}" does not exist.', {}
        items = sorted(p.name for p in target.iterdir())[:60]
        return True, f'Listed {len(items)} item(s) in {target}.', {'directory': str(target), 'items': items}

    def open_local_media(self, title: str) -> Tuple[bool, str, Dict[str, Any]]:
        """Match an approved local audio or video file by name, never a URL or command."""
        if not title.isprintable() or any(c in title for c in '/\\:*?<>|"') or title in ('.', '..'):
            return False, 'Give me a filename without a path or URL.', {}
        formats = {'.mp3', '.wav', '.mp4'}
        exact, partial = [], []
        _, _, data = self.search_files(title, limit=200)
        for name in data.get('files', []):
            ok, path, _ = self.resolve_safe_path(name)
            if not ok or not path or path.suffix.lower() not in formats or not path.is_file():
                continue
            if title.casefold() not in path.name.casefold():
                continue
            matches = exact if title.casefold() in (path.stem.casefold(), path.name.casefold()) else partial
            if path not in matches:
                matches.append(path)
        candidates = exact or partial
        if not candidates:
            return False, f'I couldn’t find “{title}” in the allowed folders. Use an MP3, WAV or MP4 file in an allowed folder.', {}
        if len(candidates) != 1:
            return False, 'Several files match. Please give the full filename.', {'files': list(map(str, candidates[:5]))}
        return self.open_file(str(candidates[0]))

    def open_file(self, path: str, folder_only=False) -> Tuple[bool, str, Dict[str, Any]]:
        ok, resolved, err = self.resolve_safe_path(path)
        if not ok or not resolved:
            return False, err, {}
        if not resolved.exists():
            return False, f'File "{resolved}" does not exist.', {}
        if folder_only and not resolved.is_dir():
            return False, 'Choose an existing folder.', {}
        if not resolved.is_dir() and resolved.suffix.lower() not in {
            '.pdf', '.txt', '.md', '.docx', '.xlsx', '.pptx', '.png', '.jpg',
            '.jpeg', '.gif', '.webp', '.mp3', '.mp4', '.wav', '.csv',
        }:
            return False, 'Choose a supported document, image, or media file.', {}
        try:
            os.startfile(str(resolved))  # type: ignore[attr-defined]
            return True, f'Opened {resolved.name}.', {'path': str(resolved)}
        except Exception as exc:
            return False, f'Could not open file: {exc}', {}

    def create_directory(self, name: str, parent: Optional[str] = None) -> Tuple[bool, str, Dict[str, Any]]:
        if '/' in name or '\\' in name or '..' in name:
            return False, 'Invalid folder name.', {}
        base = self.allowed_roots[0]
        if parent:
            ok, resolved_base, err = self.resolve_safe_path(parent)
            if not ok or not resolved_base:
                return False, err, {}
            base = resolved_base
        ok, target, err = self.resolve_safe_path(name, base_dir=base)
        if not ok or not target:
            return False, err, {}
        if target.exists():
            return False, f'Folder "{target}" already exists.', {'path': str(target)}
        target.mkdir(parents=False, exist_ok=False)
        return True, f'Created folder "{target}".', {'path': str(target)}

    def copy_file(self, source: str, destination: str) -> Tuple[bool, str, Dict[str, Any]]:
        ok_s, src, err_s = self.resolve_safe_path(source)
        ok_d, dst, err_d = self.resolve_safe_path(destination)
        if not ok_s or not src:
            return False, err_s, {}
        if not ok_d or not dst:
            return False, err_d, {}
        if not src.is_file():
            return False, f'Source file "{src}" does not exist.', {}
        if dst.is_dir():
            dst = dst / src.name
        if dst.exists():
            return False, f'Destination "{dst}" already exists (overwrite blocked).', {}
        shutil.copy2(str(src), str(dst))
        return True, f'Copied "{src.name}" to "{dst}".', {'source': str(src), 'destination': str(dst)}

    def rename_file(self, source: str, new_name: str) -> Tuple[bool, str, Dict[str, Any]]:
        if '/' in new_name or '\\' in new_name or '..' in new_name:
            return False, 'Invalid target filename.', {}
        ok_s, src, err_s = self.resolve_safe_path(source)
        if not ok_s or not src:
            return False, err_s, {}
        if src in self.allowed_roots:
            return False, 'Cannot change an allowed root folder.', {}
        if not src.exists():
            return False, f'Source "{src}" does not exist.', {}
        dst = src.with_name(new_name)
        ok_d, dst_resolved, err_d = self.resolve_safe_path(str(dst))
        if not ok_d or not dst_resolved:
            return False, err_d, {}
        if dst_resolved.exists():
            return False, f'Target "{dst_resolved}" already exists (overwrite blocked).', {}
        src.rename(dst_resolved)
        return True, f'Renamed "{src.name}" to "{dst_resolved.name}".', {'source': str(src), 'destination': str(dst_resolved)}

    def move_file(self, source: str, destination: str) -> Tuple[bool, str, Dict[str, Any]]:
        ok_s, src, err_s = self.resolve_safe_path(source)
        ok_d, dst, err_d = self.resolve_safe_path(destination)
        if not ok_s or not src:
            return False, err_s, {}
        if not ok_d or not dst:
            return False, err_d, {}
        if src in self.allowed_roots:
            return False, 'Cannot change an allowed root folder.', {}
        if not src.exists():
            return False, f'Source "{src}" does not exist.', {}
        if dst.is_dir():
            dst = dst / src.name
        if dst.exists():
            return False, f'Destination "{dst}" already exists (overwrite blocked).', {}
        shutil.move(str(src), str(dst))
        return True, f'Moved "{src.name}" to "{dst}".', {'source': str(src), 'destination': str(dst)}

    def delete_file(self, path: str) -> Tuple[bool, str, Dict[str, Any]]:
        ok, resolved, err = self.resolve_safe_path(path)
        if not ok or not resolved:
            return False, err, {}
        if resolved in self.allowed_roots:
            return False, 'Cannot change an allowed root folder.', {}
        if not resolved.exists():
            return False, f'Path "{resolved}" does not exist.', {}
        if _send_to_recycle_bin(resolved):
            return True, f'Moved "{resolved.name}" to the Recycle Bin.', {'path': str(resolved), 'recycled': True}
        return False, 'Could not move file to the Recycle Bin.', {'path': str(resolved)}
