"""Public artifact protocol and evaluator-only trial declarations."""

from ..contract import Draft


def localized(language, en, he):
    return en if language == "en" else he


def levels(difficulty):
    return {"easy": 0, "medium": 1, "hard": 2}[difficulty]


def trial(stimulus, observed, *, files=None, csv_rows=None, seed_db=None, tables=None, steps=None):
    """Private trial data. The adapter stages stimuli and starter data only."""
    return {
        "stimulus": stimulus, "observed": observed, "files": files or {},
        "csv_rows": csv_rows, "seed_db": seed_db or {}, "tables": tables or {}, "steps": steps,
    }


def draft(language, instructions, example, trials, *, starter=None, editable=None, browser=None,
          rubric=None, browser_files=None, runner="command", repeat=False):
    transport = localized(
        language,
        "Return one JSON object with a files field mapping relative filenames to complete UTF-8 text. Use Python 3's standard library. "
        "Unless an alternate entry point is specified, the sandbox executes python3 solution.py in an isolated directory, "
        "with inputs in task-input.json. Print exactly one JSON object to stdout. Inputs and records shown are examples. "
        "Submitted files must implement the specified behavior for new inputs.",
        'יש להחזיר אובייקט JSON אחד עם השדה files, הממפה נתיבי קבצים יחסיים לתוכן UTF-8 מלא. '
        'השתמשו בספרייה התקנית של Python 3. כאשר לא ניתנה פקודה חלופית, הסביבה המבודדת מריצה python3 solution.py '
        'עם קלט ב־task-input.json. הדפיסו אובייקט JSON יחיד ל־stdout. הקלטים המוצגים הם דוגמאות. '
        'הגישו קבצים שמיישמים את ההתנהגות גם בקלטים חדשים.',
    )
    rubric = rubric or {"behavior": "correctness"}
    return Draft(
        f"{instructions}\n\n{transport}",
        {"example": example, "starter_files": starter or {}, "editable_files": editable, "browser_contract": browser,
         "browser_files": browser_files or {}, "runner": runner},
        {"trials": trials, "repeat": repeat, **dict.fromkeys(rubric, True)},
        rubric,
    )
