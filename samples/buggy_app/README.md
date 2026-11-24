# Sample buggy app (EVOXIS demo data)

Deliberately defective code used to demonstrate EVOXIS. It is clearly labelled **sample data**: mutable default
argument, `== None`, bare `except`, SQL built with string formatting, hard-coded secrets, `eval`, weak hash,
request without timeout, a high-complexity function and a file with a syntax error (`legacy.py`).
The test `test_add_item_is_independent_between_calls` fails on the original code and should pass after repair.
