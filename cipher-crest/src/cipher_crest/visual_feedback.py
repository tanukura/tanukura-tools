"""Visual feedback renderer for Cipher Crest.

Renders a Cryptographic Envelope & SBOM Security Audit Card PNG using Pillow
(showing pass/fail shield status, RFC/ISO standard compliance badges,
algorithm/fingerprint summary, and color-coded security findings).
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont


def _extract_metrics_from_report(report_data: dict[str, Any]) -> list[tuple[str, str]]:
    """Build 4 key-value telemetry pills from any Cipher Crest inspection or audit dictionary."""
    std_id = str(report_data.get("standard_id", "CRYPTO_ENVELOPE"))
    metrics: list[tuple[str, str]] = [("STANDARD", std_id)]

    if std_id == "JOSE_JWT":
        metrics.append(("ALGORITHM", str(report_data.get("algorithm") or "NONE")))
        sig_ver = report_data.get("signature_verified")
        sig_str = "VERIFIED" if sig_ver is True else ("FAILED" if sig_ver is False else ("PRESENT" if report_data.get("signature_present") else "MISSING"))
        metrics.append(("SIGNATURE", sig_str))
        exp = report_data.get("is_expired")
        exp_str = "EXPIRED" if exp is True else ("ACTIVE" if exp is False else "NO EXP")
        metrics.append(("LIFETIME", exp_str))
    elif std_id == "JWK":
        metrics.append(("KEY COUNT", str(report_data.get("key_count", 0))))
        tp = str(report_data.get("primary_thumbprint_sha256") or "N/A")
        metrics.append(("RFC 7638 TP", tp[:18] + ("..." if len(tp) > 18 else "")))
        priv = "REDACTED" if report_data.get("contains_private_key") else "PUBLIC ONLY"
        metrics.append(("KEY PRIVACY", priv))
    elif std_id == "OPENSSH_PUBKEY":
        metrics.append(("KEY TYPE", str(report_data.get("outer_key_type") or "UNKNOWN")))
        metrics.append(("KEY BITS", str(report_data.get("key_bits") or "N/A")))
        fp = str(report_data.get("fingerprint_sha256") or "N/A")
        metrics.append(("FINGERPRINT", fp[:22] + ("..." if len(fp) > 22 else "")))
    elif std_id == "X509_PEM":
        metrics.append(("PEM BLOCKS", str(report_data.get("block_count", 0))))
        metrics.append(("REDACTED KEYS", str(report_data.get("redacted_private_keys", 0))))
        blocks = report_data.get("blocks") or []
        first_fp = str(blocks[0].get("fingerprint_sha256", "N/A"))[:16] if blocks else "N/A"
        metrics.append(("SHA-256 DER", first_fp))
    elif std_id == "FIPS_HASH":
        metrics.append(("BYTES", str(report_data.get("byte_length", 0))))
        sha = str(report_data.get("sha256", ""))[:18]
        metrics.append(("SHA-256", f"{sha}..."))
        ver = report_data.get("verified")
        ver_str = f"MATCH ({report_data.get('matched_algorithm')})" if ver is True else ("MISMATCH" if ver is False else "MANIFEST")
        metrics.append(("INTEGRITY", ver_str))
    elif std_id in ("SPDX", "CYCLONEDX"):
        metrics.append(("SPEC VERSION", str(report_data.get("spec_version", ""))))
        metrics.append(("COMPONENTS", str(report_data.get("total_components", 0))))
        p_cnt = report_data.get("permissive_count", 0)
        c_cnt = report_data.get("copyleft_count", 0)
        metrics.append(("LICENSES", f"{p_cnt} Perm / {c_cnt} Copyleft"))
    else:
        val = report_data.get("validation") or {}
        metrics.append(("BODY", str(val.get("governing_body", "IETF/ISO"))[:18]))
        metrics.append(("VALID", str(val.get("valid", True))))
        metrics.append(("FINDINGS", str(len(val.get("findings") or []))))

    return metrics[:4]


def render_security_crest_card(
    report_data: dict[str, Any],
    *,
    title: str = "Cipher Crest Audit",
    width: int = 880,
    save_preview_path: str | Path | None = None,
) -> dict[str, Any]:
    """Render a visual Cryptographic Envelope & SBOM Security Audit Card PNG using Pillow."""
    validation = report_data.get("validation") or {}
    posture = str(validation.get("security_posture") or ("PASS" if validation.get("valid", True) else "FAIL")).upper()
    findings: list[dict[str, Any]] = list(validation.get("findings") or [])
    governing_body = str(validation.get("governing_body") or "IETF / ISO / NIST Standards")
    spec_docs: list[str] = list(validation.get("spec_documents") or [])
    redacted_secrets = bool(validation.get("redacted_secrets", False))

    visible_findings = findings[:6]
    base_height = 290
    finding_row_h = 46
    height = max(380, base_height + max(1, len(visible_findings)) * finding_row_h + 36)

    img = Image.new("RGBA", (width, height), (12, 13, 18, 255))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default()

    # Palette by posture
    if posture == "PASS":
        accent = (34, 211, 238, 255)  # Cyan
        badge_bg = (16, 68, 56, 255)
        badge_fg = (52, 211, 153, 255)
    elif posture == "WARN":
        accent = (251, 191, 36, 255)  # Amber
        badge_bg = (78, 52, 14, 255)
        badge_fg = (251, 191, 36, 255)
    else:
        accent = (248, 113, 113, 255)  # Red
        badge_bg = (82, 22, 28, 255)
        badge_fg = (248, 113, 113, 255)

    # Outer bento card border & top accent bar
    draw.rounded_rectangle((8, 8, width - 9, height - 9), radius=14, fill=(20, 21, 28, 255), outline=(45, 48, 62, 255), width=2)
    draw.rounded_rectangle((22, 10, width - 23, 14), radius=2, fill=accent)

    # Crest shield icon box
    shield_x, shield_y = 26, 26
    draw.rounded_rectangle((shield_x, shield_y, shield_x + 56, shield_y + 56), radius=10, fill=badge_bg, outline=accent, width=2)
    draw.polygon(
        [
            (shield_x + 28, shield_y + 11),
            (shield_x + 44, shield_y + 18),
            (shield_x + 41, shield_y + 36),
            (shield_x + 28, shield_y + 46),
            (shield_x + 15, shield_y + 36),
            (shield_x + 12, shield_y + 18),
        ],
        fill=accent,
    )

    # Header titles
    draw.text((96, 28), f"TANUKURA CIPHER CREST // {title.upper()}", fill=(244, 244, 245, 255), font=font)
    draw.text((96, 46), f"Governing Body: {governing_body}", fill=(161, 161, 170, 255), font=font)
    spec_summary = " | ".join(s.split("(")[0].strip() for s in spec_docs[:3]) or "Normative Cryptographic Specification"
    draw.text((96, 64), f"Specs: {spec_summary}", fill=(113, 113, 122, 255), font=font)

    # Right status pill
    pill_w = 152
    pill_x = width - pill_w - 26
    draw.rounded_rectangle((pill_x, 28, pill_x + pill_w, 72), radius=8, fill=badge_bg, outline=accent, width=2)
    draw.text((pill_x + 18, 44), f"POSTURE: {posture}", fill=badge_fg, font=font)

    if redacted_secrets:
        redact_w = 176
        rx = pill_x - redact_w - 12
        draw.rounded_rectangle((rx, 28, rx + redact_w, 72), radius=8, fill=(72, 28, 58, 255), outline=(232, 121, 249, 255), width=1)
        draw.text((rx + 14, 44), "SECRETS REDACTED", fill=(240, 171, 252, 255), font=font)

    # 4 Telemetry metric boxes
    metrics = _extract_metrics_from_report(report_data)
    box_y = 100
    gap = 14
    usable_w = width - 52 - gap * 3
    box_w = usable_w // 4
    for idx, (m_label, m_val) in enumerate(metrics):
        bx = 26 + idx * (box_w + gap)
        draw.rounded_rectangle((bx, box_y, bx + box_w, box_y + 64), radius=8, fill=(28, 30, 40, 255), outline=(52, 55, 70, 255), width=1)
        draw.text((bx + 12, box_y + 12), m_label, fill=(144, 148, 166, 255), font=font)
        draw.text((bx + 12, box_y + 34), m_val[:26], fill=(236, 238, 245, 255), font=font)

    # Findings section header
    findings_y = 182
    draw.text((26, findings_y), f"NORMATIVE COMPLIANCE & SECURITY FINDINGS ({len(findings)})", fill=(212, 212, 216, 255), font=font)
    row_y = findings_y + 24

    if not visible_findings:
        draw.rounded_rectangle(
            (26, row_y, width - 26, row_y + 44),
            radius=8,
            fill=(16, 48, 40, 255),
            outline=(52, 211, 153, 255),
            width=1,
        )
        draw.text(
            (42, row_y + 15),
            "[PASS] Zero normative violations or secret-leak vectors detected.",
            fill=(110, 231, 183, 255),
            font=font,
        )
    else:
        for f_item in visible_findings:
            sev = str(f_item.get("severity", "info")).lower()
            if sev == "error":
                r_bg = (58, 20, 26, 255)
                r_out = (248, 113, 113, 255)
                r_fg = (254, 202, 202, 255)
            elif sev == "warning":
                r_bg = (58, 44, 16, 255)
                r_out = (251, 191, 36, 255)
                r_fg = (254, 240, 138, 255)
            else:
                r_bg = (24, 38, 58, 255)
                r_out = (56, 189, 248, 255)
                r_fg = (186, 230, 253, 255)

            draw.rounded_rectangle((26, row_y, width - 26, row_y + 38), radius=6, fill=r_bg, outline=r_out, width=1)
            code = str(f_item.get("code", "FINDING"))
            clause = str(f_item.get("clause", ""))
            msg = str(f_item.get("message", ""))
            line_text = f"[{sev.upper()}] {code} ({clause}): {msg}"
            draw.text((38, row_y + 12), line_text[:118], fill=r_fg, font=font)
            row_y += finding_row_h

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()

    saved_path_str: str | None = None
    if save_preview_path is not None:
        out_p = Path(save_preview_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(png_bytes)
        saved_path_str = str(out_p.resolve())

    return {
        "title": title,
        "width": width,
        "height": height,
        "security_posture": posture,
        "finding_count": len(findings),
        "redacted_secrets": redacted_secrets,
        "saved_preview_path": saved_path_str,
        "png_byte_length": len(png_bytes),
        "png_bytes": png_bytes,
    }
