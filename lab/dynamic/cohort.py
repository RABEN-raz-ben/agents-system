"""Deterministic generation, coverage and selection for public synthetic cases."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import PurePosixPath
import random
import re
import secrets

from .contract import Case, DIFFICULTIES, DIMENSIONS, LANGUAGES, PublicTask

GENERATOR_VERSION = "relay-dynamic-v1"
PROFILES = {"pr": 8, "quick": 6, "standard": 30, "deep": 90, "release": 300}
MAX_PUBLIC_BYTES = 65_536


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def families():
    from .artifact_cases import FAMILIES as artifacts
    from .reasoning import FAMILIES as reasoning
    from .research_cases import FAMILIES as research
    from .system_cases import FAMILIES as systems

    pool = tuple(sorted((*reasoning, *research, *artifacts, *systems), key=lambda family: family.number))
    numbers = {family.number for family in pool}
    if (len(numbers) != len(pool) or not set(range(1, 31)) <= numbers
            or len({family.slug for family in pool}) != len(pool)):
        raise ValueError("Invalid dynamic family catalog")
    return pool


def normalize_seed(seed=None):
    if seed is None:
        return secrets.token_hex(16)
    if not isinstance(seed, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", seed):
        raise ValueError("Seed must have 1–64 letters, digits, underscores or hyphens")
    return seed


def family_priority(family, paths, failures):
    changed = any(path == component or path.startswith(component.rstrip("/") + "/")
                  for path in paths for component in family.components)
    high_impact = family.number in {14, 15, 23, 26, 27, 29}
    return 8 * changed + 2 * min(failures.get(family.number, 0), 3) + high_impact


def _selection(pool, count, rng, paths, failures, targeted):
    counts = Counter(f.category for f in pool)
    categories = tuple(sorted(counts))
    used = Counter()
    bag = list(pool)
    rng.shuffle(bag)
    if targeted:
        bag.sort(key=lambda family: -family_priority(family, paths, failures))
    for index in range(count):
        if not bag:
            bag = list(pool)
            rng.shuffle(bag)
        # Every domain gets one case before targeted fill, when the profile has room.
        if len(categories) <= count and index < len(categories):
            position = next(i for i, family in enumerate(bag) if used[family.category] == 0)
        else:
            position = 0
        family = bag.pop(position)
        used[family.category] += 1
        yield family


def _case(family, seed, slot, difficulty, language, seen):
    fingerprints = set()
    for attempt in range(16):
        key = digest([GENERATOR_VERSION, seed, family.number, slot, attempt])
        draft = family.build(random.Random(key), difficulty, language)
        if not draft.eligible:
            continue
        if (not isinstance(draft.prompt, str) or not draft.prompt.strip()
                or type(draft.inputs) is not dict or type(draft.expected) is not dict or not draft.expected
                or type(draft.rubric) is not dict
                or (family.lane == "structured" and draft.rubric.keys() - draft.expected.keys())
                or (family.lane == "artifact" and not draft.rubric)
                or any(dimension not in DIMENSIONS for dimension in draft.rubric.values())):
            raise ValueError(f"Invalid draft from family {family.number}")
        if len(canonical([draft.prompt, draft.inputs]).encode()) > MAX_PUBLIC_BYTES:
            raise ValueError(f"Public payload too large for family {family.number}")
        if len(canonical(draft.expected).encode()) > MAX_PUBLIC_BYTES:
            raise ValueError(f"Oracle too large for family {family.number}")
        fingerprint = digest(draft.inputs)
        fingerprints.add(fingerprint)
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        public = PublicTask(f"d{family.number:02d}-{key[:20]}", draft.prompt, draft.inputs, language, family.lane)
        return Case(public, family, difficulty, draft.expected, draft.rubric)
    raise ValueError(f"Family {family.number} exhausted unique valid cases ({len(fingerprints)} variants)")


def generate(profile, seed, *, family_ids=(), changed_paths=(), failures=None, selection=None):
    """Store selected family order for exact replay, even after failure counts change."""
    seed = normalize_seed(seed)
    count = PROFILES[profile]
    catalog = {family.number: family for family in families()}
    if len(family_ids) != len(set(family_ids)) or set(family_ids) - catalog.keys():
        raise ValueError("Invalid evaluation family selection")
    pool = tuple(catalog[k] for k in sorted(family_ids or catalog))
    if selection is None:
        paths = tuple(str(PurePosixPath(p)) for p in changed_paths)
        rng = random.Random(digest([GENERATOR_VERSION, seed, "selection"]))
        selected = _selection(pool, count, rng, paths, failures or {}, profile in {"pr", "quick"} and bool(paths or failures))
    else:
        if (len(selection) != count or any(type(k) is not int or k not in catalog for k in selection)
                or (family_ids and set(selection) - set(family_ids))):
            raise ValueError("Invalid stored family order")
        selected = (catalog[k] for k in selection)
    seen = set()
    languages = list(LANGUAGES)
    difficulties = list(DIFFICULTIES)
    rng = random.Random(digest([GENERATOR_VERSION, seed, "coverage"]))
    rng.shuffle(languages)
    rng.shuffle(difficulties)
    return tuple(_case(family, seed, slot, difficulties[slot % 3], languages[slot % 2], seen)
                 for slot, family in enumerate(selected))


def generate_case(family_id, seed, slot, difficulty, language):
    """Rebuild one registered slot without running a cohort selection policy."""
    catalog = {family.number: family for family in families()}
    if (type(family_id) is not int or family_id not in catalog or type(slot) is not int or slot < 0
            or difficulty not in DIFFICULTIES or language not in LANGUAGES or seed is None):
        raise ValueError("Invalid frozen case slot")
    return _case(catalog[family_id], normalize_seed(seed), slot, difficulty, language, set())


def coverage(cases):
    return {
        key: dict(Counter(str(getter(case)) for case in cases))
        for key, getter in {
            "family": lambda c: c.family.number, "category": lambda c: c.family.category,
            "difficulty": lambda c: c.difficulty, "language": lambda c: c.public.language,
            "lane": lambda c: c.public.lane,
        }.items()
    }
