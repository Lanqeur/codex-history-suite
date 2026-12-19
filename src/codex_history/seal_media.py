"""Content-addressed previews. Never follow paths unless explicitly allowlisted."""

from __future__ import annotations

import base64
import binascii
import io
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from .artifact_capture import candidate_paths, local_path
from .util import atomic_write_bytes, sha256_bytes

DATA = re.compile(
    rb"data:(image/(?:png|jpe?g|webp|gif|bmp)|video/(?:webm|mp4|quicktime));base64,([A-Za-z0-9+/]{12,}={0,2})(?=[^A-Za-z0-9+/=]|$)",
    re.I,
)
IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
VIDEOS = {".mp4", ".mov", ".webm", ".mkv"}
OFFICE = {".docx", ".pptx", ".xlsx"}
ALLOWED = IMAGES | VIDEOS | OFFICE | {".pdf", ".txt", ".md", ".csv", ".zip"}
MIB = 1024**2


def video(data):
    exe = shutil.which("ffmpeg")
    if not exe:
        from imageio_ffmpeg import get_ffmpeg_exe

        exe = get_ffmpeg_exe()
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "input"
        out = Path(td) / "output.webm"
        src.write_bytes(data)
        subprocess.run(
            [
                exe,
                "-nostdin",
                "-loglevel",
                "error",
                "-protocol_whitelist",
                "file",
                "-format_whitelist",
                "mov,matroska,webm",
                "-i",
                str(src),
                "-threads",
                "2",
                "-vf",
                "scale=w='min(960,iw)':h=-2",
                "-c:v",
                "libvpx-vp9",
                "-crf",
                "39",
                "-b:v",
                "0",
                "-c:a",
                "libopus",
                "-b:a",
                "48k",
                str(out),
            ],
            check=True,
            capture_output=True,
            timeout=600,
        )
        return out.read_bytes()


class Media:
    def __init__(self, folder, mode, roots=(), originals=False, max_mb=64):
        self.folder = folder
        folder.mkdir(exist_ok=True)
        self.mode = mode
        self.roots = roots
        self.originals = originals or mode == "lossless"
        self.limit = max_mb * MIB
        self.entries = {}
        self.paths = {}
        self.problems = []
        self.invalid_fragments = 0
        self.replacements = 0
        self.seen_paths = set()
        self.seen_inline = {}

    def put(self, data, suffix):
        key = sha256_bytes(data)
        dest = self.folder / (key + suffix)
        if not dest.exists():
            atomic_write_bytes(dest, data)
        return key + suffix

    def picture(self, data):
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(data)) as im:
            if im.width * im.height > 50_000_000:
                raise ValueError("Image pixel limit")
            if getattr(im, "is_animated", False):
                raise ValueError("Animation requires original")
            side, q = (960, 39) if self.mode == "aggressive" else (1600, 74)
            im.thumbnail((side, side), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            ImageOps.exif_transpose(im).save(buf, format="WEBP", quality=q, method=3)
        return [self.put(buf.getvalue(), ".webp")[:-5], im.width, im.height]

    def documents(self, key, data, ext):
        if ext == ".pdf":
            import pymupdf
            from PIL import Image

            with pymupdf.open(stream=data, filetype="pdf") as doc:
                if doc.needs_pass or not len(doc):
                    raise ValueError("PDF is not readable")
                for page in doc:
                    factor = (960 if self.mode == "aggressive" else 1500) / max(
                        page.rect.width, page.rect.height
                    )
                    pix = page.get_pixmap(
                        matrix=pymupdf.Matrix(factor, factor), alpha=False
                    )
                    with Image.frombytes(
                        "RGB", (pix.width, pix.height), pix.samples
                    ) as im:
                        buf = io.BytesIO()
                        im.save(
                            buf, "WEBP", quality=39 if self.mode == "aggressive" else 74
                        )
                    yield dict(
                        id=key,
                        page=page.number + 1,
                        text=page.get_text(),
                        image=[
                            self.put(buf.getvalue(), ".webp")[:-5],
                            pix.width,
                            pix.height,
                        ],
                    )
        elif ext in OFFICE or ext == ".zip":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if sum(i.file_size for i in z.infolist()) > self.limit * 5:
                    raise ValueError("Expanded document too large")
                if ext == ".zip":
                    yield dict(id=key, text="\n".join(z.namelist()))
                    return
                for name in z.namelist():
                    if "/media/" in name and Path(name).suffix.lower() in IMAGES:
                        yield dict(
                            id=key, member=name, image=self.picture(z.read(name))
                        )
                    if re.fullmatch(
                        r"word/(document|header\d*|footer\d*|footnotes)\.xml|ppt/(slides/slide|notesSlides/notesSlide)\d+\.xml|xl/(sharedStrings|worksheets/sheet\d+)\.xml",
                        name,
                    ):
                        xml = z.read(name)
                        if len(xml) > 32 * MIB:
                            raise ValueError("Office XML too large")
                        root = ET.fromstring(xml)
                        text = (
                            xml.decode("utf8")
                            if name.startswith("xl/")
                            else "\n".join(
                                "".join(
                                    t.text or ""
                                    for t in p.iter()
                                    if t.tag.endswith("}t")
                                )
                                for p in root.iter()
                                if p.tag.endswith("}p")
                            )
                        )
                        yield dict(id=key, member=name, text=text)
        else:
            yield dict(id=key, text=data.decode("utf8", errors="replace"))

    def capture(self, data, ext, *, inline=False):
        key = sha256_bytes(data)
        if key in self.entries:
            return key
        if len(data) > self.limit:
            raise ValueError("Attachment too large")
        items = []
        try:
            if ext in IMAGES:
                items = [dict(id=key, image=self.picture(data))]
            elif ext in VIDEOS:
                if self.mode != "lossless":
                    items = [dict(id=key, video=self.put(video(data), ".webm"))]
            else:
                items = list(self.documents(key, data, ext))
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.SubprocessError,
            zipfile.BadZipFile,
            ET.ParseError,
            ImportError,
        ) as e:
            self.problems.append([key, type(e).__name__])
            if inline and not self.originals:
                return None
        if (self.originals and not (inline and self.mode == "lossless")) or not items:
            if not items:
                items = [dict(id=key)]
            items[0]["original"] = self.put(data, ".original")
            items[0]["extension"] = ext
        self.entries[key] = items
        return key

    def externalize(self, line):
        def replace(m):
            encoded = m[2]
            ident = sha256_bytes(encoded)
            if ident not in self.seen_inline:
                try:
                    data = base64.b64decode(encoded, validate=True)
                except binascii.Error:
                    self.invalid_fragments += 1
                    return m[0]
                ext = "." + m[1].decode().lower().split("/")[1]
                try:
                    key = self.capture(
                        data, ".mov" if ext == ".quicktime" else ext, inline=True
                    )
                except ValueError:
                    key = None
                    self.problems.append([ident, "size_limit"])
                self.seen_inline[ident] = key
            key = self.seen_inline[ident]
            if not key or self.mode == "lossless":
                return m[0]
            self.replacements += 1
            return b"codex-history-artifact://sha256/" + key.encode()

        return DATA.sub(replace, line) if b";base64," in line else line

    def references(self, text):
        if not self.roots:
            return
        for name in candidate_paths(text):
            if name in self.seen_paths:
                continue
            self.seen_paths.add(name)
            f = local_path(name)
            ext = f.suffix.lower()
            if (
                ext not in ALLOWED
                or not f.is_absolute()
                or str(f).startswith(("\\\\", "//"))
            ):
                continue
            if not any(f.is_relative_to(r) for r in self.roots):
                continue
            try:
                actual = f.resolve(strict=True)
                if (
                    not any(actual.is_relative_to(r) for r in self.roots)
                    or not actual.is_file()
                ):
                    continue
                if actual.suffix.lower() != ext or any(
                    x.lower() in {".git", ".codex", ".ssh"} for x in actual.parts
                ):
                    continue
                if actual.stat().st_size > self.limit:
                    raise ValueError("size_limit")
                self.paths[name] = self.capture(actual.read_bytes(), ext)
            except (OSError, ValueError) as e:
                self.problems.append([sha256_bytes(name.encode()), type(e).__name__])


def extract_blob(root, key, output, kind):
    if not re.fullmatch(r"[a-f0-9]{64}", key):
        raise ValueError("Expected a full SHA-256")
    name = key + (".original" if kind == "original" else ".webm")
    with zipfile.ZipFile(root / "images.zip") as z:
        if name not in z.namelist():
            raise ValueError("No such retained media blob")
        data = z.read(name)
    if sha256_bytes(data) != key:
        raise ValueError("Media digest mismatch")
    with output.open("xb") as f:
        f.write(data)
    return {"output": str(output), "bytes": len(data), "sha256": key}
