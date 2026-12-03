"""Project identifier shared by local and coordinator storage."""

import re


PROJECT_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,47}")
