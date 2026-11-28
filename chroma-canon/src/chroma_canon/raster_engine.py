"""Universal Standards-Governed Raster & Vector Image Engine.

Opens, reads, inspects, creates, edits, and translates across all registered image
standards (SVG, PNG, JPEG, WebP, AVIF, GIF, TIFF, BMP, ICO, PDF, PPM, TGA), including
fast in-memory SVG rasterization via `resvg-py` and raster-to-SVG vector tracing.
"""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any

import resvg_py
from PIL import ExifTags, Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from chroma_canon.standards import (
    FORMAT_STANDARDS_REGISTRY,
    get_standard_spec,
    validate_against_standard,
)
from chroma_canon.svg_engine import analyze_svg, create_svg, load_svg_string


def render_svg_to_png_bytes(
    svg_source: str | Path,
    *,
    width: int | None = None,
    height: int | None = None,
    zoom: float = 1.0,
    background: str | None = None,
) -> bytes:
    """Rasterize an SVG string or file to PNG bytes in memory using Rust `resvg-py`."""
    svg_text = load_svg_string(svg_source)
    kwargs: dict[str, Any] = {"svg_string": svg_text}
    if width is not None:
        kwargs["width"] = int(width)
    if height is not None:
        kwargs["height"] = int(height)
    if zoom != 1.0 and width is None and height is None:
        kwargs["zoom"] = max(1, int(round(zoom)))
    if background is not None:
        kwargs["background"] = background
    raw = resvg_py.svg_to_bytes(**kwargs)
    return bytes(raw)


def open_any_image_as_pil(
    source: str | Path | bytes,
    *,
    svg_width: int | None = None,
    svg_height: int | None = None,
) -> tuple[Image.Image, str]:
    """Open any supported raster or SVG image into a Pillow Image object and return `(image, format_id)`."""
    if isinstance(source, bytes):
        report = validate_against_standard(source)
        fmt_id = report.format_id
        if fmt_id == "SVG":
            png_bytes = render_svg_to_png_bytes(
                source.decode("utf-8"), width=svg_width, height=svg_height
            )
            return Image.open(io.BytesIO(png_bytes)), "SVG"
        return Image.open(io.BytesIO(source)), fmt_id

    if isinstance(source, str) and source.lstrip().startswith("<"):
        png_bytes = render_svg_to_png_bytes(source, width=svg_width, height=svg_height)
        return Image.open(io.BytesIO(png_bytes)), "SVG"

    path = Path(source)
    report = validate_against_standard(path)
    fmt_id = report.format_id
    if fmt_id == "SVG" or path.suffix.lower() in (".svg", ".svgz"):
        png_bytes = render_svg_to_png_bytes(path, width=svg_width, height=svg_height)
        return Image.open(io.BytesIO(png_bytes)), "SVG"

    img = Image.open(path)
    return img, (fmt_id if fmt_id != "UNKNOWN" else (img.format or "PNG").upper())


def inspect_image(source: str | Path) -> dict[str, Any]:
    """Read and inspect any image file against its governing standard, returning structure, metadata, and palette."""
    path = Path(source)
    data = path.read_bytes()
    std_report = validate_against_standard(data, filename_hint=path.name)
    fmt_id = std_report.format_id
    spec = FORMAT_STANDARDS_REGISTRY.get(fmt_id)

    result: dict[str, Any] = {
        "path": str(path.resolve()),
        "filename": path.name,
        "format_id": fmt_id,
        "standard": spec.to_dict() if spec else None,
        "standard_validation": std_report.model_dump(),
    }

    if fmt_id == "SVG":
        svg_report = analyze_svg(path)
        result["svg_analysis"] = svg_report.model_dump()
        img, _ = open_any_image_as_pil(path)
        result["rendered_dimensions"] = {"width": img.width, "height": img.height, "mode": img.mode}
        return result

    with Image.open(io.BytesIO(data)) as img:
        exif_dict: dict[str, Any] = {}
        try:
            raw_exif = img.getexif()
            for tag_id, value in raw_exif.items():
                tag_name = ExifTags.TAGS.get(tag_id, f"Tag_{tag_id}")
                exif_dict[str(tag_name)] = (
                    value.hex() if isinstance(value, (bytes, bytearray)) else str(value)
                )
        except Exception:  # noqa: BLE001
            pass

        text_meta = {
            str(k): (v if isinstance(v, (str, int, float, bool)) else f"<{type(v).__name__}:{len(v) if hasattr(v, '__len__') else ''}>")
            for k, v in img.info.items()
            if k not in ("exif", "icc_profile", "photoshop")
        }

        # Extract dominant color swatches (top 6 colors)
        preview = img.convert("RGBA")
        preview.thumbnail((128, 128))
        quantized = preview.convert("RGB").quantize(colors=6)
        palette_raw = quantized.getpalette() or []
        color_counts = sorted(quantized.getcolors() or [], reverse=True)
        dominant_colors: list[str] = []
        for _count, idx in color_counts[:6]:
            base = idx * 3
            if base + 2 < len(palette_raw):
                r, g, b = palette_raw[base], palette_raw[base + 1], palette_raw[base + 2]
                dominant_colors.append(f"#{r:02X}{g:02X}{b:02X}")

        result["image_properties"] = {
            "width": img.width,
            "height": img.height,
            "aspect_ratio": round(img.width / img.height, 4) if img.height else 0.0,
            "color_mode": img.mode,
            "has_alpha": "A" in img.mode or "transparency" in img.info,
            "is_animated": bool(getattr(img, "is_animated", False)),
            "n_frames": int(getattr(img, "n_frames", 1)),
            "dpi": tuple(round(float(x), 2) for x in img.info["dpi"]) if "dpi" in img.info else None,
            "has_icc_profile": "icc_profile" in img.info and bool(img.info["icc_profile"]),
            "icc_profile_bytes": len(img.info.get("icc_profile") or b""),
            "exif_cipa_dc008": exif_dict,
            "container_info": text_meta,
            "dominant_colors": dominant_colors,
        }
    return result


def create_image(
    output_path: str | Path,
    *,
    width: int = 512,
    height: int = 512,
    background: str = "#18181B",
    pattern: str = "solid",  # "solid" | "checkerboard" | "linear_gradient" | "grid" | "test_card"
    secondary_color: str = "#27272A",
    color_mode: str = "RGBA",
    title: str | None = None,
) -> dict[str, Any]:
    """Create a standards-compliant raster or SVG image in any supported file format."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    spec = get_standard_spec(out.suffix)
    fmt_id = spec.format_id if spec else "PNG"

    if fmt_id == "SVG":
        svg_xml = create_svg(
            width=width,
            height=height,
            background=background,
            title=title or out.stem,
            output_path=out,
        )
        validation = validate_against_standard(out)
        return {
            "path": str(out.resolve()),
            "format_id": "SVG",
            "width": width,
            "height": height,
            "byte_length": len(svg_xml.encode("utf-8")),
            "valid": validation.valid,
        }

    img = Image.new("RGBA", (width, height), background)
    draw = ImageDraw.Draw(img)

    if pattern == "checkerboard":
        cell = max(8, min(width, height) // 16)
        for y in range(0, height, cell):
            for x in range(0, width, cell):
                if ((x // cell) + (y // cell)) % 2 == 1:
                    draw.rectangle([x, y, x + cell - 1, y + cell - 1], fill=secondary_color)
    elif pattern == "linear_gradient":
        c1 = Image.new("RGBA", (1, 1), background).getpixel((0, 0))
        c2 = Image.new("RGBA", (1, 1), secondary_color).getpixel((0, 0))
        for y in range(height):
            t = y / max(1, height - 1)
            r = int(c1[0] * (1 - t) + c2[0] * t)
            g = int(c1[1] * (1 - t) + c2[1] * t)
            b = int(c1[2] * (1 - t) + c2[2] * t)
            a = int(c1[3] * (1 - t) + c2[3] * t)
            draw.line([(0, y), (width, y)], fill=(r, g, b, a))
    elif pattern == "grid":
        step = max(16, min(width, height) // 8)
        for x in range(0, width, step):
            draw.line([(x, 0), (x, height)], fill=secondary_color, width=1)
        for y in range(0, height, step):
            draw.line([(0, y), (width, y)], fill=secondary_color, width=1)
    elif pattern == "test_card":
        bars = ("#EF4444", "#F59E0B", "#10B981", "#06B6D4", "#3B82F6", "#8B5CF6", "#EC4899", "#F4F4F5")
        bw = max(1, width // len(bars))
        for i, col in enumerate(bars):
            draw.rectangle([i * bw, 0, (i + 1) * bw, height // 2], fill=col)
        draw.ellipse(
            [width // 4, height // 4, 3 * width // 4, 3 * height // 4],
            outline="#FFFFFF",
            width=3,
        )

    if color_mode and color_mode != img.mode:
        img = _adapt_color_mode(img, fmt_id, requested_mode=color_mode)
    else:
        img = _adapt_color_mode(img, fmt_id)

    _save_pil_standard(img, out, fmt_id)
    validation = validate_against_standard(out)
    return {
        "path": str(out.resolve()),
        "format_id": fmt_id,
        "width": img.width,
        "height": img.height,
        "color_mode": img.mode,
        "byte_length": out.stat().st_size,
        "valid": validation.valid,
    }


def edit_image(
    source_path: str | Path,
    output_path: str | Path | None = None,
    *,
    operations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Execute a deterministic sequence of standards-compliant image edits on any raster or SVG image.

    Supported operations:
    - `{"op": "resize", "width": 256, "height": 256, "keep_aspect": false}`
    - `{"op": "crop", "left": 0, "top": 0, "right": 100, "bottom": 100}`
    - `{"op": "pad", "padding": 16, "fill": "#000000"}`
    - `{"op": "rotate", "degrees": 90, "expand": true}`
    - `{"op": "flip", "direction": "horizontal" | "vertical"}`
    - `{"op": "adjust", "brightness": 1.1, "contrast": 1.2, "saturation": 1.0, "sharpness": 1.0}`
    - `{"op": "filter", "name": "blur" | "sharpen" | "contour" | "edge_enhance" | "grayscale" | "invert"}`
    - `{"op": "annotate", "shape": "rect" | "circle" | "line" | "text", ...}`
    - `{"op": "strip_metadata"}`
    """
    src = Path(source_path)
    out = Path(output_path) if output_path else src
    img, src_fmt = open_any_image_as_pil(src)
    img = img.convert("RGBA")
    strip_meta = False

    for step in operations:
        op = str(step.get("op", "")).strip().lower()
        if op == "resize":
            w = int(step.get("width", img.width))
            h = int(step.get("height", img.height))
            if step.get("keep_aspect"):
                img = ImageOps.contain(img, (w, h), method=Image.Resampling.LANCZOS)
            else:
                img = img.resize((w, h), resample=Image.Resampling.LANCZOS)
        elif op == "crop":
            box = (
                int(step.get("left", 0)),
                int(step.get("top", 0)),
                int(step.get("right", img.width)),
                int(step.get("bottom", img.height)),
            )
            img = img.crop(box)
        elif op == "pad":
            pad = int(step.get("padding", 16))
            fill = step.get("fill", "#00000000")
            img = ImageOps.expand(img, border=pad, fill=fill)
        elif op == "rotate":
            deg = float(step.get("degrees", 90.0))
            expand = bool(step.get("expand", True))
            img = img.rotate(deg, resample=Image.Resampling.BICUBIC, expand=expand)
        elif op == "flip":
            direction = str(step.get("direction", "horizontal")).lower()
            img = ImageOps.mirror(img) if direction == "horizontal" else ImageOps.flip(img)
        elif op == "adjust":
            if "brightness" in step:
                img = ImageEnhance.Brightness(img).enhance(float(step["brightness"]))
            if "contrast" in step:
                img = ImageEnhance.Contrast(img).enhance(float(step["contrast"]))
            if "saturation" in step:
                img = ImageEnhance.Color(img).enhance(float(step["saturation"]))
            if "sharpness" in step:
                img = ImageEnhance.Sharpness(img).enhance(float(step["sharpness"]))
        elif op == "filter":
            fname = str(step.get("name", "sharpen")).lower()
            if fname == "blur":
                radius = float(step.get("radius", 2.0))
                img = img.filter(ImageFilter.GaussianBlur(radius=radius))
            elif fname == "sharpen":
                img = img.filter(ImageFilter.SHARPEN)
            elif fname == "contour":
                img = img.filter(ImageFilter.CONTOUR)
            elif fname == "edge_enhance":
                img = img.filter(ImageFilter.EDGE_ENHANCE)
            elif fname == "grayscale":
                alpha = img.getchannel("A")
                gray = ImageOps.grayscale(img.convert("RGB"))
                img = Image.merge("RGBA", (gray, gray, gray, alpha))
            elif fname == "invert":
                r, g, b, a = img.split()
                rgb_inv = ImageOps.invert(Image.merge("RGB", (r, g, b)))
                ir, ig, ib = rgb_inv.split()
                img = Image.merge("RGBA", (ir, ig, ib, a))
        elif op == "annotate":
            draw = ImageDraw.Draw(img)
            shape = str(step.get("shape", "rect")).lower()
            outline = step.get("stroke", "#06B6D4")
            fill = step.get("fill")
            stroke_w = int(step.get("stroke_width", 2))
            if shape == "rect":
                x, y = int(step.get("x", 0)), int(step.get("y", 0))
                w, h = int(step.get("width", 50)), int(step.get("height", 50))
                draw.rectangle([x, y, x + w, y + h], fill=fill, outline=outline, width=stroke_w)
            elif shape == "circle":
                cx, cy, r = int(step.get("cx", 50)), int(step.get("cy", 50)), int(step.get("r", 25))
                draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill, outline=outline, width=stroke_w)
            elif shape == "line":
                x1, y1 = int(step.get("x1", 0)), int(step.get("y1", 0))
                x2, y2 = int(step.get("x2", 50)), int(step.get("y2", 50))
                draw.line([(x1, y1), (x2, y2)], fill=outline, width=stroke_w)
            elif shape == "text":
                x, y = int(step.get("x", 10)), int(step.get("y", 10))
                text = str(step.get("text", ""))
                draw.text((x, y), text, fill=fill or outline or "#FFFFFF")
        elif op == "strip_metadata":
            strip_meta = True
        else:
            raise ValueError(f"Unsupported image edit operation: {op!r}")

    target_spec = get_standard_spec(out.suffix)
    target_fmt = target_spec.format_id if target_spec else (src_fmt if src_fmt != "SVG" else "PNG")
    if target_fmt == "SVG":
        svg_xml = trace_raster_to_svg(img, mode="auto", output_path=out)
        validation = validate_against_standard(out)
        return {
            "path": str(out.resolve()),
            "format_id": "SVG",
            "width": img.width,
            "height": img.height,
            "byte_length": len(svg_xml.encode("utf-8")),
            "valid": validation.valid,
        }

    if strip_meta:
        img = Image.frombytes(img.mode, img.size, img.tobytes())

    adapted = _adapt_color_mode(img, target_fmt)
    _save_pil_standard(adapted, out, target_fmt)
    validation = validate_against_standard(out)
    return {
        "path": str(out.resolve()),
        "format_id": target_fmt,
        "width": adapted.width,
        "height": adapted.height,
        "color_mode": adapted.mode,
        "byte_length": out.stat().st_size,
        "valid": validation.valid,
    }


def convert_image(
    source: str | Path,
    output_path: str | Path,
    *,
    width: int | None = None,
    height: int | None = None,
    quality: int = 92,
    background: str = "#FFFFFF",
    svg_trace_mode: str = "vector",  # "vector" | "embed"
    ico_sizes: list[int] | None = None,
) -> dict[str, Any]:
    """Translate and convert between any supported vector, raster, icon, or document format."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    target_spec = get_standard_spec(out.suffix)
    if target_spec is None:
        raise ValueError(
            f"Unsupported target format extension '{out.suffix}'. "
            f"Supported: {', '.join(sorted(FORMAT_STANDARDS_REGISTRY))}."
        )
    target_fmt = target_spec.format_id

    img, src_fmt = open_any_image_as_pil(source, svg_width=width, svg_height=height)
    if (width is not None or height is not None) and src_fmt != "SVG":
        target_w = width or int(round(img.width * (height / img.height)))  # type: ignore[operator]
        target_h = height or int(round(img.height * (width / img.width)))  # type: ignore[operator]
        img = img.resize((target_w, target_h), resample=Image.Resampling.LANCZOS)

    if target_fmt == "SVG":
        svg_xml = trace_raster_to_svg(img, mode=svg_trace_mode, output_path=out)
        validation = validate_against_standard(out)
        return {
            "source_format": src_fmt,
            "target_format": "SVG",
            "output_path": str(out.resolve()),
            "width": img.width,
            "height": img.height,
            "byte_length": len(svg_xml.encode("utf-8")),
            "valid": validation.valid,
            "standard": target_spec.to_dict(),
        }

    adapted = _adapt_color_mode(img, target_fmt, background=background)
    _save_pil_standard(adapted, out, target_fmt, quality=quality, ico_sizes=ico_sizes)
    validation = validate_against_standard(out)
    return {
        "source_format": src_fmt,
        "target_format": target_fmt,
        "output_path": str(out.resolve()),
        "width": adapted.width,
        "height": adapted.height,
        "color_mode": adapted.mode,
        "byte_length": out.stat().st_size,
        "valid": validation.valid,
        "standard": target_spec.to_dict(),
    }


def trace_raster_to_svg(
    image: Image.Image | str | Path,
    *,
    mode: str = "vector",  # "vector" | "embed" | "auto"
    max_colors: int = 16,
    max_vector_dim: int = 96,
    output_path: str | Path | None = None,
) -> str:
    """Convert a raster image into a W3C SVG 2 document via run-length vector tracing or base64 <image> embedding."""
    if not isinstance(image, Image.Image):
        img, _ = open_any_image_as_pil(image)
    else:
        img = image

    orig_w, orig_h = img.width, img.height
    if mode == "embed":
        buf = io.BytesIO()
        img.convert("RGBA").save(buf, format="PNG", optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return create_svg(
            width=orig_w,
            height=orig_h,
            title="Embedded Raster Image",
            elements=[
                {
                    "tag": "image",
                    "id": "raster-layer",
                    "x": 0,
                    "y": 0,
                    "width": orig_w,
                    "height": orig_h,
                    "href": f"data:image/png;base64,{b64}",
                }
            ],
            output_path=output_path,
        )

    # True vector quantization & horizontal scanline run-length path compression
    work = img.convert("RGBA")
    if max(work.width, work.height) > max_vector_dim:
        work = ImageOps.contain(work, (max_vector_dim, max_vector_dim), method=Image.Resampling.NEAREST)

    w, h = work.width, work.height
    alpha_band = work.getchannel("A")
    rgb_quant = work.convert("RGB").quantize(colors=max_colors)
    rgb_back = rgb_quant.convert("RGB")
    quant_rgba = Image.merge("RGBA", (*rgb_back.split(), alpha_band))
    pixels = quant_rgba.load()

    # Group contiguous horizontal runs by hex color into compact SVG <path> elements
    color_runs: dict[str, list[tuple[int, int, int]]] = {}
    for y in range(h):
        x = 0
        while x < w:
            r, g, b, a = pixels[x, y]  # type: ignore[index]
            if a < 16:
                x += 1
                continue
            hex_col = f"#{r:02X}{g:02X}{b:02X}"
            run_start = x
            while x < w:
                nr, ng, nb, na = pixels[x, y]  # type: ignore[index]
                if na < 16 or f"#{nr:02X}{ng:02X}{nb:02X}" != hex_col:
                    break
                x += 1
            color_runs.setdefault(hex_col, []).append((run_start, y, x - run_start))

    elements: list[dict[str, Any]] = []
    for idx, (hex_col, runs) in enumerate(color_runs.items()):
        subpaths = [f"M{rx} {ry}h{rw}v1h-{rw}Z" for rx, ry, rw in runs]
        elements.append(
            {
                "tag": "path",
                "id": f"color-layer-{idx + 1}",
                "fill": hex_col,
                "shape-rendering": "crispEdges",
                "d": "".join(subpaths),
            }
        )

    return create_svg(
        width=orig_w,
        height=orig_h,
        viewbox=f"0 0 {w} {h}",
        title="Vectorized Raster Graphic",
        desc=f"Vectorized into {len(elements)} color layers ({w}x{h} grid)",
        elements=elements,
        output_path=output_path,
    )


def _adapt_color_mode(
    img: Image.Image,
    target_fmt: str,
    *,
    background: str = "#FFFFFF",
    requested_mode: str | None = None,
) -> Image.Image:
    """Adapt Pillow Image color mode to satisfy the target format's governing specification."""
    spec = FORMAT_STANDARDS_REGISTRY.get(target_fmt)
    allowed = set(spec.supported_color_modes) if spec else {"RGB", "RGBA"}

    if requested_mode and requested_mode in allowed:
        if requested_mode == "RGB" and img.mode == "RGBA":
            bg = Image.new("RGBA", img.size, background)
            return Image.alpha_composite(bg, img).convert("RGB")
        return img.convert(requested_mode)

    if not (spec and spec.supports_alpha) and img.mode in ("RGBA", "LA", "PA"):
        bg = Image.new("RGBA", img.size, background)
        composited = Image.alpha_composite(bg, img.convert("RGBA"))
        return composited.convert("RGB" if "RGB" in allowed else "L")

    if img.mode not in allowed:
        if "RGBA" in allowed:
            return img.convert("RGBA")
        if "RGB" in allowed:
            return img.convert("RGB")
        if "P" in allowed:
            return img.convert("P")
    return img


def _save_pil_standard(
    img: Image.Image,
    output_path: Path,
    target_fmt: str,
    *,
    quality: int = 92,
    ico_sizes: list[int] | None = None,
) -> None:
    """Write a Pillow Image to disk using format-specific options aligned with the governing spec."""
    pil_fmt = target_fmt
    save_kwargs: dict[str, Any] = {}

    if target_fmt == "PNG":
        save_kwargs["optimize"] = True
    elif target_fmt == "JPEG":
        save_kwargs["quality"] = quality
        save_kwargs["optimize"] = True
    elif target_fmt == "WEBP":
        save_kwargs["quality"] = quality
    elif target_fmt == "AVIF":
        save_kwargs["quality"] = quality
    elif target_fmt == "TIFF":
        save_kwargs["compression"] = "tiff_deflate"
    elif target_fmt == "ICO":
        sizes = ico_sizes or [16, 32, 48, 64, 128, 256]
        valid_sizes = [(s, s) for s in sizes if s <= max(img.width, img.height, 256)]
        save_kwargs["sizes"] = valid_sizes or [(32, 32)]
    elif target_fmt == "PDF":
        save_kwargs["resolution"] = 150.0

    img.save(output_path, format=pil_fmt, **save_kwargs)
