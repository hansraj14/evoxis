"""Rule knowledge base: explanations written by EVOXIS for known rules (NOT AI-generated).

Used so every finding has an explanation / impact / suggested correction even when no LLM is configured.
"""
from __future__ import annotations

SEVERITIES = ["Critical", "High", "Medium", "Low"]
SEV_RANK = {s: i for i, s in enumerate(SEVERITIES)}

CAT_SYNTAX = "Syntax error"
CAT_PROGRAMMING = "Programming problem"
CAT_STATIC = "Static analysis"
CAT_SECURITY = "Security"
CAT_QUALITY = "Code quality"
CAT_COMPLEXITY = "Complexity"
CAT_MAINT = "Maintainability"
CAT_UPGRADE = "Upgrade suggestion"
CAT_OTHER = "Other"
CATEGORIES = [CAT_SYNTAX, CAT_PROGRAMMING, CAT_STATIC, CAT_SECURITY, CAT_QUALITY, CAT_COMPLEXITY,
              CAT_MAINT, CAT_UPGRADE, CAT_OTHER]

# rule -> (explanation, impact, suggestion)
KB: dict[str, tuple[str, str, str]] = {
    "SYNTAX": ("The Python parser could not parse this file, so the interpreter cannot import or run it.",
               "The module fails at import time; every feature that depends on it is broken.",
               "Fix the syntax at the reported location (missing colon/bracket, bad indentation, invalid token)."),
    "F401": ("An imported name is never used in this module.",
             "Dead imports slow start-up slightly, confuse readers and can hide circular-import problems.",
             "Remove the unused import (safe automatic fix available)."),
    "F841": ("A local variable is assigned but never read.",
             "Usually leftover code or a real bug where the wrong variable is used later.",
             "Remove the assignment or use the value."),
    "F821": ("A name is used that is not defined in any visible scope.",
             "Raises NameError at runtime when the line executes.",
             "Define or import the name, or correct the typo."),
    "F811": ("A name is redefined before the earlier definition was used.",
             "The first definition is silently shadowed, which often hides a real bug.",
             "Rename or remove one of the definitions."),
    "E711": ("A comparison to None uses == / != instead of `is` / `is not`.",
             "Objects can override __eq__, so the comparison may give surprising results.",
             "Use `is None` / `is not None` (safe automatic fix available)."),
    "E712": ("A comparison to True/False uses == / !=.",
             "Truthiness comparisons with == are unreliable for non-bool values.",
             "Use the value directly (`if x:`) or `is True` / `is False`."),
    "E722": ("A bare `except:` catches every exception including KeyboardInterrupt and SystemExit.",
             "Hides real errors and makes the program hard to stop or debug.",
             "Catch `Exception` (or a more specific exception type)."),
    "B006": ("A mutable default argument (list/dict/set) is created once and shared between all calls.",
             "State leaks between calls, producing intermittent and hard-to-reproduce bugs.",
             "Use `None` as the default and create the container inside the function."),
    "B008": ("A function call is evaluated once at definition time when used as a default argument.",
             "Every call shares the same evaluated value.",
             "Evaluate the call inside the function body instead."),
    "B904": ("An exception is raised inside `except` without `from`, losing the original traceback context.",
             "Makes root-cause analysis harder.", "Use `raise NewError(...) from err` (or `from None`)."),
    "S102": ("`exec()` runs arbitrary code from a string.", "Remote or local code execution if any part is attacker-controlled.",
             "Avoid exec; use explicit dispatch tables or a safe parser."),
    "S105": ("A password-like value is hard-coded in source.", "Credentials leak through version control and builds.",
             "Read secrets from environment variables or a secret manager."),
    "S106": ("A password-like value is passed as a hard-coded argument.", "Credentials leak through version control.",
             "Load the secret from the environment."),
    "S107": ("A password-like default argument is hard-coded.", "Credentials leak through version control.",
             "Load the secret from the environment."),
    "S113": ("An HTTP request is made without a timeout.", "The program can hang forever on a stalled connection.",
             "Pass `timeout=` (e.g. 30 seconds)."),
    "S301": ("`pickle` can execute arbitrary code while loading data.", "Remote code execution when loading untrusted data.",
             "Use JSON or another safe format for untrusted data."),
    "S307": ("`eval()` executes arbitrary expressions.", "Code execution if the input is attacker-controlled.",
             "Use `ast.literal_eval` for literals, or an explicit parser."),
    "S324": ("MD5/SHA-1 are weak hash functions.", "Collisions can be generated; unsuitable for security purposes.",
             "Use SHA-256 or stronger (or pass `usedforsecurity=False` for non-security checksums)."),
    "S506": ("`yaml.load` without a safe loader can construct arbitrary Python objects.",
             "Code execution when parsing untrusted YAML.", "Use `yaml.safe_load` (automatic fix available)."),
    "S602": ("A subprocess is started with `shell=True`.", "Shell injection if any argument contains user input.",
             "Pass an argument list and omit `shell=True`."),
    "S605": ("A shell command is started through `os.system`/`os.popen`.", "Shell injection risk.",
             "Use `subprocess.run([...])` with an argument list."),
    "S608": ("SQL is built by string formatting/concatenation.", "SQL injection: attackers can read or alter the database.",
             "Use parameterised queries (`cursor.execute(sql, params)`)."),
    "SEC-EVAL": ("`eval()`/`exec()` is called with a non-constant argument.",
                 "Arbitrary code execution if the value can be influenced by a user.",
                 "Replace with `ast.literal_eval` or an explicit parser/dispatch table."),
    "SEC-SHELL": ("A shell command string is built dynamically or executed with `shell=True`.",
                  "Command injection: user-controlled text can run arbitrary commands.",
                  "Use `subprocess.run([...], shell=False)` with a list of arguments."),
    "SEC-SQLI": ("A SQL statement passed to `execute()` is built with string formatting, concatenation or an f-string.",
                 "SQL injection: attackers can read, modify or delete database data.",
                 "Use parameterised queries: `cursor.execute('... WHERE id = ?', (value,))`."),
    "SEC-SECRET": ("A secret-looking value (password, token, API key) is hard-coded in source.",
                   "Secrets leak through version control, logs and shared archives.",
                   "Load it from an environment variable or secret store and rotate the exposed value."),
    "SEC-PICKLE": ("Deserialising data with pickle/marshal can execute arbitrary code.",
                   "Remote code execution if the data is untrusted.", "Use JSON or another data-only format."),
    "SEC-YAML": ("`yaml.load` is called without a safe loader.", "Arbitrary object construction / code execution.",
                 "Use `yaml.safe_load` (automatic fix available)."),
    "SEC-WEAKHASH": ("MD5/SHA-1 are cryptographically weak.", "Not collision resistant; unsuitable for passwords or signatures.",
                     "Use hashlib.sha256 (or a password hasher such as scrypt/bcrypt for passwords)."),
    "SEC-REQ-TIMEOUT": ("An HTTP request is made without a timeout.", "Can hang indefinitely and exhaust workers.",
                        "Add `timeout=30` (automatic fix available)."),
    "SEC-TLS": ("TLS certificate verification is disabled (`verify=False`).", "Enables man-in-the-middle attacks.",
                "Remove `verify=False` and install proper CA certificates."),
    "SEC-DEBUG": ("The application is started with `debug=True`.", "Exposes an interactive debugger / stack traces to clients.",
                  "Disable debug mode outside local development."),
    "SEC-TMP": ("`tempfile.mktemp` returns a name without creating the file (race condition).",
                "Attackers can pre-create the path (symlink attacks).", "Use `tempfile.mkstemp` or `NamedTemporaryFile`."),
    "CC": ("A function has high cyclomatic complexity (many independent execution paths).",
           "Hard to read, test and change; defects cluster in complex functions.",
           "Split the function into smaller helpers and simplify nested conditions."),
    "MI": ("The file's maintainability index is low.", "The file is costly to understand and modify safely.",
           "Break the module into smaller units and reduce complexity and length."),
    "DEP-OUTDATED": ("A pinned dependency is behind the latest release on PyPI.",
                     "You miss bug fixes, security patches and new features.",
                     "Review the changelog, then upgrade and run the tests."),
    "DEP-UNPINNED": ("A dependency has no version constraint.", "Builds are not reproducible and may break on a new release.",
                     "Pin the version (e.g. `name==x.y.z`) or use a lock file."),
    "UPGRADE": ("A newer Python idiom is available for this code.", "Modern syntax is shorter, clearer and often faster.",
                "Apply the suggested modernisation (usually an automatic safe fix)."),
}


def lookup(rule_id: str | None, message: str = "") -> tuple[str, str, str]:
    if rule_id and rule_id in KB:
        return KB[rule_id]
    if rule_id and rule_id.startswith("UP"):
        return KB["UPGRADE"]
    return (message or "Reported by the analysis tool.",
            "See the rule documentation for the possible impact.",
            "Review the flagged code and apply the tool's recommendation.")


SYNTAX_CODES = {"E999"}


def ruff_category(code: str) -> str:
    if not code:
        return CAT_SYNTAX
    if code.startswith("S"):
        return CAT_SECURITY
    if code.startswith("UP"):
        return CAT_UPGRADE
    if code in ("F401", "F841", "F811", "F403", "F405"):
        return CAT_QUALITY
    if code.startswith(("F", "B", "PLE")):
        return CAT_PROGRAMMING
    if code.startswith(("E", "W")):
        return CAT_PROGRAMMING if code.startswith("E7") else CAT_STATIC
    if code.startswith("SIM"):
        return CAT_QUALITY
    return CAT_OTHER


_RUFF_SEVERITY = {
    "F821": "High", "F822": "High", "F823": "High", "F633": "High", "F701": "High", "F702": "High",
    "F706": "High", "F811": "Medium", "F601": "Medium", "F632": "Medium", "F401": "Low", "F841": "Low",
    "E711": "Low", "E712": "Low", "E722": "Medium", "E731": "Low", "B006": "Medium", "B008": "Low",
    "B904": "Low", "B007": "Low", "B017": "Medium", "B023": "Medium",
    "S102": "High", "S105": "High", "S106": "High", "S107": "High", "S113": "Medium", "S301": "High",
    "S307": "High", "S324": "Medium", "S506": "High", "S602": "High", "S605": "High", "S608": "High",
    "S311": "Low", "S110": "Low", "S112": "Low", "S104": "Medium", "S108": "Medium", "S603": "Low", "S607": "Low",
}


def ruff_severity(code: str) -> str:
    if code in _RUFF_SEVERITY:
        return _RUFF_SEVERITY[code]
    if code.startswith("S"):
        return "Medium"
    if code.startswith("F"):
        return "Medium"
    if code.startswith("PLE") or code.startswith("B"):
        return "Medium"
    return "Low"
