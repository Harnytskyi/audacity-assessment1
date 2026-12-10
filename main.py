#!/usr/bin/env python3
"""Find explicit and implicit duplicates in a contacts CSV (id,name,email,phone,city).

Usage:
    python find_duplicates.py contacts.csv
    python find_duplicates.py contacts.csv --out report.csv
"""
import argparse
import csv
import re
import sys
import unicodedata
from itertools import combinations

# ---------------------------------------------------------------- normalizers


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def name_tokens(raw: str) -> list[str]:
    """'"García López, María"' -> ['garcia', 'lopez', 'maria'] (quotes/commas/dots/case/accents ignored)."""
    return re.findall(r"[a-z0-9]+", strip_accents(raw or "").lower())


def norm_email(raw: str) -> str:
    return (raw or "").strip().strip("\"'").lower()


def norm_phone(raw: str, default_cc: str = "34") -> str:
    """Digits only, country prefix (+34 / 0034 / 34) removed."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) > 9 and digits.startswith(default_cc):
        digits = digits[len(default_cc):]
    return digits if len(digits) >= 6 else ""


def norm_city(raw: str) -> str:
    return " ".join(name_tokens(raw))


# ------------------------------------------------------------- name matching


def token_match(a: str, b: str) -> bool:
    """Equal, initial ('j' ~ 'javier'), or nickname prefix ('javi' ~ 'javier')."""
    if a == b:
        return True
    if len(a) == 1 or len(b) == 1:
        return a[0] == b[0]
    return min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a))


def names_compatible(ta: list[str], tb: list[str]) -> bool:
    """Shorter name's tokens must all match tokens of the longer one (order ignored),
    with at least one full-word match so 'J. R.' doesn't match everyone."""
    if not ta or not tb:
        return False
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if not all(any(token_match(s, l) for l in long_) for s in short):
        return False
    return any(len(s) > 1 and s in long_ for s in short)


# ------------------------------------------------------------------ analysis

HIGH, MEDIUM, LOW = "HIGH", "MEDIUM", "LOW"


def compare(a: dict, b: dict):
    """Return (level, [reasons]) for a pair of prepared contacts, or None."""
    reasons = []
    same_email = a["email"] and a["email"] == b["email"]
    same_phone = a["phone"] and a["phone"] == b["phone"]
    same_name = sorted(a["tokens"]) == sorted(b["tokens"]) and a["tokens"]
    compat = names_compatible(a["tokens"], b["tokens"])
    same_city = a["city"] and a["city"] == b["city"]

    if same_email:
        reasons.append("same email")
    if same_phone:
        reasons.append("same phone")
    if same_name:
        reasons.append("same name (ignoring case/accents/quotes/order)")
    elif compat:
        reasons.append("similar name (initial/nickname/extra surname)")
    if same_city:
        reasons.append("same city")

    if same_email or (same_phone and compat) or (same_name and same_city):
        return HIGH, reasons
    if compat and same_city:
        return MEDIUM, reasons
    if same_phone:
        return LOW, reasons + ["names differ (shared household/office line?)"]
    if compat:
        return LOW, reasons + ["different city, no shared email/phone"]
    return None


class UnionFind:
    def __init__(self, items):
        self.parent = {i: i for i in items}

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a, b):
        self.parent[self.find(a)] = self.find(b)


def load(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["tokens"] = name_tokens(r.get("name", ""))
        r["email_n"] = norm_email(r.get("email", ""))
        r["phone_n"] = norm_phone(r.get("phone", ""))
        r["city_n"] = norm_city(r.get("city", ""))
    return rows


def analyze(rows: list[dict]):
    prepared = {
        r["id"]: {"tokens": r["tokens"], "email": r["email_n"], "phone": r["phone_n"], "city": r["city_n"]}
        for r in rows
    }
    by_id = {r["id"]: r for r in rows}
    uf = UnionFind(by_id)
    pairs = []  # (level, id_a, id_b, reasons)
    for ia, ib in combinations(by_id, 2):
        res = compare(prepared[ia], prepared[ib])
        if not res:
            continue
        level, reasons = res
        pairs.append((level, ia, ib, reasons))
        if level in (HIGH, MEDIUM):
            uf.union(ia, ib)

    groups = {}
    for i in by_id:
        groups.setdefault(uf.find(i), []).append(i)
    groups = [sorted(g, key=int) for g in groups.values() if len(g) > 1]
    groups.sort(key=lambda g: int(g[0]))
    return by_id, groups, pairs


# -------------------------------------------------------------------- report


def fmt(r: dict) -> str:
    return f"#{r['id']:<3} {r['name']!r:28} {r['email'] or '-':32} {r['phone'] or '-':18} {r['city']}"


def print_report(by_id, groups, pairs):
    print(f"Loaded {len(by_id)} contacts\n")
    print(f"=== Duplicate groups (HIGH/MEDIUM confidence): {len(groups)} ===")
    for n, g in enumerate(groups, 1):
        print(f"\nGroup {n}:")
        for i in g:
            print("  " + fmt(by_id[i]))
        for level, ia, ib, reasons in pairs:
            if level != LOW and ia in g and ib in g:
                print(f"    [{level}] #{ia} <-> #{ib}: {', '.join(reasons)}")

    low = [p for p in pairs if p[0] == LOW]
    print(f"\n=== Possible matches to review manually (LOW confidence): {len(low)} ===")
    for _, ia, ib, reasons in low:
        print(f"  #{ia} {by_id[ia]['name']!r} <-> #{ib} {by_id[ib]['name']!r}: {', '.join(reasons)}")


def write_csv(path, by_id, groups, pairs):
    group_of = {i: n for n, g in enumerate(groups, 1) for i in g}
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["level", "group", "id_a", "name_a", "id_b", "name_b", "reasons"])
        for level, ia, ib, reasons in sorted(pairs, key=lambda p: (p[0] != HIGH, p[0] != MEDIUM, int(p[1]))):
            w.writerow([level, group_of.get(ia, "") if level != LOW else "", ia, by_id[ia]["name"],
                        ib, by_id[ib]["name"], "; ".join(reasons)])
    print(f"\nPair-level report written to {path}")


def main():
    ap = argparse.ArgumentParser(description="Find duplicate contacts in a CSV.")
    ap.add_argument("csv_path")
    ap.add_argument("--out", help="also write a pair-level CSV report")
    args = ap.parse_args()
    try:
        rows = load(args.csv_path)
    except OSError as e:
        sys.exit(f"Cannot read file: {e}")
    by_id, groups, pairs = analyze(rows)
    print_report(by_id, groups, pairs)
    if args.out:
        write_csv(args.out, by_id, groups, pairs)


if __name__ == "__main__":
    main()