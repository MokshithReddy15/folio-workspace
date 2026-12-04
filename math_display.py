"""Conservative, offline math transcription for display. Raw OCR remains authoritative."""
import re
from pathlib import Path

DOCUMENTS = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp",
             ".pptx", ".docx", ".txt", ".md"}
SYMBOLS = dict(zip("αβγδθλμπσφωΔΣ∞∫∑≤≥≠≈±×·÷−",
                   (r"\alpha", r"\beta", r"\gamma", r"\delta", r"\theta", r"\lambda",
                    r"\mu", r"\pi", r"\sigma", r"\phi", r"\omega", r"\Delta",
                    r"\Sigma", r"\infty", r"\int", r"\sum", r"\le", r"\ge", r"\ne",
                    r"\approx", r"\pm", r"\times", r"\cdot", r"\div", "-")))
SUPER = "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ"
SUB = "₀₁₂₃₄₅₆₇₈₉₊₋"
DIGITS = str.maketrans(SUPER + SUB, "0123456789+-n0123456789+-")
WORDS = {"sin","cos","tan","log","ln","lim","exp","sqrt","dx","dy","dt"}
ATOM = r"(?:[A-Za-zα-ω](?:[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ₀₁₂₃₄₅₆₇₈₉₊₋]+|\^[+-]?\d+)?|\d+(?:\.\d+)?)"
INLINE = re.compile(r"(?<![\w/])(?:[√]\s*\([^()\n]{1,60}\)|[√]\s*"+ATOM+
                    r"|[A-Za-zα-ω](?:["+SUPER+SUB+r"]+|\^[+-]?\d+))(?![\w/])")
GROUP = r"\([^()]*\)"
FRACTION = re.compile(r"(?<![\w.^/])("+GROUP+"|"+ATOM+r")\s*/\s*("+GROUP+"|"+ATOM+r")(?![\w.^/(])")
PROTECTED = re.compile(r"(```[\s\S]*?(?:```|\Z)|~~~[\s\S]*?(?:~~~|\Z)|`[^`\n]*`|"
                       r"\$\$[\s\S]*?(?:\$\$|\Z)|\\\[[\s\S]*?(?:\\\]|\Z)|"
                       r"\\\([\s\S]*?(?:\\\)|\Z)|\$[^$\n]+\$|https?://\S+)")
MATHTOKENS = set(" \t0123456789.,=+-*/^_()[]{}<>:|√" + "".join(SYMBOLS) + SUPER + SUB)
FRACTION_GLYPHS = {"½": (1,2), "⅓": (1,3), "⅔": (2,3), "¼": (1,4), "¾": (3,4)}

def math_line(s):
    if not s or len(s)>480 or not re.search(r"[=√²³∫∑≤≥≠≈∞^]|\bsqrt\(|^[A-Za-z0-9]+/[A-Za-z0-9]+$", s):
        return False
    return (all(c.isascii() and c.isalpha() or c in MATHTOKENS or c in FRACTION_GLYPHS for c in s)
            and all(len(w)==1 or w in WORDS for w in re.findall(r"[A-Za-z]+",s)))

def tex(s):
    def ungroup(v):
        return v[1:-1] if v.startswith("(") and v.endswith(")") else v
    # Avoid reinterpreting chained division or implicit products.
    if s.count("/")==1 and not re.search(r"\d[A-Za-z]|\)\s*[A-Za-z(]",s):
        s=FRACTION.sub(lambda m:r"\frac{"+ungroup(m[1])+"}{"+ungroup(m[2])+"}",s)
    s=re.sub(r"(?:√\s*|\bsqrt)\(([^()]+)\)",lambda m:r"\sqrt{"+m[1]+"}",s)
    s=re.sub(r"√\s*([A-Za-zα-ω]|\d+(?:\.\d+)?)",lambda m:r"\sqrt{"+m[1]+"}",s)
    s=re.sub("["+SUPER+"]+",lambda m:"^{"+m[0].translate(DIGITS)+"}",s)
    s=re.sub("["+SUB+"]+",lambda m:"_{"+m[0].translate(DIGITS)+"}",s)
    s=re.sub(r"\^([+-]?\d+)",lambda m:"^{"+m[1]+"}",s)
    s=re.sub(r"_(\d+)",lambda m:"_{"+m[1]+"}",s)
    s = re.sub(r"\b(sin|cos|tan|log|ln|exp|lim)\b", lambda m: "\\" + m[1], s)
    parts = []
    for char in s:
        if char in FRACTION_GLYPHS:
            parts.append(r"\frac{%d}{%d}" % FRACTION_GLYPHS[char])
        elif char in SYMBOLS:
            symbol = SYMBOLS[char]
            parts.append(symbol + (" " if symbol.startswith("\\") else ""))
        else:
            parts.append(char)
    return "".join(parts).rstrip()

def standalone(s):
    if re.match(r"^(?:[a-zA-Z][a-zA-Z0-9_()^{}]*\s*=\s*)?\\(?:frac|sqrt|int|sum|lim)\b", s):
        if len(s) <= 480 and s.count("{") == s.count("}"):
            return r"\(" + s + r"\)"
    if math_line(s):
        return r"\(" + tex(s) + r"\)"
    return None


def format_math(text, name=None):
    if not text or (name and Path(name).suffix.lower() not in DOCUMENTS):
        return text
    def inline(m):
        return r"\("+tex(m[0])+r"\)"
    def segment(s):
        lines=[]
        for line in s.split("\n"):
            body=line.strip()
            formatted = standalone(body)
            label, colon, tail = line.partition(":")
            if formatted is not None:
                line = line.replace(body, formatted, 1)
            elif colon and label.strip() and standalone(tail.strip()):
                line = label + colon + tail.replace(tail.strip(), standalone(tail.strip()), 1)
            elif not re.search(r"[;`]|^\s*(?:#include|def |class |//)",line):
                line=INLINE.sub(inline,line)
            lines.append(line)
        return "\n".join(lines)
    return "".join(part if index%2 else segment(part) for index,part in enumerate(PROTECTED.split(text)))
