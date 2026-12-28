"""Offline inputs and review rules shared by the QC235 preparation and freeze notebooks."""

import csv
import hashlib
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import emoji

TARGET = 2500
PILOT_STATUS = "pending verification"
FIELDS = ("comment_id", "text", "video_id", "video_link", "topic", "sampling_order")
COLUMNS = ("comment_id", "text", "video_link", "topic", "review_reason",
           "suggested_action", "qc_decision", "qc_notes")
SHEETS = ("Main_Review", "Reserve_Review")
DECISIONS = ("Keep", "Remove", "Unsure")
WORKBOOK = Path("data/qc/final_manual_review.xlsx")
INPUTS = {
    "main": "cleaned/main_comments_candidates_qc235.csv",
    "raw": "raw/main_youtube_comments.csv",
    "rejected": "cleaned/main_qc_removed_230.csv",
    "repeats": "cleaned/main_final5_replacements_review.csv",
    "latest": "cleaned/main_final5_replacements_review_qc235.csv",
    "manifest": "video_manifest_main.csv",
}
# These exact snapshots anchor the audit's row references and reserve priority.
# A changed input requires a fresh review rather than reusing old decisions.
SHA256 = {
    "main": "1f97c7ae9824ed3d36f1bcdfe611438a768fd3919ef9bc3187940b6409f88bc6",
    "raw": "9339ccca4f61a1f5282cc58e5d1593c5ee0ebf39f1c326cc42d7d8b50ed22570",
    "rejected": "074602e53c249ecd3138c346c7b081f69cfb01e9f680d7bb83049bebc8326ba0",
    "repeats": "f99e067624f73f13fd2b1ffa8ddedf460170c6a4f72f7a5f225dfb1917769a41",
    "latest": "67aef828dc204a301c2b2a01bf797e6a6d71b2b0e4640665a9b54bf0c9bace48",
    "manifest": "c0042b2b699b2ce6c0d436b742949bb00c34d14a5b3f045cb38ae20b662d3422",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def key(text):
    """QC235 comparison only. Never store this transformation in the text column."""
    return unicodedata.normalize("NFKC", " ".join(text.split())).casefold()


def read_source(root, name):
    path = root / "data" / INPUTS[name]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    require(digest == SHA256[name], f"Snapshot changed: {path.name}. Check the source before continuing.")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = {"video_url", "topic", "include", "order"} if name == "manifest" else set(FIELDS)
        require(fields <= set(reader.fieldnames or []), f"Missing columns in {path.name}")
        rows = list(reader)
    require(all(None not in r and None not in r.values() for r in rows), f"Malformed rows in {path.name}")
    return rows


def manifest_index(rows):
    videos = {}
    for i, row in enumerate(rows, 2):
        if row["include"].strip().lower() not in {"yes", "1", "true", "y"}:
            continue
        parsed = urlparse(row["video_url"])
        video = ""
        if parsed.hostname == "youtu.be":
            video = parsed.path.strip("/")
        elif parsed.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com"} and parsed.path == "/watch":
            video = parse_qs(parsed.query).get("v", [""])[0]
        require(parsed.scheme == "https" and re.fullmatch(r"[\w-]{11}", video, re.ASCII)
                and video not in videos and row["topic"].strip() and row["order"] in {"time", "relevance"},
                f"Check manifest row {i}")
        videos[video] = (row["topic"], row["order"])
    return videos


def valid_source(row, videos):
    vid = row["video_id"]
    return (videos.get(vid) == (row["topic"], row["sampling_order"])
            and row["video_link"] == "https://www.youtube.com/watch?v=" + vid)


TIMESTAMP = re.compile(r"(?:(?:\d{1,2}:)?\d{1,2}:\d{2}[\s,;.–-]*)+")
URL = re.compile(r"(?:https?://|www\.)\S+|(?:[\w-]+\.)+(?:com|net|org|vn|be)(?:/\S*)?", re.I)
EMOTICON = re.compile(
    r"[:;=8xX][-^'~oO]?(?:\)+|\(+|[dDpP]+(?![A-Za-z])|[\\/]+(?![A-Za-z0-9])|\]+|\[+|\|+)"
    r"|:[vV3](?!\w)|(?<!\d)<3+(?!\d)|\^[_\-.]*\^|[Tt][._-][Tt]|-_-(?!\w)|[oO][_.][oO]"
)


def without_cues(text):
    return EMOTICON.sub("", emoji.replace_emoji(text, replace="")).strip()


def load_pool(root):
    """Keep main text verbatim. Reserve text comes verbatim from the first eligible raw record."""
    files = {k: read_source(root, k) for k in INPUTS}
    main, raw = files["main"], files["raw"]
    videos = manifest_index(files["manifest"])
    # The prior five blank review rows were explicitly rejected by the QC235 collector.
    rejected = files["rejected"] + files["repeats"]
    rejected_ids = {r["comment_id"] for r in rejected}
    rejected_keys = {key(r["text"]) for r in rejected if key(r["text"])}
    require(len(rejected_ids) == 235 and len(rejected_keys) == 188, "Unexpected exclusion inventory")
    latest = files["latest"]
    require(len(main) == TARGET and len(latest) == 5, "Unexpected QC235 batch sizes")
    require(all(all(a[f] == b[f] for f in FIELDS) for a, b in zip(main[-5:], latest)),
            "Newest five rows do not match the QC235 review batch")
    ids = {r["comment_id"] for r in main}
    keys = {key(r["text"]) for r in main}
    raw_by_id = {r["comment_id"]: r for r in raw}
    require(len(raw_by_id) == len(raw), "Ambiguous raw ID provenance")
    for i, r in enumerate(main, 2):
        orig = raw_by_id.get(r["comment_id"])
        require(orig and all(r[f] == orig[f] for f in FIELDS if f != "text")
                and r["text"] == " ".join(orig["text"].split()), f"QC235/raw mismatch at main row {i}")

    used_ids, used_keys = ids | rejected_ids, keys | rejected_keys
    reserve, excluded = [], Counter()
    for r in raw:
        cid, text = r["comment_id"], r["text"]
        k = key(text)
        if not cid.strip() or not k:
            reason = "missing ID or text"
        elif cid in ids:
            reason = "already in main"
        elif cid in rejected_ids:
            reason = "rejected ID"
        elif k in rejected_keys:
            reason = "rejected text"
        elif cid in used_ids or k in used_keys:
            reason = "duplicate ID or text"
        elif not valid_source(r, videos):
            reason = "invalid source"
        elif TIMESTAMP.fullmatch(k) or URL.fullmatch(k):
            reason = "timestamp or URL only"
        elif not any(ch.isalpha() for ch in text):
            reason = "no letters (QC235 reserve rule)"
        else:
            reserve.append(r)
            used_ids.add(cid)
            used_keys.add(k)
            continue
        excluded[reason] += 1
    return dict(main=main, raw=raw, reserve=reserve, excluded=excluded, videos=videos,
                rejected=rejected, rejected_ids=rejected_ids, rejected_keys=rejected_keys,
                latest_ids={r["comment_id"] for r in latest})

# These references are to the pinned QC235 CSV, counting the header as row 1.
# They supplement the general rules, including known cases with uncommon spelling.
AUDIT_GROUPS = {
    "Very short expression. Check meaning in context": [30, 357, 761, 1940, 2332],
    "Possible sales or channel promotion": [1335, 1977, *range(1986, 1995), 2038],
    "Obfuscated contact details repeated across posts": [2197, 2198, 2200, 2201],
    "Possible excerpt from previously excluded music content": [100, 222, 413, 670],
    "Shared passage or near-duplicate": [18, 19, 111, 158, 1673, 1697, 1823, 1826, 1991, 1992],
    "Possible non-Vietnamese content": [
        191, 260, 264, 402, 424, 427, 600, 743, 1247, 1527, 1540, 1542, 1544, 1548,
        1865, 1925, 2068, 2085, 2297,
    ],
    "Possible random keystrokes or unclear language": [43, 511, 527, 704, 1122, 1123, 1124, 1125,
                                                       1127, 1128, 1136, 2070, 2077, 2089, 2315],
    "Many timestamps. Check for a substantive comment": [1524],
    "Spreadsheet-sensitive leading character. Check display": [228, 249, 586, 660, 714, 787, 1596, 1842, 1935],
    "Alternate Unicode composition. Check readability": [174, 209, 635, 1142, 1303, 1426, 1928, 2140, 2177, 2391],
}
CONTACT = re.compile(
    r"(?<!\d)(?:\+?84|0)(?:[\s.()\-:]*\d){8,10}(?!\d)|\d{9,}"
    r"|[\w.+-]+@[\w.-]+\.\w+|(?:^|\s)@[\w.-]{3,}"
    r"|\b(?:sđt|sdt|stk|zalo|telegram|whatsapp|hotline|bidv|tài khoản ngân hàng)\b|z[αa]l[σo]"
)
PROMO = re.compile(
    r"\b(?:subscribe|likepage|ủng hộ kênh|đăng k[ýí] kênh|sub kênh|sub chéo|vào kênh|follow mình|"
    r"gửi xe hơi|xe hơi toàn quốc|giá sỉ|gia sỉ|giảm giá|chốt đơn|kiếm tiền online|mã giảm|"
    r"nhận quà|quảng cáo|mua ngay|liên hệ|inbox|miễn phí|tặng ngay|cam kết|nhấn vào|nhấp vào)\b"
)
TALLY = re.compile(r"\b\d+[.,]\d+\s*m\b|\b\d+\s*m\s*(?:[+💖🎉]|view)|\b\d+tr\d+\b")
VI_MARKS = re.compile(r"[àáâãèéêìíòóôõùúýăđĩũơưạ-ỹ]")
# Positive hints only. Absence of accents alone is insufficient to infer language.
VI_PLAIN = set(("anh chi em oi cua nhac nghe cho the voi gi gio hay qua khong ko chua nhat "
                "roi thoi tren ai vua xem tui no nao ban sao la phim bai toi chiec vui "
                "duoc xe cuoi hoc nhieu con nay de ne cung dau dap nam buon thees").split())


def words(t):
    return re.findall(r"[^\W_]+", key(t))


def inspect_row(row, pool):
    """Triage only. All flags, including language hints, are for human inspection."""
    cid, t = row["comment_id"], row["text"]
    k = key(t)
    reasons = []

    def flag(when, message):
        if when:
            reasons.append(message)

    flag(not cid.strip(), "Missing comment ID")
    flag(not k, "Empty text")
    flag(not valid_source(row, pool["videos"]), "Invalid source or topic")
    flag(cid in pool["rejected_ids"], "Rejected ID")
    flag(k in pool["rejected_keys"], "Text matches a prior rejection after normalization")
    flag(cid in pool["latest_ids"], "Newest QC235 replacement. Confirm suitability")
    flag(row.get("needs_manual_review") == "True" or len(t.strip()) < 5, "Short or originally flagged")
    flag(k and all(c.isspace() or unicodedata.category(c).startswith("P") for c in k), "Punctuation only")
    flag(emoji.emoji_list(t) and not emoji.replace_emoji(t, replace="").strip(), "Emoji only")
    flag(EMOTICON.search(t) and not without_cues(t), "Emoticon or mixed cues only")
    flag(k and not any(c.isalpha() for c in t), "No letters")
    flag(TIMESTAMP.fullmatch(k), "Timestamps only")
    flag(URL.fullmatch(k), "URL only")
    flag(re.search(r"https?://|www\.|(?:\.com|\.vn|\.net)\b", k), "Contains link")
    flag(len(re.findall(r"\d{1,2}:\d{2}", k)) >= 2, "Multiple timestamp patterns")
    flag(CONTACT.search(k), "Possible contact, account number or handle")
    flag(PROMO.search(k), "Commercial wording or channel reference")
    flag(TALLY.search(k), "Possible repetitive view-count update")
    flag(re.fullmatch(r"\d+\s*(?:đ|vnd)", k), "Price alone. Check relevance")
    flag(re.search(r"[bcdfghjklmnpqrstvwxzđ]{7,}", k) or any(len(w) > 25 for w in words(t)),
         "Unusual letter sequence. Check for meaningful language")
    flag(len(t) > 300, f"Long comment ({len(t)} characters). Check copied or unrelated material")
    flag(re.search(r"\b(?:lyrics?|điệp khúc|lời bài hát|verse|chorus|bridge|outro|karaoke|hợp âm)\b", k),
         "Music reference. Check whether quoted text includes original commentary")
    flag(re.search(r"(.)\1{9,}|\b(\w+)(?:\s+\2\b){3,}", k) or len(emoji.emoji_list(t)) >= 10,
         "Repeated characters, words or emoji")
    flag(any(c.isalpha() and "LATIN" not in unicodedata.name(c, "") for c in k),
         "Mixed or non-Latin script")
    flag(not VI_MARKS.search(k) and not (set(words(t)) & VI_PLAIN),
         "Confirm Vietnamese meaning, including slang or unaccented writing")
    flag(re.search(r"\ufffd|[\u200b\u2060\ufeff]|ï¿½|ðŸ|â€|áº|á»", t), "Check encoding or hidden characters")
    return reasons


def passage_keys(t, n=8):
    tokens = words(t)
    return {tuple(tokens[i:i+n]) for i in range(len(tokens) - n + 1)}


def build_review(pool):
    """Scan every main and reserve row together. Similarity flags never remove records."""
    main, reserve = pool["main"], pool["reserve"]
    rows = main + reserve
    reasons = [inspect_row(r, pool) for r in rows]
    for reason, positions in AUDIT_GROUPS.items():
        for number in positions:
            reasons[number-2].append(reason)

    # Group near matches as well as exact and QC235-normalized duplicates.
    for what, group_key in [
        ("Repeated comment ID", lambda r: r["comment_id"]),
        ("Exact text duplicate", lambda r: r["text"]),
        ("Normalized text duplicate", lambda r: key(r["text"])),
        ("Same wording without emoji or emoticons", lambda r: key(without_cues(r["text"]))),
        ("Same words ignoring punctuation and symbols", lambda r: " ".join(words(r["text"]))),
    ]:
        groups = defaultdict(list)
        for i, r in enumerate(rows):
            value = group_key(r)
            if value:
                groups[value].append(i)
        for members in groups.values():
            if len(members) < 2:
                continue
            for i in members:
                refs = [f"main {j+2}" if j < TARGET else f"reserve #{j-TARGET+1}"
                        for j in members if j != i]
                reasons[i].append(f"{what} (see {', '.join(refs)})")

    rejected_passages = set()
    for r in pool["rejected"]:
        rejected_passages.update(passage_keys(r["text"]))
    seen = defaultdict(list)
    for i, r in enumerate(rows):
        grams = passage_keys(r["text"])
        if grams & rejected_passages:
            reasons[i].append("Shares at least eight words with previously removed content")
        for gram in grams:
            seen[gram].append(i)
    related = defaultdict(set)
    for members in seen.values():
        if len(members) > 1:
            for i in members:
                related[i].update(members)
    for i, members in related.items():
        refs = [f"main {j+2}" if j < TARGET else f"reserve #{j-TARGET+1}" for j in sorted(members-{i})]
        reasons[i].append("Shared sequence of eight or more words (see " + ", ".join(refs) + ")")

    result = {name: [] for name in SHEETS}
    for i, (r, flags) in enumerate(zip(rows, reasons)):
        is_main = i < TARGET
        if is_main and not flags:
            continue
        ref = f"QC235 row {i+2}" if is_main else f"Reserve #{i-TARGET+1}"
        detail = "\n".join(dict.fromkeys(flags)) or "Eligible reserve. Confirm language and relevance"
        action = "Check meaning and relevance in context"
        if not flags or (len(flags) == 1 and r["comment_id"] in pool["latest_ids"]):
            action = "Keep if suitable after reading"
        elif re.search("contact|account number|sales|Commercial|rejection|repetitive view", detail):
            action = "Check for private details, spam or repeated content"
        elif re.search("Shared|Same words|Same wording|passage|excerpt|eight words", detail):
            action = "Compare content and check for genuine commentary"
        elif re.search("Vietnamese|language|Short|Very short", detail):
            action = "Keep meaningful Vietnamese, including informal use"
        elif "Spreadsheet" in detail or "Unicode" in detail:
            action = "Keep if intact and relevant"
        item = {f: r[f] for f in COLUMNS[:4]}
        item.update(review_reason=f"{ref}\n{detail}", suggested_action=action)
        result[SHEETS[0 if is_main else 1]].append(item)
    return result
