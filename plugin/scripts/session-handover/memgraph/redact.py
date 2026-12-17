"""Strip secrets from text before it is stored anywhere."""
import re

R = "[REDACTED]"

_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{5,}\.eyJ[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{5,}"),
]
_BEARER = re.compile(r"((?:Bearer|Basic)\s+)[A-Za-z0-9._\-+/=]{8,}")
_URL_USERINFO = re.compile(r"(://[^/\s:@]+:)[^@\s/]+@")
# key (optionally quoted, possibly JSON-escaped) then = or : then a quoted or bare value
_KV = re.compile(
    r"(?i)(\b[A-Z0-9_]*?(?:password|passwd|secret|token|api[_-]?key|access[_-]?key)[A-Z0-9_]*"
    r"(?:\\?[\"'])?\s*[=:]\s*)"
    r"(?!\\?[\"']?\[REDACTED\])"
    r"(\\?[\"'])?(?(2)(.*?)\2|([^\s\"',;}&]+))"
)


_STRONG = re.compile(r"(?i)pass(?:word|wd)|secret")
_ENV_KEY = re.compile(r"^[A-Z0-9_]+$")
_SYMBOLS = set("-_+/=.!@#$%^*~")


def _looks_secret(key, sep, val):
    """Is a bare (unquoted) value after a secret-ish key worth redacting? Prose and counts are not:
    'Saving tokens: about 1500', 'max_tokens=1500', 'the password: required'."""
    if not val or val.replace(".", "").replace(",", "").isdigit():
        return False
    digit = any(c.isdigit() for c in val)
    if _STRONG.search(key):
        if sep == "=":
            return True
        return len(val) >= 4 and (digit or any(c in _SYMBOLS for c in val) or len(val) >= 12)
    if sep == "=" and _ENV_KEY.match(key):
        return val[0].isalnum()
    return len(val) >= 8 and val[0].isalnum() and (digit or len(val) >= 20)


def _kv_sub(m):
    quote = m.group(2) or ""
    if not quote:
        head = m.group(1).rstrip()
        key = re.match(r"[A-Za-z0-9_\-]*", head).group(0)
        if not _looks_secret(key, head[-1], m.group(4) or ""):
            return m.group(0)
    return m.group(1) + quote + R + quote


def redact(text):
    if not text:
        return text
    for p in _PATTERNS:
        text = p.sub(R, text)
    text = _BEARER.sub(lambda m: m.group(1) + R, text)
    text = _URL_USERINFO.sub(lambda m: m.group(1) + R + "@", text)
    text = _KV.sub(_kv_sub, text)
    return text
