import sqlite3

from inventory import add_item, checksum, classify, evaluate, is_empty, parse_number


def test_add_item_is_independent_between_calls():
    assert add_item(1) == [1]
    assert add_item(2) == [2]


def test_is_empty():
    assert is_empty(None) is True
    assert is_empty(0) is False


def test_parse_number():
    assert parse_number("42") == 42
    assert parse_number("not a number") == 0


def test_checksum_is_stable():
    assert checksum("a") == "0cc175b9c0f1b6a831c399e269772661"


def test_evaluate_simple_expression():
    assert evaluate("1+2") == 3


def test_classify_standard():
    assert classify("z", 1, 1, "eu", False, False) == "standard"


def test_find_user_roundtrip():
    from inventory import find_user
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE users(id INTEGER, name TEXT)")
    conn.execute("INSERT INTO users VALUES (1, 'ada')")
    assert find_user(conn, "ada") == [(1, "ada")]
