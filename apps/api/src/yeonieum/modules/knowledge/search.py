"""Keyword ranking over library files, and the extractive summary used without the model."""

import re
import unicodedata

PII = re.compile(
    r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}|(?<!\d)(?:\d{2,3}[- .]\d{3,4}[- .]\d{4}|\d{8,13}|\d{6}-[1-8]\d{6})(?!\d)"
)
# C-22: receipts, individual spending and personal lists are never summarized, even when readable.
SENSITIVE_LABEL = re.compile(r"개인\s*정보|영수증|개별\s*지출|지출\s*결의|학생\s*명부|연락처\s*명단")
STOP_WORDS = set(
    """관련 대해 대한 알려 주세요 알려줘 알려주세요 어떻게 언제 어디 무엇 무슨 어떤 얼마 하나요 있나요 있어
    있어요 있니 있는지 있을까 있나 없어 없나요 뭔가요 뭐야 뭐 하면 해야 좀 자료 자료가 파일 문서 내용 요약
    요약해 요약해줘 찾아 찾아줘 보여 보여줘 정리 정리해줘 혹시 그거 이거 저거 됐어 했어 됐나 the is are how what when where""".split()
)
PARTICLES = re.compile(
    r"(에서부터|으로는|에서는|에게서|까지는|이라는|라는|부터|에서|으로|에게|까지|처럼|보다|에는|이랑|랑|은|는|이|가|을|를|에|와|과|도|의|로)$"
)


# Question endings: "신청하나요" should search for "신청".
ENDINGS = re.compile(
    r"(하나요|합니까|하려면|해야|하면|하는|하나|해요|인가요|인지|이에요|예요|나요|까요|가요|했나요|됐나요|되나요"
    # "등록할", "필요한", "확정된": a stem of two or more letters stays (strip() keeps "역할", "기한").
    r"|했어|해줘|할|한|된)$"
)


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def terms(question):
    words = set(re.findall(r"[가-힣a-z0-9]{2,}", normalize(question).casefold())) - STOP_WORDS
    return sorted({strip(strip(word, ENDINGS), PARTICLES) for word in words} - STOP_WORDS)


def strip(word, suffix):
    """Drop a particle or ending unless that leaves one letter: "가을" is not "가" + "을"."""
    stem = suffix.sub("", word)
    return stem if len(stem) > 1 else word


def sensitive(row):
    return bool(SENSITIVE_LABEL.search(normalize(f"{row['title']} {row['category']} {row['filename']}")))


def score(row, body, keywords, extra=()):
    """(question terms covered, extra terms covered, weight) or None.

    A file covering more of the question's own terms ranks first, wherever they appear: a form
    titled "학생간부 선거" must not outrank the minutes that actually give the "선거 일정". Extra
    terms are the model's suggestions (예산 -> 회계, 지출): they let a file that uses other words be
    found, but never put it ahead of one that matches the question itself. Among equal coverage,
    title hits weigh most, then the library labels, then how often the body mentions a term."""
    title = normalize(f"{row['title']} {row['filename'].rsplit('.', 1)[0]}").casefold()
    labels = normalize(
        " ".join(row[key] or "" for key in ("category", "event", "description", "folder_name", "org_name"))
    ).casefold()

    def weigh(term, factor):
        weight, points, hit = min(len(term), 6) * factor, 0, False
        if term in title:
            points, hit = 8 * weight, True
        elif term in labels:
            points, hit = 4 * weight, True
        if count := body.count(term):
            points, hit = points + weight * min(count, 5), True
        return points, hit

    total, own, found = 0, 0, 0
    for term in keywords:
        points, hit = weigh(term, 2)
        total, own = total + points, own + hit
    for term in extra:
        points, hit = weigh(term, 1)
        total, found = total + points, found + hit
    # A broad topic word alone is not evidence for a request with several specific terms.
    if not own + found or (len(keywords) >= 3 and own + found < 2):
        return None
    return own, found, total


def extra_terms(words, keywords):
    """The model's suggested words, cleaned like a question and without the question's own."""
    cleaned = terms(" ".join(word for word in words if isinstance(word, str) and len(word) <= 20))
    return [word for word in cleaned if word not in keywords and len(word) <= 10][:5]


def clip(text, limit):
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def around(text, keywords, limit=120):
    """A window of the line centred on its first matching term."""
    if len(text) <= limit:
        return text
    lowered = text.casefold()
    first = min((lowered.find(t) for t in keywords if t in lowered), default=0)
    start = max(0, min(first - limit // 3, len(text) - limit))
    return ("…" if start else "") + clip(text[start:], limit)


def matching_lines(lines, keywords, limit):
    """The lines mentioning the most terms, returned in document order."""
    ranked, seen = [], set()
    for index, (_, text) in enumerate(lines):
        lowered = text.casefold()
        hits = sum(1 for term in keywords if term in lowered)
        # Forms repeat the same line (a signature block per page); show it once.
        if hits and len(text) >= 6 and lowered not in seen:
            seen.add(lowered)
            ranked.append((-hits, index, text))
    chosen = sorted(ranked)[:limit]
    return [around(text, keywords) for _, _, text in sorted(chosen, key=lambda item: item[1])]


def extract_summary(lines, keywords, title=""):
    """No model: the opening paragraph plus the lines that mention the question's terms.
    A first line that only repeats the file's title says nothing new, so it is skipped."""
    same = normalize(title).replace(" ", "")
    lines = [line for line in lines if normalize(line[1]).replace(" ", "") != same] or lines
    paragraphs = [text for kind, text in lines if kind != "heading" and len(text) >= 15]
    overview = clip(paragraphs[0] if paragraphs else lines[0][1], 180)
    points = matching_lines(lines, keywords, 4)
    if not points:
        headings = [text.lstrip("# ").strip() for kind, text in lines if kind == "heading"]
        points = [clip(text, 120) for text in (headings[:5] if len(headings) >= 2 else paragraphs[1:5])]
    return {"overview": overview, "points": [p for p in points if p != overview], "answer": ""}
