"""
COGNIQ - Peer Similarity (Collusion) Detection

AI-dependency scoring answers "did this student write this themselves?".
It does NOT answer "did two students submit the same thing?". Those are
different problems with different evidence, and a platform that only does the
first has an obvious hole: two students sharing answers with each other
produce perfectly normal typing behaviour and would both score LOW on
dependency.

This module closes that hole by comparing every pair of submissions for the
same exam and flagging pairs that are suspiciously alike.

TWO DIFFERENT COMPARISONS, because prose and code need different treatment:

  Subjective answers -> TF-IDF cosine similarity.
      Reused for consistency with the semantic grader. High similarity between
      two students is meaningful in a way that similarity to the reference
      answer is not - everyone is aiming at the same correct content, so
      matching the reference is expected, but matching each OTHER word-for-word
      is not.

  Code answers -> token-normalised fingerprint overlap (a simplified Winnowing
      / MOSS-style approach). Variable names, whitespace, and comments are
      stripped before comparison, so renaming `total` to `sum` and reformatting
      does not disguise a copy. This is the single most common way students
      try to hide copied code, and plain text diffing misses it entirely.

IMPORTANT CAVEAT to state in your report:
    For short or highly constrained answers, high similarity is EXPECTED and
    means nothing. There are only so many ways to write a three-line factorial
    function. This module therefore ignores answers below a minimum length,
    and the teacher sees the matched pair side by side rather than a bare
    percentage, so they can judge whether the similarity is meaningful.
"""
import re
import hashlib
from typing import List, Dict, Tuple

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


# Answers shorter than this are skipped: short answers collide by chance.
MIN_CHARS_PROSE = 120
MIN_CHARS_CODE = 80

# Pair flagged for teacher attention at or above this similarity.
FLAG_THRESHOLD = 0.75

# k-gram size for code fingerprinting.
KGRAM = 5


# ---------------------------------------------------------------------------
# Code normalisation + fingerprinting
# ---------------------------------------------------------------------------
_COMMENT_PATTERNS = [
    r"//[^\n]*",            # C/C++/Java/JS line comments
    r"#[^\n]*",             # Python/shell line comments
    r"/\*.*?\*/",           # C-style block comments
    r'""".*?"""',           # Python docstrings
    r"'''.*?'''",
]

# Language keywords are kept as-is; everything else identifier-like becomes a
# generic token, which is what defeats simple renaming.
_KEYWORDS = {
    "if", "else", "elif", "for", "while", "return", "def", "class", "int", "long",
    "float", "double", "char", "void", "public", "private", "static", "final",
    "import", "from", "include", "using", "namespace", "std", "const", "let",
    "var", "function", "new", "delete", "try", "catch", "except", "finally",
    "break", "continue", "switch", "case", "default", "struct", "typedef",
    "printf", "scanf", "cout", "cin", "print", "input", "true", "false", "null",
    "None", "True", "False", "main", "string", "bool", "in", "range", "len",
}


def normalise_code(code: str) -> List[str]:
    """Strips comments/whitespace and replaces identifiers with a generic token."""
    text = code or ""
    for pattern in _COMMENT_PATTERNS:
        text = re.sub(pattern, " ", text, flags=re.DOTALL)

    tokens = re.findall(r"[A-Za-z_][A-Za-z_0-9]*|\d+|[^\sA-Za-z_0-9]", text)

    out = []
    for tok in tokens:
        if tok in _KEYWORDS:
            out.append(tok)
        elif re.match(r"^[A-Za-z_]", tok):
            out.append("ID")        # any identifier -> ID
        elif tok.isdigit():
            out.append("NUM")       # any literal number -> NUM
        else:
            out.append(tok)         # operators/punctuation kept
    return out


def _fingerprints(tokens: List[str], k: int = KGRAM) -> set:
    """Hashed k-grams of the normalised token stream."""
    if len(tokens) < k:
        return set()
    grams = set()
    for i in range(len(tokens) - k + 1):
        gram = " ".join(tokens[i:i + k])
        grams.add(hashlib.md5(gram.encode()).hexdigest()[:12])
    return grams


def code_similarity(code_a: str, code_b: str) -> float:
    """Jaccard overlap of normalised-code fingerprints, 0.0-1.0."""
    fa = _fingerprints(normalise_code(code_a))
    fb = _fingerprints(normalise_code(code_b))
    if not fa or not fb:
        return 0.0
    return len(fa & fb) / len(fa | fb)


# ---------------------------------------------------------------------------
# Prose similarity
# ---------------------------------------------------------------------------
def prose_similarity_matrix(texts: List[str]) -> List[List[float]]:
    """Pairwise TF-IDF cosine similarity for a list of answers."""
    cleaned = [(t or "").strip().lower() for t in texts]
    if len([c for c in cleaned if c]) < 2:
        return [[0.0] * len(texts) for _ in texts]
    try:
        vec = TfidfVectorizer(stop_words="english")
        matrix = vec.fit_transform(cleaned)
        return cosine_similarity(matrix).tolist()
    except ValueError:
        return [[0.0] * len(texts) for _ in texts]


# ---------------------------------------------------------------------------
# Exam-level analysis
# ---------------------------------------------------------------------------
def analyse_question(question_id: int, question_type: str,
                      entries: List[Dict]) -> List[Dict]:
    """
    entries: [{"submission_id": int, "student_name": str, "answer_text": str}]
    Returns flagged pairs for this one question.
    """
    min_chars = MIN_CHARS_CODE if question_type == "coding" else MIN_CHARS_PROSE
    usable = [e for e in entries if len((e.get("answer_text") or "").strip()) >= min_chars]
    if len(usable) < 2:
        return []

    pairs = []

    if question_type == "coding":
        # Normalise + fingerprint each answer ONCE (O(n)), then compare the
        # precomputed sets pairwise (O(n^2) but cheap set ops). Recomputing the
        # fingerprints inside the pair loop made this O(n^2) in *parsing* work,
        # which is what hurts on a 300-student exam.
        prints = [_fingerprints(normalise_code(e["answer_text"])) for e in usable]
        for i in range(len(usable)):
            if not prints[i]:
                continue
            for j in range(i + 1, len(usable)):
                if not prints[j]:
                    continue
                sim = len(prints[i] & prints[j]) / len(prints[i] | prints[j])
                if sim >= FLAG_THRESHOLD:
                    pairs.append(_pair(question_id, usable[i], usable[j], sim, "code_fingerprint"))
    else:
        texts = [e["answer_text"] for e in usable]
        matrix = prose_similarity_matrix(texts)
        for i in range(len(usable)):
            for j in range(i + 1, len(usable)):
                sim = matrix[i][j]
                if sim >= FLAG_THRESHOLD:
                    pairs.append(_pair(question_id, usable[i], usable[j], sim, "tfidf_cosine"))

    return pairs


def _pair(question_id, a, b, sim, method) -> Dict:
    return {
        "question_id": question_id,
        "method": method,
        "similarity": round(float(sim), 3),
        "a_submission_id": a["submission_id"],
        "a_student": a["student_name"],
        "a_answer": a["answer_text"],
        "b_submission_id": b["submission_id"],
        "b_student": b["student_name"],
        "b_answer": b["answer_text"],
    }


def analyse_exam(questions: List[Dict]) -> Dict:
    """
    questions: [{"question_id", "type", "prompt", "entries": [...]}]
    Returns {"pairs": [...], "by_student": {submission_id: max_similarity}}
    """
    all_pairs = []
    for q in questions:
        all_pairs.extend(analyse_question(q["question_id"], q["type"], q["entries"]))

    all_pairs.sort(key=lambda p: p["similarity"], reverse=True)

    by_student: Dict[int, float] = {}
    for p in all_pairs:
        for sid in (p["a_submission_id"], p["b_submission_id"]):
            by_student[sid] = max(by_student.get(sid, 0.0), p["similarity"])

    return {"pairs": all_pairs, "by_student": by_student}
