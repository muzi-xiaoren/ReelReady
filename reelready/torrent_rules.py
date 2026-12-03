"""Parse release names and pick the best torrent according to the user's rules."""

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .settings import TorrentRules

GB = 1024**3

_RESOLUTION = [
    (4320, re.compile(r"(?<!\d)4320[pi]\b|\b8K\b", re.I)),
    (2160, re.compile(r"(?<!\d)2160[pi]\b|\b4K\b|\bUHD\b", re.I)),
    (1440, re.compile(r"(?<!\d)1440p\b|\bQHD\b", re.I)),
    (1080, re.compile(r"(?<!\d)1080[pi]\b", re.I)),
    (720, re.compile(r"(?<!\d)720p\b", re.I)),
    (576, re.compile(r"(?<!\d)576[pi]\b", re.I)),
    (480, re.compile(r"(?<!\d)480[pi]\b", re.I)),
]
# Pirated cinema recordings and pre-release screeners.
_BAD_SOURCE = re.compile(
    r"\b(?:CAM|CAMRip|HD[ ._-]?CAM|TS|HD[ ._-]?TS|HQTS|TELESYNC|TC|HD[ ._-]?TC|TELECINE|SCR|DVDSCR|SCREENER|HQCAM)\b|枪版|抢先版|屏摄|偷拍|影院录制|尝鲜版",
    re.I,
)
_REMUX = re.compile(r"\bREMUX\b", re.I)
# Full discs: "Blu-ray" with a hyphen is the scene convention for untouched discs, encodes say "BluRay".
_DISC = re.compile(r"\bBlu-ray\b|\bBDMV\b|\bISO\b|原盘|\bDIY\b", re.I)
_ENCODE = re.compile(r"\bx26[45]\b|\bWEB-?(?:DL|Rip)\b", re.I)
_HDR = re.compile(r"\bHDR(?:10\+?|10Plus)?\b|\bDV\b|\bDoVi\b|Dolby\s?Vision|杜比视界|\bHLG\b", re.I)
_CHINESE_SUB = re.compile(r"中字|中文字幕|简中|繁中|简繁|简英|繁英|中英|双语|官译|国配|国语|\bCHS\b|\bCHT\b", re.I)
_SOURCES = [
    ("WEB-DL", re.compile(r"\bWEB[ ._-]?DL\b", re.I)),
    ("WEBRip", re.compile(r"\bWEB-?Rip\b", re.I)),
    ("Remux", _REMUX),
    ("BluRay", re.compile(r"\bBlu-?Ray\b|\bBDRip\b|\bBD\b", re.I)),
    ("HDTV", re.compile(r"\bHDTV\b", re.I)),
    ("DVD", re.compile(r"\bDVD(?:Rip)?\b", re.I)),
]

# M-Team category ids for full discs and remuxes.
MTEAM_DISC_CATEGORIES = {"420", "421"}
MTEAM_REMUX_CATEGORIES = {"439"}


@dataclass
class TorrentInfo:
    site_id: int
    site_name: str
    torrent_id: str
    title: str
    subtitle: str = ""
    size_bytes: int = 0
    seeders: int = 0
    detail_url: str | None = None
    imdb_id: str | None = None
    imdb_source: str = "metadata"  # "search" is an inferred id, not independent evidence.
    category: str | None = None
    identity_error: str = ""


@dataclass
class Parsed:
    resolution: int | None = None
    source: str | None = None
    hdr: bool = False
    chinese_sub: bool = False
    remux: bool = False
    disc: bool = False
    bad_source: bool = False


@dataclass
class Evaluated:
    torrent: TorrentInfo
    parsed: Parsed
    ok: bool
    reason: str = ""
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self.torrent), "ok": self.ok, "reason": self.reason, "tags": self.tags}


def parse(torrent: TorrentInfo) -> Parsed:
    title = torrent.title
    text = f"{torrent.title} {torrent.subtitle}"
    parsed = Parsed()
    explicit = re.search(r'(?<!\d)(4320|2160|1440|1080|720|576|480)[pi]\b', title, re.I)
    if explicit:
        parsed.resolution = int(explicit.group(1))
    for value, pattern in _RESOLUTION:
        if parsed.resolution is None and pattern.search(title):
            parsed.resolution = value
            break
    for name, pattern in _SOURCES:
        if pattern.search(title):
            parsed.source = name
            break
    parsed.hdr = bool(_HDR.search(title))
    parsed.chinese_sub = bool(_CHINESE_SUB.search(text))
    parsed.remux = bool(_REMUX.search(title)) or torrent.category in MTEAM_REMUX_CATEGORIES
    parsed.disc = (
        bool(_DISC.search(text)) and not _ENCODE.search(title)
    ) or torrent.category in MTEAM_DISC_CATEGORIES
    parsed.bad_source = bool(_BAD_SOURCE.search(text))
    return parsed


def _allowed_resolutions(rules: TorrentRules) -> list[int]:
    allowed: list[int] = []
    for item in rules.resolutions:
        alias = {"4K": 2160, "UHD": 2160, "8K": 4320}.get(item.strip().upper())
        if alias:
            allowed.append(alias)
            continue
        m = re.search(r"\d+", item)
        if m:
            allowed.append(int(m.group(0)))
    return allowed


def _tags(parsed: Parsed) -> list[str]:
    tags = []
    if parsed.resolution:
        tags.append(f"{parsed.resolution}p")
    if parsed.source:
        tags.append(parsed.source)
    if parsed.hdr:
        tags.append("HDR")
    if parsed.chinese_sub:
        tags.append("中字")
    if parsed.disc:
        tags.append("原盘")
    return tags


def evaluate(torrent: TorrentInfo, rules: TorrentRules) -> Evaluated:
    parsed = parse(torrent)
    allowed = _allowed_resolutions(rules)

    def reject(reason: str) -> Evaluated:
        return Evaluated(torrent, parsed, ok=False, reason=reason, tags=_tags(parsed))

    if parsed.bad_source:
        return reject("枪版 / 非正式片源")
    if parsed.resolution not in allowed:
        return reject(f"清晰度 {parsed.resolution or '未知'} 不在允许范围")
    if rules.exclude_remux and (parsed.remux or parsed.disc):
        return reject("Remux / 原盘")
    if rules.min_size_gb and torrent.size_bytes < rules.min_size_gb * GB:
        if torrent.size_bytes <= 0:
            return reject("种子体积未知，无法确认是否达到下限")
        return reject(f"种子体积低于 {rules.min_size_gb:g} GB 下限")
    if rules.max_size_gb and torrent.size_bytes > rules.max_size_gb * GB:
        return reject(f"体积 {torrent.size_bytes / GB:.1f} GB 超过上限")
    if torrent.seeders < rules.min_seeders:
        return reject("做种数不足")
    return Evaluated(torrent, parsed, ok=True, tags=_tags(parsed))


def _score(item: Evaluated, rules: TorrentRules) -> tuple:
    allowed = _allowed_resolutions(rules)
    return (
        item.torrent.seeders,
        -allowed.index(item.parsed.resolution),
        item.parsed.chinese_sub if rules.prefer_chinese_sub else False,
        item.parsed.hdr if rules.prefer_hdr else False,
    )


def pick_best(torrents: list[TorrentInfo], rules: TorrentRules) -> tuple[Evaluated | None, list[Evaluated]]:
    """Return the best acceptable torrent (if any) and all torrents, best first."""
    evaluated = [evaluate(t, rules) for t in torrents]
    accepted = sorted((e for e in evaluated if e.ok), key=lambda e: _score(e, rules), reverse=True)
    rejected = sorted((e for e in evaluated if not e.ok), key=lambda e: e.torrent.seeders, reverse=True)
    return (accepted[0] if accepted else None), accepted + rejected


_NORMALIZE = re.compile(r"[^0-9a-z一-鿿]+")
_EXTRAS = re.compile(r"\bmaking[ ._-]+of\b|\bbehind[ ._-]+the[ ._-]+scenes\b|\b(?:featurette|trailer|teaser)\b|制作纪录片|制作特辑|幕后|花絮|预告片", re.I)


def _normalize(text: str) -> str:
    return _NORMALIZE.sub(" ", text.lower()).strip()


def _contains_title(text: str, titles: list[str]) -> bool:
    padded = f" {text} "
    return any(
        title and (
            f" {title} " in padded
            or (re.search(r"[一-鿿]", title) and title.replace(" ", "") in text.replace(" ", ""))
        )
        for title in titles
    )


def _subtitle_year_matches(subtitle: str, titles: list[str], year: int) -> bool:
    text = _normalize(subtitle)
    # Numeric film names such as 1917 / Blade Runner 2049 are not release years.
    for title in titles:
        if title:
            text = re.sub(r'(?<![a-z0-9])' + re.escape(title) + r'(?![a-z0-9])', ' ', text)
    years = {
        int(match.group())
        for match in re.finditer(r'(?<![a-z0-9])(?:19|20)\d{2}(?![a-z0-9])', text)
    }
    # Multiple different years are ambiguous; do not cherry-pick a matching number.
    return len(years) == 1 and abs(next(iter(years)) - year) <= 1


def matches_movie(
    torrent: TorrentInfo,
    *,
    imdb_id: str | None,
    titles: list[str],
    year: int | None,
) -> bool:
    """Whether a search hit is really the movie we are looking for."""
    text_raw = f"{torrent.title} {torrent.subtitle}"
    # Bonus features often carry the parent film's IMDb id.
    if _EXTRAS.search(text_raw) and not any(_EXTRAS.search(t) for t in titles):
        return False
    if imdb_id and torrent.imdb_id and torrent.imdb_id != imdb_id:
        return False
    normalized_titles = sorted({_normalize(t) for t in titles if t}, key=len, reverse=True)
    text = f" {_normalize(torrent.title)} {_normalize(torrent.subtitle)} "
    # Independent metadata is stronger than release-name spelling conventions.
    # Keep a title anchor as well: a copied parent id alone must not admit an
    # unrelated concert, collection, or other feature. Search-inferred ids are
    # not independent evidence and still follow the strict title/year checks.
    if imdb_id and torrent.imdb_id == imdb_id and torrent.imdb_source in ('metadata', 'detail'):
        # Require a whole alias, not "奥德赛" inside "终极奥德赛".
        return any(title and f" {title} " in text for title in normalized_titles)
    name = _normalize(re.sub(r"^(?:\[[^\]]+\]\s*)+", "", torrent.title))
    # Only consider the release-name area, not codec/group numbers after quality tags.
    name = re.split(r'\b(?:4320|2160|1440|1080|720|576|480)[pi]\b|\b(?:web dl|webrip|bluray|blu ray|hdtv|dvdrip)\b', name, maxsplit=1)[0].strip()
    title_spans = []
    for title in normalized_titles:
        title_spans.extend(match.span() for match in re.finditer(r'(?<![a-z0-9])' + re.escape(title) + r'(?![a-z0-9])', name))
    years = [match for match in re.finditer(r'(?<![a-z0-9])(?:19|20)\d{2}(?![a-z0-9])', name) if not any(start <= match.start() < end for start, end in title_spans)]
    title_year = years[0] if years else None
    if year and title_year and abs(int(title_year.group()) - year) > 1:
        return False
    prefix = name[:title_year.start()].strip() if title_year else name
    latin_titles = [title for title in normalized_titles if re.search(r'[a-z]', title)]
    if prefix and latin_titles and re.search(r'[a-z]', prefix):
        # Chinese/English aliases may be combined. A leading one-token site/group
        # label is harmless; a different English film title is not.
        without_chinese = prefix
        for title in normalized_titles:
            if re.search(r'[一-鿿]', title):
                without_chinese = without_chinese.replace(title, ' ').strip()
        latin_match = prefix in normalized_titles or not without_chinese
        for title in latin_titles:
            if without_chinese == title:
                latin_match = True
            elif without_chinese.endswith(' ' + title):
                leading = without_chinese[:-len(title)].strip()
                latin_match = latin_match or bool(re.fullmatch(r'[a-z0-9]+', leading))
        if not latin_match:
            return False
    if year and not title_year:
        # A subtitle may supply the year, but may not supply a missing/wrong main title.
        main_title_matches = any(title and f" {title} " in f" {name} " for title in normalized_titles)
        if not main_title_matches or not _subtitle_year_matches(torrent.subtitle, normalized_titles, year):
            return False
    return _contains_title(text, normalized_titles)
