"""Manifest-only supplementary sampling. No network or filesystem writes on import."""

import csv
import hashlib
import io
import json
import re
import textwrap
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import emoji
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from . import annotation_qc as qc

TARGETS = {"music": 150, "entertainment": 75, "lifestyle/technology": 75}
LIMIT = 120
MAX_PAGES = 12  # Per video, including pages containing already collected comments.
OUTPUTS = ("data/qc/supplementary_review.xlsx", "data/cleaned/supplementary_candidates.csv",
           "data/cleaned/supplementary_collection_report.json")
REVIEW = "Supplementary_Review"
CSV_FIELDS = (*qc.FIELDS, "review_reason")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def as_json(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def manual_review(data, pool):
    """Rebuild the expected lists and match by ID, even when the reviewer sorted rows."""
    wb = load_workbook(io.BytesIO(data), data_only=False, keep_links=False)
    qc.require(set(wb.sheetnames) == {*qc.SHEETS, "Summary"}, "Unexpected manual review workbook")
    decisions, locations, counts = {}, {}, {}
    for sheet, items in qc.build_review(pool).items():
        ws = wb[sheet]
        qc.require(tuple(c.value for c in ws[1]) == qc.COLUMNS, f"Unexpected columns on {sheet}")
        expected = {r["comment_id"]: r for r in items}
        count = Counter()
        for pos, cells in enumerate(ws.iter_rows(min_row=2), 2):
            if all(c.value is None for c in cells):
                continue
            where = f"{sheet}!G{pos}"
            qc.require(all(c.data_type not in {"e", "f"} for c in cells), f"Excel error or formula near {where}")
            cid = cells[0].value
            qc.require(cid in expected and cid not in decisions, f"Unknown or duplicated ID near {where}")
            row = expected.pop(cid)
            for cell, field in zip(cells[:6], qc.COLUMNS[:6]):
                qc.require(cell.value == row[field], f"Changed {field} near {where}")
            choice = cells[6].value
            qc.require(choice in (*qc.DECISIONS, None), f"Invalid QC decision at {where}")
            if sheet == qc.SHEETS[0]:
                qc.require(choice in ("Keep", "Remove"), f"Unresolved main decision at {where}")
            decisions[cid] = choice or "Blank"
            locations[cid] = where
            count[decisions[cid]] += 1
        qc.require(not expected, f"Missing {len(expected)} records from {sheet}")
        counts[sheet] = {name: count[name] for name in (*qc.DECISIONS, "Blank")}
    qc.require(counts["Main_Review"]["Remove"] == 224, "Main removal count differs from the reviewed 224")
    return decisions, locations, counts


def prepare(root):
    """Verify the private review against pinned QC235 sources and the active manifest."""
    root = Path(root)
    pool = qc.load_pool(root)
    workbook = (root / qc.WORKBOOK).read_bytes()
    decisions, locations, counts = manual_review(workbook, pool)
    main, reserve = pool["main"], pool["reserve"]
    # Older logs are cumulative. Verify the prefixes instead of counting them twice.
    for n in (175, 211, 225):
        path = root / "data/cleaned" / f"main_qc_removed_{n}.csv"
        with path.open(encoding="utf-8-sig", newline="") as f:
            qc.require(list(csv.DictReader(f, strict=True)) == pool["rejected"][:n],
                       f"QC{n} differs from the cumulative log")
    rejected = []
    for i, row in enumerate(pool["rejected"]):
        source = "rejected" if i < 230 else "repeats"
        rejected.append((row, qc.INPUTS[source] + "#" + str(2 + (i if i < 230 else i - 230))))
    for r in main + reserve:
        cid = r["comment_id"]
        if decisions.get(cid) == "Remove":
            rejected.append((r, locations[cid]))
    keep_main = [r for r in main if decisions.get(r["comment_id"], "Keep") == "Keep"]
    keep_reserve = [r for r in reserve if decisions[r["comment_id"]] == "Keep"]
    pending = [r["comment_id"] for r in reserve if decisions[r["comment_id"]] in ("Blank", "Unsure")]
    approved = keep_main + keep_reserve
    rejected_ids = {r["comment_id"] for r, origin in rejected}
    rejected_texts = {qc.key(r["text"]) for r, origin in rejected}
    ids = {r["comment_id"] for r in approved}
    keys = {qc.key(r["text"]) for r in approved}
    qc.require(len(rejected_ids) == len(rejected) and "" not in rejected_texts, "Invalid cumulative exclusions")
    qc.require(len(ids) == len(keys) == len(approved), "Duplicates among preserved comments")
    qc.require(ids.isdisjoint(rejected_ids) and keys.isdisjoint(rejected_texts), "Approved/rejected conflict")
    qc.require(len(keep_main) + counts["Main_Review"]["Remove"] == qc.TARGET, "Main count mismatch")
    qc.require(all(qc.valid_source(r, pool["videos"]) for r in approved), "Invalid approved source")
    used = Counter(r["video_id"] for r in approved)
    qc.require(max(used.values()) <= LIMIT, "Preserved data already exceeds the per-video limit")
    capacity = {topic: sum(LIMIT - used[v] for v, (t, _) in pool["videos"].items() if t == topic)
                for topic in TARGETS}
    qc.require(all(capacity[t] >= n for t, n in TARGETS.items()), "Insufficient manifest capacity")
    stats = {
        "decisions": counts,
        "preserved_main": len(keep_main), "approved_reserves": len(keep_reserve),
        "preserved_total": len(approved), "additional_keeps_needed": max(0, qc.TARGET - len(approved)),
        "retained_view_update_review_rows": [
            i for i, r in enumerate(main, 2)
            if r["comment_id"] in ids and exclusion(r["text"]) == "view count update"
        ],
        "pending_reserve_cells": [locations[k] for k in pending],
        "rejected_ids": len(rejected_ids), "rejected_text_keys": len(rejected_texts),
        "manifest_videos": len(pool["videos"]), "available_slots": capacity,
        "manual_workbook_sha256": sha(workbook), "inputs_sha256": qc.SHA256,
        "pilot_overlap": qc.PILOT_STATUS,
    }
    inventory = {
        "summary": stats,
        "preserved_main_ids": [r["comment_id"] for r in keep_main],
        "approved_reserve_ids": [r["comment_id"] for r in keep_reserve],
        "pending_reserve_ids": pending,
        "normalization": "Collapse whitespace, strip, Unicode NFKC, casefold",
        "rejections": [{"comment_id": r["comment_id"], "normalized_text": qc.key(r["text"]),
                        "source": source} for r, source in rejected],
    }
    # Also block previously encountered raw comments, including unselected and pending ones.
    prior = main + reserve + pool["raw"]
    return dict(root=root, pool=pool, used=used, stats=stats, inventory=inventory,
                reject_ids=rejected_ids, reject_keys=rejected_texts,
                prior_ids={r["comment_id"] for r in prior}, prior_keys={qc.key(r["text"]) for r in prior})


def save_inventory(state):
    """Keep each review revision separate. Never modify a prior inventory."""
    data = as_json(state["inventory"])
    path = state["root"] / "data/qc" / f"supplementary_baseline_{sha(data)[:12]}.json"
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(data)
    qc.require(path.read_bytes() == data, "Inventory conflict. Preserve the existing file and investigate.")
    return path


def show_plan(state):
    s = state["stats"]
    print("Manual decisions", s["decisions"])
    print("Preserved main / reserves / new approvals needed",
          s["preserved_main"], s["approved_reserves"], s["additional_keeps_needed"])
    print("Pending reserve decisions excluded", s["pending_reserve_cells"])
    print("Retained view-count matches (QC235 CSV rows, unchanged)", s["retained_view_update_review_rows"])
    print("Rejected IDs / unique text keys", s["rejected_ids"], s["rejected_text_keys"])
    print("Pilot overlap", s["pilot_overlap"])
    print("Topic                       Slots   Target")
    for topic, target in TARGETS.items():
        print(f'{topic:26} {s["available_slots"][topic]:6} {target:8}')
    print("Capacity is based on retained comments. Live availability is unknown.")

# Evaluate on temporary comparison strings only. Keep the API text intact.
FACE = re.compile(r"(?>[:;=8x][-^'~]?(?:[)(\[\]/\\|]+|[vdpo3]+)|[tq][._^-][tq]|"
                  r"\^[-._]*\^|<3+|[-._]+|[o0][._-][o0]|[=;~:]+|\s)+")
LINK = re.compile(r"(?:https?://|www\.)\S+|(?:[\w-]+\.)+(?:com|net|org|vn|be|io|me|tv)(?:/\S*)?")
COUNTER = re.compile(r"\d+(?:[.,]\d+)*\s*(?:triệu|tr|nghìn|ngàn|k|m|views?|lượt xem)\b")
TALLY_WORDS = set(("m k tr triệu nghìn ngàn lượt xem views view tăng thêm giảm đã đạt chốt tháng tuần ngày "
                   "từ mai qua nay hôm qua hqua hqu hq so với vs trc trước sau rồi r mới hiện tại còn "
                   "cập nhật và cb thui cột mốc").split())


def view_update(text):
    # Clear numerical reports and repeated tally templates. Keep substantive discussion of views.
    if not COUNTER.search(text):
        return bool(re.fullmatch(r"\d+tr\d+", text))
    if re.fullmatch(r"\d+k\s+rồi ngon[.! ]*", text):
        return True
    if re.fullmatch(r"ch[úủ]c mừng .{1,70}đạt cột mốc \d+ triệu(?: lượt xem| views?)?[.! ]*", text):
        return True
    words = re.findall(r"[^\W\d_]+", text)
    return (all(word in TALLY_WORDS or re.fullmatch("r[ồôòo]+i+", word) for word in words)
            and bool(re.search(r"\d\s*(?:m|tr|triệu|views?|lượt xem)\b|[+]\d+\s*k\b", text)))


def exclusion(text):
    simple = qc.key(text)
    if not simple:
        return "empty"
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", text) or len(text) > 32767:
        return "invalid spreadsheet text"
    # Check URLs before removing faces so that a scheme such as https:// stays intact.
    plain = emoji.replace_emoji(simple, replace=" ").strip()
    visible = "".join(c for c in plain if unicodedata.category(c) != "Cf").strip()
    if not visible or not any(c.isalnum() for c in visible):
        return "emoji or symbols only"
    if all(LINK.fullmatch(t) for t in visible.split()):
        return "URL only"
    if qc.TIMESTAMP.fullmatch(visible):
        return "timestamp only"
    if FACE.fullmatch(visible) or not qc.without_cues(simple):
        return "emoticon only"
    if view_update(visible):
        return "view count update"
    letters = [c for c in visible if c.isalpha()]
    if not letters:
        return "no letters"
    if not any("LATIN" in unicodedata.name(c, "") for c in letters):
        return "no Latin letters"
    # Only exclude strongly English text. Ambiguous and mixed-language records go to review.
    tokens = set(qc.words(visible))
    english = {"the", "this", "that", "and", "was", "you", "your", "are", "is", "have",
               "love", "for", "with", "song", "from", "what", "why", "how", "but", "it"}
    if (not qc.VI_MARKS.search(visible)
            and len(tokens & english) >= 3 and tokens <= english | {
                "a", "i", "to", "so", "of", "in", "music", "video", "best", "good", "great",
                "really", "very", "beautiful", "nice", "amazing", "like", "much", "my", "me"}):
        return "English only"
    return None


def review_flags(rows, pool):
    """Screen for review after selection so flags never influence the sampling order."""
    prior_grams = set()
    for r in pool["raw"] + pool["rejected"]:
        prior_grams.update(qc.passage_keys(r["text"]))
    matches = Counter(gram for r in rows for gram in qc.passage_keys(r["text"]))
    for r in rows:
        text = r["text"]
        k = qc.key(text)
        flags = qc.inspect_row(r, pool)
        grams = qc.passage_keys(text)
        if grams & prior_grams or any(matches[g] > 1 for g in grams):
            flags.append("Repeated passage. Check for copied lyrics, spam or quotations")
        if (r["topic"] == "music" and (len(text.splitlines()) >= 4 or len(text.split()) >= 45)
                or re.search(r"\b(?:lyric[s]?|điệp khúc|verse|chorus|lời bài hát)\b", k)):
            flags.append("Possible lyrics or transcript")
        if re.search(r"\b(?:zalo|zαlσ|hotline|sđt|liên hệ|telegram|gmail|chuyển khoản|ngân hàng)\b", k):
            flags.append("Check for personal or contact information")
        if re.search(r"\b(?:khuyến mãi|ủng hộ|đặt hàng|follow|sale|nhấn đăng|quà tặng|mã giới thiệu|"
                     r"subscribe|kiếm tiền|mua hàng|cá cược|tài xỉu|bán hàng|inbox|shop)\b", k):
            flags.append("Check for promotion or solicitation")
        if not qc.VI_MARKS.search(k):
            flags.append("Confirm Vietnamese meaning, including slang and code-mixing")
        r["review_reason"] = "\n".join(dict.fromkeys(flags)) or "Confirm language and suitability"


class FetchProblem(Exception):
    """Safe summary of a transport failure, with no request URL or API credentials."""

    def __init__(self, reason, fatal=False):
        super().__init__(reason)
        self.fatal = fatal


def live_fetcher(root):
    """The only credential and network boundary. Called only after explicit opt-in."""
    import os
    from dotenv import dotenv_values
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    secret = os.environ.get("YOUTUBE_API_KEY") or dotenv_values(root / ".env").get("YOUTUBE_API_KEY")
    qc.require(secret, "Configure YOUTUBE_API_KEY in the project .env before live collection")
    try:
        client = build("youtube", "v3", developerKey=secret, cache_discovery=False, static_discovery=True)
    except Exception:
        raise RuntimeError("Could not initialize the YouTube client. Check the local installation.") from None

    def fetch(video, order, token):
        try:
            return client.commentThreads().list(
                part="snippet", videoId=video, order=order, pageToken=token,
                maxResults=100, textFormat="plainText",
                fields="nextPageToken,items(snippet(topLevelComment(id,snippet(videoId,textDisplay,textOriginal))))",
            ).execute(num_retries=2)
        except HttpError as exc:
            status = exc.resp.status
            msg = exc.content.lower()
            if any(x in msg for x in (b"quotaexceeded", b"dailylimitexceeded", b"ratelimitexceeded")):
                raise FetchProblem("quota or rate limit", True) from None
            if b"commentsdisabled" in msg or status == 404:
                raise FetchProblem("comments disabled or video unavailable") from None
            raise FetchProblem(f"HTTP {status}", True) from None
        except Exception:
            raise FetchProblem("connection or client failure", True) from None
    return fetch


def pages(video, order, fetch, log):
    token, seen_tokens = None, set()
    for _ in range(MAX_PAGES):
        log["requests"] += 1
        try:
            page = fetch(video, order, token)
        except FetchProblem as exc:
            log["status"] = str(exc)
            if exc.fatal:
                raise
            return
        for item in page.get("items", []):
            comment = item.get("snippet", {}).get("topLevelComment", {})
            snippet = comment.get("snippet", {})
            log["inspected"] += 1
            if snippet.get("videoId", video) != video:
                log["excluded"]["unexpected video ID"] += 1
                continue
            text = snippet.get("textOriginal") or snippet.get("textDisplay") or ""
            yield comment.get("id", ""), text
        token = page.get("nextPageToken")
        if not token or token in seen_tokens:
            log["status"] = "repeated page token" if token else "exhausted"
            return
        seen_tokens.add(token)
    log["status"] = "page limit"


def collect(state, fetch):
    pool = state["pool"]
    manifest = pool["videos"]
    logs = {v: dict(topic=t, preserved=state["used"][v], added=0, requests=0, inspected=0,
                    excluded=Counter(), status="unused") for v, (t, _) in manifest.items() if t in TARGETS}
    rows, ids, keys = [], set(), set()
    stopped = None
    try:
        for topic, target in TARGETS.items():
            # A generator per video keeps its partially consumed page while switching sources.
            streams = {v: pages(v, manifest[v][1], fetch, info) for v, info in logs.items()
                       if info["topic"] == topic and info["preserved"] < LIMIT}
            for _ in range(target):
                while streams:
                    # Least represented video first. Manifest order breaks ties.
                    v = min(streams, key=lambda x: logs[x]["preserved"] + logs[x]["added"])
                    info = logs[v]
                    info["status"] = "sampled"
                    for cid, text in streams[v]:
                        k = qc.key(text)
                        if not cid or not cid.strip():
                            reason = "missing ID"
                        elif cid in state["reject_ids"]:
                            reason = "rejected ID"
                        elif k and k in state["reject_keys"]:
                            reason = "rejected text"
                        elif cid in state["prior_ids"] or cid in ids:
                            reason = "prior or duplicate ID"
                        elif k and (k in state["prior_keys"] or k in keys):
                            reason = "prior or duplicate text"
                        else:
                            reason = exclusion(text)
                        if reason:
                            info["excluded"][reason] += 1
                            continue
                        rows.append(dict(comment_id=cid, text=text, video_id=v,
                                         video_link="https://www.youtube.com/watch?v=" + v,
                                         topic=topic, sampling_order=manifest[v][1]))
                        ids.add(cid)
                        keys.add(k)
                        info["added"] += 1
                        if info["preserved"] + info["added"] == LIMIT:
                            info["status"] = "cap reached"
                            del streams[v]
                        break
                    else:
                        del streams[v]
                        continue
                    break
                else:
                    break
    except FetchProblem as exc:
        stopped = str(exc)
    review_flags(rows, pool)
    return rows, logs, stopped

def validate(state, rows):
    ids = {r["comment_id"] for r in rows}
    keys = {qc.key(r["text"]) for r in rows}
    qc.require(len(ids) == len(keys) == len(rows) <= sum(TARGETS.values()), "Invalid size or duplicate")
    qc.require(ids.isdisjoint(state["reject_ids"] | state["prior_ids"]), "Historical ID overlap")
    qc.require(keys.isdisjoint(state["reject_keys"] | state["prior_keys"]), "Historical text overlap")
    topics = Counter(r["topic"] for r in rows)
    qc.require(all(n <= TARGETS.get(t, 0) for t, n in topics.items()), "Unexpected topic or target overrun")
    used = state["used"] + Counter(r["video_id"] for r in rows)
    qc.require(max(used.values()) <= LIMIT, "Combined video cap exceeded")
    for row in rows:
        qc.require(qc.valid_source(row, state["pool"]["videos"]) and row["comment_id"].strip()
                   and not exclusion(row["text"]) and row["review_reason"], "Invalid candidate")
    return topics


def review_workbook(rows, state, topics):
    wb = Workbook()
    ws = wb.active
    ws.title = REVIEW
    summary = wb.create_sheet("Summary")
    navy, teal = "173453", "006F72"
    wb.properties.creator = "FYP research project"

    def put(sheet, i, j, value, bg, fg="19384A", bold=False):
        c = sheet.cell(i, j)
        c.value = value
        if isinstance(value, str):
            c.data_type = "s"  # Including comments beginning with =, +, - or @.
            c.number_format = "@"
        c.fill = PatternFill("solid", fgColor=bg)
        c.font = Font(name="Calibri", size=11, color=fg, bold=bold)
        c.alignment = Alignment(vertical="center", horizontal="left", indent=1, wrap_text=True)
        return c

    for sheet in (ws, summary):
        sheet.sheet_view.showGridLines = False
        sheet.sheet_properties.tabColor = teal
    ws.sheet_view.zoomScale = 80
    ws.freeze_panes = "C2"
    widths = (31, 64, 29, 22, 45, 30, 18, 36)
    for j, (field, width) in enumerate(zip(qc.COLUMNS, widths), 1):
        ws.column_dimensions[chr(64+j)].width = width
        put(ws, 1, j, field, navy if j < 7 else teal, "FFFFFF", True)
    ws.row_dimensions[1].height = 32
    for i, row in enumerate(rows, 2):
        action = "Review language, relevance and privacy"
        lines = 3
        for j, field in enumerate(qc.COLUMNS, 1):
            text = action if j == 6 else row.get(field)
            cell = put(ws, i, j, text, "FFF1C9" if j >= 7 else ("EFF5FA" if i % 2 else "FFFFFF"))
            if j == 3:
                cell.hyperlink = row["video_link"]
                cell.font = Font(name="Calibri", size=10, color="105FA0", underline="single")
            lines = max(lines, sum(max(1, len(textwrap.wrap(s, int(widths[j-1]*.8))))
                                   for s in (text or "").split("\n")))
        ws.row_dimensions[i].height = min(405, 16 * lines + 14)
    end = len(rows) + 1
    ws.auto_filter.ref = f"A1:H{end}"
    dv = DataValidation(type="list", formula1='"Keep,Remove,Unsure"', allow_blank=True,
                        showDropDown=False, showErrorMessage=True, errorStyle="stop")
    dv.error = "Select Keep, Remove or Unsure."
    ws.add_data_validation(dv)
    dv.add(f"G2:G{end}")
    summary.column_dimensions["A"].width = 40
    summary.column_dimensions["B"].width = 56
    area = f"'{REVIEW}'!G2:G{end}"
    summary_rows = [
        ("Supplementary collection", "Manual quality review"),
        ("Instructions", "Review all rows. Edit the yellow columns G and H only. Keep this workbook private."),
        ("Already retained", state["stats"]["preserved_total"]),
        ("Additional approvals needed", state["stats"]["additional_keeps_needed"]),
        ("New candidates", len(rows)), *[(t, topics[t]) for t in TARGETS],
        *[(d, f'=COUNTIF({area},"{d}")') for d in qc.DECISIONS],
        ("Blank", f"=COUNTBLANK({area})"),
        ("Remaining shortfall", "=MAX(0,B4-B9)"),
        ("Pilot overlap", qc.PILOT_STATUS),
    ]
    for i, (label, value) in enumerate(summary_rows, 1):
        for j, val in enumerate((label, value), 1):
            c = put(summary, i, j, val, navy if i == 1 else ("EFF5FA" if i % 2 else "FFFFFF"),
                    "FFFFFF" if i == 1 else "19384A", i == 1 or j == 1)
            if j == 2 and 9 <= i <= 13:
                c.number_format = "0"
                c.data_type = "f"
        summary.row_dimensions[i].height = 46 if i == 2 else 28
    stream = io.BytesIO()
    wb.save(stream)
    result = stream.getvalue()
    check = load_workbook(io.BytesIO(result))[REVIEW]
    qc.require(check.max_row == end and len(check.data_validations.dataValidation) == 1, "Workbook shape")
    for cells, row in zip(check.iter_rows(min_row=2), rows):
        qc.require(all(c.data_type != "f" for c in cells) and cells[1].data_type == "s"
                   and all(c.value == row[k] for c, k in zip(cells[:5], qc.COLUMNS[:5]))
                   and all(c.value is None for c in cells[6:]), "Workbook did not round-trip")
    return result


def payloads(state, rows, logs, stopped):
    topics = validate(state, rows)
    qc.require(bool(rows), f"No eligible comments. No files written. Status: {stopped or 'sources exhausted'}")
    sheet = review_workbook(rows, state, topics)
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
    writer.writeheader()
    writer.writerows(rows)
    data = stream.getvalue().encode("utf-8-sig")
    check = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True))
    qc.require(check == rows, "CSV did not round-trip")
    excluded = Counter()
    for info in logs.values():
        excluded.update(info["excluded"])
    qc.require(sum(x["inspected"] for x in logs.values()) == len(rows) + sum(excluded.values()),
               "Supplementary counters disagree")
    report = {
        **state["stats"], "generated_utc": datetime.now(timezone.utc).isoformat(),
        "manifest": "data/video_manifest_main.csv", "cap_per_video": LIMIT,
        "cap_basis": "Retained main and approved reserves plus every new candidate",
        "baseline_sha256": sha(as_json(state["inventory"])),
        "selection": "Lowest combined count within each topic, ties by manifest position. Top-level comments only.",
        "targets": TARGETS, "collected_by_topic": {t: topics[t] for t in TARGETS},
        "remaining_by_topic": {t: n-topics[t] for t, n in TARGETS.items()},
        "candidate_count": len(rows), "awaiting_manual_review": len(rows),
        "minimum_shortfall_if_all_kept": max(0, state["stats"]["additional_keeps_needed"]-len(rows)),
        "stop_reason": stopped or ("targets reached" if len(rows) == sum(TARGETS.values())
                                   else "one or more topics exhausted or page-limited"),
        "excluded": dict(excluded), "source_statistics": logs, "page_limit_per_video": MAX_PAGES,
        "combined_counts_by_video": dict(state["used"] + Counter(r["video_id"] for r in rows)),
        "screening": "Language, spam, personal information and reuse are heuristic. Review all candidates.",
        "candidates_sha256": sha(data), "initial_workbook_sha256": sha(sheet),
    }
    return dict(zip(OUTPUTS, [sheet, data, as_json(report)]))


def available_outputs(root):
    conflicts = [name for name in OUTPUTS if (root / name).exists()]
    if conflicts:
        raise FileExistsError(f"Existing supplementary outputs protected. No collection started: {conflicts}")


def run_live(state):
    root = state["root"]
    available_outputs(root)
    # Revalidate after any edits made between notebook cells.
    qc.require(prepare(root)["inventory"] == state["inventory"], "Inputs changed. Restart from preflight.")
    rows, logs, stopped = collect(state, live_fetcher(root))
    exports = payloads(state, rows, logs, stopped)
    qc.require(sha((root / qc.WORKBOOK).read_bytes()) == state["stats"]["manual_workbook_sha256"],
               "Manual review changed during collection")
    for name, data in exports.items():
        path = root / name
        with path.open("xb") as stream:
            stream.write(data)
        qc.require(sha(path.read_bytes()) == sha(data), f"Write verification failed for {name}")
    report = json.loads(exports[OUTPUTS[2]])
    print("Collected", report["collected_by_topic"], "|", report["stop_reason"])
    print("Review", len(rows), "new records in", OUTPUTS[0])
