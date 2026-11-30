"""Local, access-filtered retrieval using term weights and corpus word association."""
import math
import re
from collections import Counter, defaultdict

WORDS = re.compile(r"[^\W_]+", re.UNICODE)
STOPWORDS = frozenset(
    "a an and are as at be by for from in is it of on or that the this to with "
    "את על של עם או היא הוא גם אם זה זו כי מה לא כל אל".split()
)


def tokens(text):
    for match in WORDS.finditer(text.casefold()):
        token = match.group()
        if 1 < len(token) <= 64 and token not in STOPWORDS:
            yield token


def index_terms(title, content):
    counts = Counter(tokens(content))
    counts.update({term: count * 4 for term, count in Counter(tokens(title)).items()})
    return [(term, 1 + math.log(count)) for term, count in counts.most_common(256)]


def rank(rows, query, limit):
    """Expand query through co-occurring terms in the authorized candidate corpus."""
    query_terms = set(tokens(query))
    if not query_terms:
        return []
    postings = defaultdict(dict)
    docs = defaultdict(dict)
    for doc_id, term, weight in rows:
        postings[term][doc_id] = weight
        docs[doc_id][term] = weight

    def idf(term):
        return 1 + math.log((1 + len(docs)) / (1 + len(postings[term])))

    direct = Counter()
    for term in sorted(query_terms):
        for doc_id, weight in postings[term].items():
            direct[doc_id] += weight * idf(term)
    if not direct:
        return []

    # Only expand through terms shared by two or more authorized documents.
    associated = Counter()
    for doc_id, relevance in direct.most_common(3):
        for term, weight in docs[doc_id].items():
            if term not in query_terms and 2 <= len(postings[term]) < len(docs):
                associated[term] += weight * idf(term) * relevance
    related = Counter()
    for term, association in associated.most_common(8):
        for doc_id, weight in postings[term].items():
            related[doc_id] += weight * association
    ids = set(direct) | set(related)
    ordered = sorted(ids, key=lambda key: (-direct[key], -related[key], key))
    return [(key, "lexical" if key in direct else "contextual") for key in ordered[:limit]]
