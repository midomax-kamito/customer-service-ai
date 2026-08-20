"""Turn Haravan's `body_html` into plain text.

Ported from the legacy project's `strip-html.ts`, including its one
counter-intuitive rule: `&lt;`, `&gt;` and `&quot;` are deliberately NOT decoded.
Decoding runs after tags are stripped, so turning those back into angle brackets
would rebuild live markup inside supposedly-plain text — a description containing
escaped example markup would come out as a working `<script>` tag and sit in the
database as a stored-XSS payload waiting for the first careless renderer.

Numeric entities go through the same filter for the same reason.
"""

import re

_SCRIPT_STYLE = re.compile(r"<(script|style)[\s\S]*?</\1>", re.IGNORECASE)
_BLOCK_TAGS = re.compile(r"</(p|div|li|tr|h[1-6]|br)\s*>|<br\s*/?>", re.IGNORECASE)
_ALL_TAGS = re.compile(r"<[^>]*>")
_HEX_ENTITY = re.compile(r"&#x([0-9a-f]+);", re.IGNORECASE)
_DEC_ENTITY = re.compile(r"&#(\d+);")
_NAMED_ENTITY = re.compile(r"&[a-z]+;", re.IGNORECASE)
_INLINE_SPACE = re.compile(r"[^\S\n]+")
_BLANK_LINES = re.compile(r"\n\s*\n+")

# Only entities that cannot reconstruct markup are decoded.
_SAFE_ENTITIES = {"&nbsp;": " ", "&amp;": "&", "&apos;": "'"}

# `<` `>` `"` — decoding these would re-create markup.
_MARKUP_CODEPOINTS = {60, 62, 34}


def _decode_codepoint(code: int) -> str:
    if code in _MARKUP_CODEPOINTS:
        return ""
    if code < 1 or code > 0x10FFFF:
        return ""
    try:
        return chr(code)
    except ValueError:
        return ""


def strip_html(html: str | None) -> str:
    """Strip tags, decode the safe entities, collapse whitespace."""
    if not html:
        return ""

    text = _SCRIPT_STYLE.sub("", html)
    text = _BLOCK_TAGS.sub("\n", text)
    text = _ALL_TAGS.sub("", text)
    text = _HEX_ENTITY.sub(lambda m: _decode_codepoint(int(m.group(1), 16)), text)
    text = _DEC_ENTITY.sub(lambda m: _decode_codepoint(int(m.group(1))), text)
    text = _NAMED_ENTITY.sub(lambda m: _SAFE_ENTITIES.get(m.group(0).lower(), m.group(0)), text)
    text = _INLINE_SPACE.sub(" ", text)
    text = _BLANK_LINES.sub("\n", text)
    return text.strip()
