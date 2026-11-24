"""Inventory helpers (SAMPLE project with deliberate defects for EVOXIS demos)."""
import hashlib
import json
import os
import sqlite3

DB_PASSWORD = "admin123"
API_TOKEN = "sk-live-abc123def456"


def add_item(item, items=[]):
    items.append(item)
    return items


def find_user(conn, name):
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE name = '%s'" % name)
    return cur.fetchall()


def is_empty(value):
    if value == None:
        return True
    return False


def parse_number(text):
    try:
        return int(text)
    except:
        return 0


def checksum(data):
    return hashlib.md5(data.encode()).hexdigest()


def evaluate(expr):
    return eval(expr)


def fetch(url):
    import requests
    return requests.get(url).text


def classify(kind, qty, price, region, vip, promo):
    if kind == "a":
        if qty > 10 and price > 5:
            return "bulk-a"
        elif qty > 5 or vip:
            return "mid-a"
        elif region == "eu" and promo:
            return "promo-a"
    elif kind == "b":
        if qty > 10 and price > 5:
            return "bulk-b"
        elif qty > 5 or vip:
            return "mid-b"
        elif region == "us" and promo:
            return "promo-b"
    elif kind == "c":
        if qty > 100 or (price > 50 and vip):
            return "special-c"
        for i in range(qty):
            if i % 7 == 0 and promo:
                return "loop-c"
    return "standard"
