"""Vendored from synthet/synth-brand icons/render_icons.py at c36bdc3 (canonical copy there); paths adapted to this skill.

Render a project's Synth-family app icon and favicons from its vector masters.

Generalised from synthet/zed ``script/apply_branding_icons.py`` (the renderer behind the Synth Zed and Warp
icons). A project keeps its masters in one folder:

- ``mark.svg``     1024 master: the family plate plus the project's silver mark (start from <skill-dir>/templates/mark-1024.svg)
- ``mark-32.svg``  optional hand-simplified master used at 24 and 32 px (templates/mark-32.svg); the 24 px frame
                  shows it pixel for pixel with a tighter margin
- ``mark-16.svg``  optional hand-simplified master used at 16 px (templates/mark-16.svg)

Usage::

    uv run --with pillow python <skill-dir>/scripts/render_icons.py --masters <dir> --out <dir> [--tint #RRGGBB] [--expo] [--macos]
    uv run --with pillow python <skill-dir>/scripts/render_icons.py --check <dir>

Outputs in ``--out``: ``png/<size>.png`` for every family size, ``favicon.ico`` (16/32/48, BMP32),
``app.ico`` (16-128 BMP32 + 256 PNG, the layout Windows shortcuts and Inno Setup expect), ``favicon.svg``
(the 32 px master; optional and not linked from pages, because a linked SVG favicon overrides the ICO's
16 px frame), ``apple-touch-icon.png`` (180) and
``icon-192.png`` / ``icon-512.png`` for a web manifest. ``--macos`` adds ``macos/`` with ``app.icns``,
``512.png`` and ``1024.png`` on Apple's smaller tile.

Requires ImageMagick 7 (``magick``) with SVG support. Rasterises at each target size instead of downscaling
from 1024, so small sizes keep their transparent margin.
"""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

from PIL import Image

TOKENS = json.loads((Path(__file__).resolve().parent / "tokens.json").read_text(encoding="utf-8"))
PNG_SIZES = tuple(TOKENS["sizes"]["png"])
FAVICON_ICO_SIZES = tuple(TOKENS["sizes"]["favicon_ico"])
APP_ICO_SIZES = tuple(TOKENS["sizes"]["app_ico"])
MACOS = TOKENS["macos"]
ICNS_SIZES = tuple(MACOS["icns"])
SILVER_FILL = 'fill="url(#silver)"'
FLAT_FILL = f'fill="{TOKENS["glyph"]["flat_silver"]}"'


def source_for(masters: Path, size: int) -> Path:
    """Small sizes use hand-simplified geometry so strokes stay above one pixel."""
    if size <= 16 and (masters / "mark-16.svg").exists():
        return masters / "mark-16.svg"
    if size <= 32 and (masters / "mark-32.svg").exists():
        return masters / "mark-32.svg"
    return masters / "mark.svg"


def frame_24(markup: str) -> str:
    """Show the 32 px master pixel for pixel in a 24 px frame.

    Scaled to 24 px, the 32-unit grid and the plate edge fall between pixels and everything blurs. The master's
    18 px glyph fits a 24 px frame unscaled, so only the view and the plate change. A mark with its own plate is scaled."""
    if markup.count(PLATE_RECT) != 1 or markup.count(VIEW_BOX) != 1:
        return markup
    view, plate = TOKENS["frame_24"]["view"], TOKENS["frame_24"]["plate"]
    markup = markup.replace(VIEW_BOX, f'viewBox="{view[0]} {view[1]} {view[2]} {view[3]}"')
    return markup.replace(PLATE_RECT, f'<rect x="{plate["inset"]}" y="{plate["inset"]}" width="{plate["size"]}" '
                                      f'height="{plate["size"]}" rx="{plate["radius"]}"')


def render_svg(source: Path, size: int, tint: str | None = None) -> Image.Image:
    magick = shutil.which("magick")
    if magick is None:
        raise SystemExit("ImageMagick 7 with SVG support is required (magick)")
    markup = source.read_text(encoding="utf-8")
    if tint:
        markup = markup.replace(SILVER_FILL, f'fill="{tint}"').replace(FLAT_FILL, f'fill="{tint}"')
    if size == 24:
        markup = frame_24(markup)
    markup = markup.replace('width="1024" height="1024"', f'width="{size}" height="{size}"', 1)
    with tempfile.TemporaryDirectory(prefix="synth-icon-") as temporary:
        staged = Path(temporary) / source.name
        staged.write_text(markup, encoding="utf-8")
        result = subprocess.run([magick, "-background", "none", str(staged), "-strip", "png32:-"],
                                check=True, capture_output=True)
    image = Image.open(io.BytesIO(result.stdout)).convert("RGBA")
    if image.size != (size, size):
        raise SystemExit(f"{source} rendered at {image.size}, expected {size}x{size}")
    return image


def check_transparent_surround(image: Image.Image, label: str) -> None:
    """The plate is inset, so every canvas edge must be clear (no black frame on the Windows desktop)."""
    w, h = image.size
    for point in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (0, h // 2), (w // 2, 0), (w - 1, h // 2), (w // 2, h - 1)):
        if image.getpixel(point)[3] != 0:
            raise SystemExit(f"{label} is opaque at {point}; the surround must be clear")


def save_png(path: Path, image: Image.Image) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG", optimize=True)


def read_ico_entries(path: Path) -> dict[tuple[int, int], tuple[bytes, bytes]]:
    data = path.read_bytes()
    reserved, image_type, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or image_type != 1:
        raise SystemExit(f"{path} is not a Windows icon")
    entries = {}
    for index in range(count):
        offset = 6 + index * 16
        width, height = data[offset] or 256, data[offset + 1] or 256
        size, payload_offset = struct.unpack_from("<II", data, offset + 8)
        entries[(width, height)] = (data[offset : offset + 8], data[payload_offset : payload_offset + size])
    return entries


def write_ico_entries(path: Path, entries: list[tuple[bytes, bytes]]) -> None:
    payload_offset = 6 + len(entries) * 16
    directory = bytearray(struct.pack("<HHH", 0, 1, len(entries)))
    payloads = bytearray()
    for metadata, payload in entries:
        directory.extend(metadata)
        directory.extend(struct.pack("<II", len(payload), payload_offset))
        payloads.extend(payload)
        payload_offset += len(payload)
    path.write_bytes(bytes(directory + payloads))


def save_ico(path: Path, frames: dict[int, Image.Image], sizes: tuple[int, ...]) -> None:
    """Frames below 256 px as BMP32 (ImageMagick), the 256 px frame as embedded PNG (Pillow)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    magick = shutil.which("magick")
    if magick is None:
        raise SystemExit("ImageMagick 7 is required to generate Windows icons")
    with tempfile.TemporaryDirectory(prefix="synth-icon-ico-") as temporary:
        tmp = Path(temporary)
        small = [s for s in sizes if s < 256]
        frame_paths = []
        for size in small:
            frame_path = tmp / f"{size}.png"
            save_png(frame_path, frames[size])
            frame_paths.append(str(frame_path))
        bitmap_entries = {}
        if frame_paths:
            bitmap_icon = tmp / "bitmap.ico"
            subprocess.run([magick, *frame_paths, str(bitmap_icon)], check=True)
            bitmap_entries = read_ico_entries(bitmap_icon)
        png_entries = {}
        if 256 in sizes:
            png_icon = tmp / "png.ico"
            frames[256].save(png_icon, format="ICO", sizes=[(256, 256)])
            png_entries = read_ico_entries(png_icon)
        combined = []
        for size in sizes:
            source = png_entries if size == 256 else bitmap_entries
            if (size, size) not in source:
                raise SystemExit(f"ICO generator omitted the {size}x{size} frame")
            combined.append(source[(size, size)])
        write_ico_entries(path, combined)


def check_ico(path: Path, expected_sizes: tuple[int, ...]) -> None:
    with Image.open(path) as icon:
        actual = icon.ico.sizes()
        if actual != {(s, s) for s in expected_sizes}:
            raise SystemExit(f"{path} contains {sorted(actual)}, expected {sorted(expected_sizes)}")
        for size in expected_sizes:
            check_transparent_surround(icon.ico.getimage((size, size)).convert("RGBA"), f"{path} {size}x{size}")
    data = path.read_bytes()
    for index in range(struct.unpack_from("<H", data, 4)[0]):
        offset = 6 + index * 16
        width = data[offset] or 256
        payload_offset = struct.unpack_from("<I", data, offset + 12)[0]
        is_png = data[payload_offset : payload_offset + 8] == b"\x89PNG\r\n\x1a\n"
        if is_png != (width == 256):
            raise SystemExit(f"{path} stores {width}px as {'PNG' if is_png else 'BMP32'}, "
                             f"expected {'PNG' if width == 256 else 'BMP32'}")
        if not is_png:
            header, depth = struct.unpack_from("<I", data, payload_offset)[0], struct.unpack_from("<H", data, payload_offset + 14)[0]
            if header != 40 or depth != 32:
                raise SystemExit(f"{path} stores {width}px as a {header}-byte, {depth}-bit DIB; expected BMP32")


def render(masters: Path, out: Path, tint: str | None) -> list[Path]:
    if not (masters / "mark.svg").exists():
        raise SystemExit(f"{masters / 'mark.svg'} is missing (start from <skill-dir>/templates/mark-1024.svg)")
    frames = {size: render_svg(source_for(masters, size), size, tint) for size in sorted(set(PNG_SIZES) | set(APP_ICO_SIZES))}
    written = []
    for size in PNG_SIZES:
        save_png(out / "png" / f"{size}.png", frames[size])
        written.append(out / "png" / f"{size}.png")
    for name, size in (("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512)):
        save_png(out / name, frames[size])
        written.append(out / name)
    save_ico(out / "favicon.ico", frames, FAVICON_ICO_SIZES)
    save_ico(out / "app.ico", frames, APP_ICO_SIZES)
    svg_source = masters / "mark-32.svg" if (masters / "mark-32.svg").exists() else masters / "mark.svg"
    svg = svg_source.read_text(encoding="utf-8")
    if tint:
        svg = svg.replace(SILVER_FILL, f'fill="{tint}"').replace(FLAT_FILL, f'fill="{tint}"')
    (out / "favicon.svg").write_text(svg, encoding="utf-8")
    written += [out / "favicon.ico", out / "app.ico", out / "favicon.svg"]
    check(out)
    return written


PLATE_RECT = '<rect x="64" y="64" width="896" height="896" rx="184"'
VIEW_BOX = 'viewBox="0 0 1024 1024"'
FULL_BLEED_RECT = '<rect x="0" y="0" width="1024" height="1024" rx="0"'
GLYPH_GROUP = '<g id="glyph"'


def macos_plate(size: int) -> dict:
    """At 32 px and below the plate edge must land on whole pixels to stay sharp."""
    return MACOS["small_plate"] if size <= 32 else MACOS["plate"]


def _variant(source: Path, *, full_bleed: bool = False, glyph_only: bool = False, glyph_fill: str | None = None,
             macos_size: int | None = None) -> Path:
    """Write a variant of a master to a temp file: full-bleed plate (iOS), glyph only (Android adaptive/splash),
    or Apple's icon grid for one macOS size."""
    markup = source.read_text(encoding="utf-8")
    if macos_size:
        if markup.count(PLATE_RECT) != 1 or markup.count(GLYPH_GROUP) != 1:
            raise SystemExit(f"{source} needs one standard plate rect and one glyph group")
        plate = macos_plate(macos_size)
        inset, width = plate["inset"], plate["size"]
        markup = markup.replace(PLATE_RECT, f'<rect x="{inset}" y="{inset}" width="{width}" height="{width}" rx="{plate["radius"]}"')
        if macos_size > 32:
            # The small masters are drawn on whole pixels, so only the larger ones are scaled with the plate.
            scale = width / TOKENS["plate"]["size"]
            shift = TOKENS["canvas"] / 2 * (1 - scale)
            markup = markup.replace(GLYPH_GROUP, f'{GLYPH_GROUP} transform="translate({shift:.3f} {shift:.3f}) scale({scale:.6f})"')
    if full_bleed:
        if PLATE_RECT not in markup:
            raise SystemExit(f"{source} has no standard plate rect")
        markup = markup.replace(PLATE_RECT, FULL_BLEED_RECT, 1)
    if glyph_only:
        start, end = markup.find('<g id="foundation">'), markup.find("</g>", markup.find('<g id="foundation">'))
        if start < 0 or end < 0:
            raise SystemExit(f"{source} has no foundation group")
        markup = markup[:start] + markup[end + len("</g>"):]
    if glyph_fill:
        markup = markup.replace(SILVER_FILL, f'fill="{glyph_fill}"').replace(FLAT_FILL, f'fill="{glyph_fill}"')
    staged = Path(tempfile.mkdtemp(prefix="synth-icon-variant-")) / source.name
    staged.write_text(markup, encoding="utf-8")
    return staged


def render_expo(masters: Path, out: Path) -> list[Path]:
    """Expo assets: opaque full-bleed iOS icon, Android adaptive foreground and monochrome, splash, web favicon."""
    master = masters / "mark.svg"
    expo = out / "expo"
    files = {
        "icon.png": render_svg(_variant(master, full_bleed=True), 1024),
        "adaptive-foreground.png": render_svg(_variant(master, glyph_only=True), 1024),
        "monochrome.png": render_svg(_variant(master, glyph_only=True, glyph_fill="#FFFFFF"), 1024),
        "splash-icon.png": render_svg(master, 1024),
        "favicon.png": render_svg(source_for(masters, 48), 48),
    }
    corner = files["icon.png"].getpixel((0, 0))[3]
    if corner != 255:
        raise SystemExit("expo/icon.png must be opaque for iOS")
    for name in ("adaptive-foreground.png", "monochrome.png", "splash-icon.png", "favicon.png"):
        check_transparent_surround(files[name], f"expo/{name}")
    for name, image in files.items():
        save_png(expo / name, image)
    return [expo / name for name in files]


def render_macos(masters: Path, out: Path, tint: str | None) -> list[Path]:
    """macOS app icon on Apple's grid. No 16 px frame: macOS scales one down, and the family 16 px mark has no
    room on the smaller tile."""
    frames = {size: render_svg(_variant(source_for(masters, size), macos_size=size), size, tint) for size in ICNS_SIZES}
    macos = out / "macos"
    for size in (512, 1024):
        save_png(macos / f"{size}.png", frames[size])
    frames[1024].save(macos / "app.icns", format="ICNS", append_images=[frames[s] for s in ICNS_SIZES if s != 1024])
    check_macos(macos)
    return [macos / "512.png", macos / "1024.png", macos / "app.icns"]


def check_macos_tile(image: Image.Image, label: str) -> None:
    """Fail on the family tile: it is 7 points wider, which is what made the icons look large in the Dock."""
    check_transparent_surround(image, label)
    size = image.width
    box = image.getchannel("A").point(lambda a: 255 if a >= 128 else 0).getbbox()
    expected = macos_plate(size)["size"] / TOKENS["canvas"] * size
    if box is None or abs(box[2] - box[0] - expected) > 1 or abs(box[3] - box[1] - expected) > 1:
        raise SystemExit(f"{label} has tile bounds {box}, expected a tile about {expected:.0f}px wide")


def check_macos(macos: Path) -> None:
    for size in (512, 1024):
        with Image.open(macos / f"{size}.png") as image:
            if image.size != (size, size):
                raise SystemExit(f"macos/{size}.png is {image.size}")
            check_macos_tile(image.convert("RGBA"), f"macos/{size}.png")
    with Image.open(macos / "app.icns") as icon:
        frames = [icon.icns.getimage(size).convert("RGBA") for size in icon.icns.itersizes()]
    if {frame.width for frame in frames} != set(ICNS_SIZES):
        raise SystemExit(f"macos/app.icns contains {sorted({f.width for f in frames})}, expected {sorted(ICNS_SIZES)}")
    for frame in frames:
        check_macos_tile(frame, f"macos/app.icns {frame.width}px")


def check(out: Path) -> None:
    for size in PNG_SIZES:
        with Image.open(out / "png" / f"{size}.png") as image:
            if image.size != (size, size):
                raise SystemExit(f"png/{size}.png is {image.size}")
            check_transparent_surround(image.convert("RGBA"), f"png/{size}.png")
    check_ico(out / "favicon.ico", FAVICON_ICO_SIZES)
    check_ico(out / "app.ico", APP_ICO_SIZES)
    if (out / "macos").exists():
        check_macos(out / "macos")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Render Synth-family app icons and favicons from vector masters.")
    p.add_argument("--masters", type=Path, help="folder with mark.svg [mark-32.svg] [mark-16.svg]")
    p.add_argument("--out", type=Path, help="output folder")
    p.add_argument("--tint", help="optional glyph tint (#RRGGBB), e.g. a release channel")
    p.add_argument("--check", type=Path, metavar="OUT", help="only verify an existing output folder")
    p.add_argument("--expo", action="store_true", help="also write expo/ (iOS icon, Android adaptive, splash, web favicon)")
    p.add_argument("--macos", action="store_true", help="also write macos/ (app.icns, 512 and 1024 px on Apple's 824 px tile)")
    a = p.parse_args(argv)
    if a.check:
        check(a.check)
        print(f"Verified icons under {a.check}")
        return 0
    if not (a.masters and a.out):
        p.error("--masters and --out are required unless --check is given")
    written = render(a.masters, a.out, a.tint)
    if a.expo:
        written += render_expo(a.masters, a.out)
    if a.macos:
        written += render_macos(a.masters, a.out, a.tint)
    print(f"Rendered and verified {len(written)} files under {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
