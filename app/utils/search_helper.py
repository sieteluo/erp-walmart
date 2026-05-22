from __future__ import annotations

import re


def split_search_terms(raw_keyword: str) -> list[str]:
    text = str(raw_keyword or "").strip()
    if not text:
        return []
    return [term.strip() for term in re.split(r"\s+", text) if term.strip()]


def build_multi_like_clause(
    column_sqls: list[str],
    raw_keyword: str,
    params: list,
) -> str:
    terms = split_search_terms(raw_keyword)
    if not terms:
        return ""

    term_clauses = []
    for term in terms:
        kw = f"%{term}%"
        field_clauses = []
        for column_sql in column_sqls:
            field_clauses.append(f"{column_sql} LIKE ?")
            params.append(kw)
        term_clauses.append("(" + " OR ".join(field_clauses) + ")")
    return "(" + " OR ".join(term_clauses) + ")"


def matches_any_search_term(value: str, raw_keyword: str) -> bool:
    terms = split_search_terms(raw_keyword)
    if not terms:
        return True
    haystack = str(value or "").strip().lower()
    return any(term.lower() in haystack for term in terms)
