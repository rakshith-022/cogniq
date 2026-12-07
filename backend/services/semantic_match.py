"""
COGNIQ - Semantic Answer Matching

Grades subjective answers by MEANING rather than exact wording, so a student
who phrases a correct concept differently from the reference answer isn't
unfairly marked wrong.

TWO BACKENDS, chosen automatically at import time:

  1. Sentence embeddings (sentence-transformers, model 'all-MiniLM-L6-v2'),
     used when the package is installed. This is a real semantic
     understanding of the text - it captures synonymy and paraphrase, not
     just shared vocabulary, so "processes are isolated" and "processes run
     independently" score as similar even though they share almost no words.

  2. TF-IDF + cosine similarity, used as an automatic fallback when
     sentence-transformers isn't installed (or its model can't be
     downloaded - it needs an internet connection to huggingface.co the
     first time it runs). This is real semantic matching too, not exact
     string comparison, but it works at the level of shared vocabulary
     rather than meaning: it has a documented, demonstrable weakness where
     an answer that repeats the right keywords without saying anything can
     score similarly to - or even higher than - a genuine paraphrase that
     uses almost entirely different words for the same idea. This is not
     hidden; BACKEND is exposed below so the active mode is introspectable,
     and both modes are tested in demonstrate.py in this same folder.

To get the stronger embedding backend: `pip install sentence-transformers`
in the backend's venv, then restart the server. No code change needed - the
import at the top of this file detects it automatically. This requires
internet access the first time (to download the model, ~90MB), after which
it's cached locally and works offline.
"""
from typing import List, Tuple
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

BACKEND = "tfidf"          # overwritten below if the embedding backend loads
_embedder = None            # lazily loaded on first real use, not at import time

try:
    from sentence_transformers import SentenceTransformer
    _SENTENCE_TRANSFORMERS_AVAILABLE = True
except ImportError:
    _SENTENCE_TRANSFORMERS_AVAILABLE = False


def _get_embedder():
    """
    Lazily loads the embedding model on first real use rather than at import
    time - this keeps `import services.semantic_match` fast and side-effect
    free (no network call, no model load) for every request that doesn't
    actually need it, and means a machine with the package installed but no
    internet connection yet (model not cached) doesn't break at startup -
    only the first grading call pays that cost, and if it fails, we fall back
    to TF-IDF for that call rather than crashing the request.
    """
    global _embedder, BACKEND
    if _embedder is not None:
        return _embedder
    if not _SENTENCE_TRANSFORMERS_AVAILABLE:
        return None
    try:
        _embedder = SentenceTransformer("all-MiniLM-L6-v2")
        BACKEND = "sentence-embeddings"
        return _embedder
    except Exception:
        # Package installed but model couldn't be downloaded/loaded (e.g. no
        # internet on first run). Stay on TF-IDF rather than failing grading.
        return None


def _clean(text: str) -> str:
    return (text or "").strip().lower()


def _best_match_tfidf(student_answer: str, reference_answers: List[str]) -> float:
    corpus = reference_answers + [student_answer]
    try:
        vectorizer = TfidfVectorizer(stop_words="english")
        matrix = vectorizer.fit_transform(corpus)
    except ValueError:
        return 0.0
    ref_vectors = matrix[:-1]
    student_vector = matrix[-1]
    sims = cosine_similarity(student_vector, ref_vectors)[0]
    return float(max(sims)) if len(sims) else 0.0


def _best_match_embeddings(student_answer: str, reference_answers: List[str]) -> float:
    embedder = _get_embedder()
    ref_vecs = embedder.encode(reference_answers, normalize_embeddings=True)
    student_vec = embedder.encode([student_answer], normalize_embeddings=True)
    sims = cosine_similarity(student_vec, ref_vecs)[0]
    return float(max(sims)) if len(sims) else 0.0


def best_match_score(student_answer: str, reference_answers: List[str]) -> float:
    """
    Returns the highest similarity (0.0-1.0) between the student's answer and
    any one of the acceptable reference answers, using whichever backend is
    active (see BACKEND).
    """
    student_answer = _clean(student_answer)
    reference_answers = [r for r in (reference_answers or []) if _clean(r)]

    if not student_answer or not reference_answers:
        return 0.0

    if _get_embedder() is not None:
        try:
            return _best_match_embeddings(student_answer, reference_answers)
        except Exception:
            pass  # fall through to TF-IDF if something goes wrong mid-request

    return _best_match_tfidf(student_answer, reference_answers)


def grade_subjective(student_answer: str, reference_answers: List[str],
                      full_credit_threshold: float = 0.75,
                      partial_credit_threshold: float = 0.45) -> Tuple[float, float]:
    """
    Returns (similarity_score, credit_fraction).
    credit_fraction in [0, 0.5, 1.0] - full / partial / no credit -
    a simple, explainable banding a teacher can understand and override.
    """
    score = best_match_score(student_answer, reference_answers)
    if score >= full_credit_threshold:
        return score, 1.0
    elif score >= partial_credit_threshold:
        return score, 0.5
    else:
        return score, 0.0
