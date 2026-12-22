"""Static SQL guard for the read-only analytics subset.

This is deliberately a small, well-tested lexical guard rather than a full
SQL parser (sqlglot is not installed).  It is one layer of several:

  1. this static check (statement type, keywords, table references, functions);
  2. SQLite read-only URI connection + ``PRAGMA query_only=ON``;
  3. SQLite ``set_authorizer`` whitelist for tables, actions and functions;
  4. ``set_progress_handler`` deadline and a hard row limit in the executor.

The guard never executes the statement.
"""

from __future__ import annotations

from dataclasses import dataclass

from .errors import SQLGuardError
from .schema import ALLOWED_TABLES

# ---------------------------------------------------------------------------
# Allow-lists
# ---------------------------------------------------------------------------

#: Keywords that have no place in a read-only analytical query.  ``REPLACE`` is
#: included because it is both a DML verb and a built-in function; the offline
#: rules do not need REPLACE().  ``END`` is not included because CASE uses it.
FORBIDDEN_KEYWORDS = frozenset(
    {
        "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "REPLACE",
        "ATTACH", "DETACH", "PRAGMA", "VACUUM", "REINDEX", "ANALYZE",
        "BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE", "EXPLAIN",
        "TRUNCATE", "GRANT", "REVOKE", "MERGE", "UPSERT", "CALL", "EXEC",
        "EXECUTE", "COPY", "RETURNING",
    }
)

#: Built-in scalar / aggregate / window functions that are safe and useful for
#: analytics.  Dangerous or file/extension functions (load_extension, readfile,
#: writefile, edit, fts3_tokenizer, randomblob, ...) are intentionally absent.
ALLOWED_FUNCTIONS = frozenset(
    {
        "count", "sum", "avg", "min", "max", "total", "round", "abs",
        "coalesce", "ifnull", "nullif", "iif", "typeof", "likelihood", "likely",
        "unlikely", "length", "lower", "upper", "substr", "substring", "trim",
        "ltrim", "rtrim", "instr", "hex", "unicode", "char", "quote", "printf",
        "format", "group_concat", "sign", "ceil", "ceiling", "floor", "trunc",
        "pow", "power", "sqrt", "exp", "ln", "log", "log10", "mod", "pi", "sin",
        "cos", "tan", "asin", "acos", "atan", "atan2", "degrees", "radians",
        "date", "time", "datetime", "julianday", "unixepoch", "strftime",
        "timediff", "row_number", "rank", "dense_rank", "percent_rank",
        "cume_dist", "ntile", "lag", "lead", "first_value", "last_value",
        "nth_value", "like", "glob",
    }
)

_TABLE_TERMINATORS = frozenset(
    {"WHERE", "GROUP", "HAVING", "ORDER", "LIMIT", "UNION", "EXCEPT", "INTERSECT", "WINDOW"}
)
_OPERATOR_TOKENS = ("->>", "<=", ">=", "<>", "!=", "==", "||", "<<", ">>", "->")


@dataclass(frozen=True)
class Token:
    kind: str  # word | ident | string | number | symbol
    value: str


@dataclass(frozen=True)
class GuardResult:
    sql: str
    tables: tuple[str, ...]
    cte_names: tuple[str, ...]
    token_count: int


def _is_symbol(token: Token, value: str) -> bool:
    return token.kind == "symbol" and token.value == value


def _is_word(token: Token, value: str) -> bool:
    return token.kind == "word" and token.value.upper() == value


def _tokenize(sql: str) -> list[Token]:
    tokens: list[Token] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch.isspace():
            i += 1
            continue
        if sql.startswith("--", i):
            newline = sql.find("\n", i + 2)
            i = n if newline == -1 else newline + 1
            continue
        if sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            if end == -1:
                raise SQLGuardError("SQL 中有未闭合的块注释", code="unterminated_comment")
            i = end + 2
            continue
        if ch == "'":
            j = i + 1
            while j < n:
                if sql[j] == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            if j >= n:
                raise SQLGuardError("SQL 中有未闭合的字符串字面量", code="unterminated_string")
            tokens.append(Token("string", "'"))
            i = j + 1
            continue
        if ch in ('"', "`", "["):
            close = "]" if ch == "[" else ch
            j = i + 1
            chars: list[str] = []
            while j < n:
                if sql[j] == close:
                    if ch != "[" and j + 1 < n and sql[j + 1] == close:
                        chars.append(close)
                        j += 2
                        continue
                    break
                chars.append(sql[j])
                j += 1
            if j >= n:
                raise SQLGuardError("SQL 中有未闭合的引号标识符", code="unterminated_identifier")
            tokens.append(Token("ident", "".join(chars)))
            i = j + 1
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and sql[i + 1].isdigit()):
            j = i + 1
            while j < n and (sql[j].isdigit() or sql[j] == "."):
                j += 1
            if j < n and sql[j] in "eE":
                k = j + 1
                if k < n and sql[k] in "+-":
                    k += 1
                digits = k
                while k < n and sql[k].isdigit():
                    k += 1
                if k > digits:
                    j = k
            tokens.append(Token("number", sql[i:j]))
            i = j
            continue
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] in "_$"):
                j += 1
            tokens.append(Token("word", sql[i:j]))
            i = j
            continue
        matched = None
        for op in _OPERATOR_TOKENS:
            if sql.startswith(op, i):
                matched = op
                break
        if matched is not None:
            tokens.append(Token("symbol", matched))
            i += len(matched)
            continue
        tokens.append(Token("symbol", ch))
        i += 1
    return tokens


def _skip_parens(tokens: list[Token], start: int) -> int | None:
    """Return the index just after the ``)`` matching ``tokens[start] == '('``."""
    if start >= len(tokens) or not _is_symbol(tokens[start], "("):
        return None
    depth = 0
    for idx in range(start, len(tokens)):
        token = tokens[idx]
        if _is_symbol(token, "("):
            depth += 1
        elif _is_symbol(token, ")"):
            depth -= 1
            if depth == 0:
                return idx + 1
            if depth < 0:
                return None
    return None


def _collect_cte_names(tokens: list[Token]) -> set[str]:
    """Collect CTE names from every WITH clause in the token stream."""
    names: set[str] = set()
    for i, token in enumerate(tokens):
        if not _is_word(token, "WITH"):
            continue
        j = i + 1
        if j < len(tokens) and _is_word(tokens[j], "RECURSIVE"):
            j += 1
        while j < len(tokens):
            name_token = tokens[j]
            if name_token.kind not in ("word", "ident"):
                break
            name = name_token.value.lower()
            j += 1
            if j < len(tokens) and _is_symbol(tokens[j], "("):
                end = _skip_parens(tokens, j)
                if end is None:
                    break
                j = end
            if j >= len(tokens) or not _is_word(tokens[j], "AS"):
                break
            j += 1
            if j < len(tokens) and _is_word(tokens[j], "NOT"):
                j += 1
            if j < len(tokens) and _is_word(tokens[j], "MATERIALIZED"):
                j += 1
            if j >= len(tokens) or not _is_symbol(tokens[j], "("):
                break
            end = _skip_parens(tokens, j)
            if end is None:
                break
            names.add(name)
            j = end
            if j < len(tokens) and _is_symbol(tokens[j], ","):
                j += 1
                continue
            break
    return names


def _check_table_factor(
    tokens: list[Token], start: int, cte_names: set[str], referenced: set[str]
) -> int:
    """Validate one table factor; return the index just after it."""
    if start >= len(tokens):
        raise SQLGuardError("FROM/JOIN 后缺少表名", code="invalid_sql")
    token = tokens[start]
    if _is_symbol(token, "("):
        end = _skip_parens(tokens, start)
        if end is None:
            raise SQLGuardError("SQL 中的括号不匹配", code="invalid_sql")
        return end
    if token.kind not in ("word", "ident"):
        raise SQLGuardError("FROM/JOIN 后缺少合法的表名", code="invalid_sql")
    parts = [token.value]
    j = start + 1
    while (
        j + 1 < len(tokens)
        and _is_symbol(tokens[j], ".")
        and tokens[j + 1].kind in ("word", "ident")
    ):
        parts.append(tokens[j + 1].value)
        j += 2
    if j < len(tokens) and _is_symbol(tokens[j], "("):
        raise SQLGuardError(
            f"不允许在 FROM/JOIN 中使用表值函数：{parts[-1]}",
            code="forbidden_table_function",
        )
    if len(parts) > 1:
        schema = parts[0].lower()
        if schema != "main":
            raise SQLGuardError(
                f"不允许访问非 main schema：{parts[0]}", code="unauthorized_schema"
            )
    table = parts[-1].lower()
    referenced.add(table)
    if table not in cte_names and table not in ALLOWED_TABLES:
        raise SQLGuardError(f"不允许访问表或视图：{parts[-1]}", code="unauthorized_table")
    return j


def _scan_from_clause(
    tokens: list[Token], from_index: int, cte_names: set[str], referenced: set[str]
) -> None:
    """Validate the first table factor and any comma-separated factors."""
    k = _check_table_factor(tokens, from_index + 1, cte_names, referenced)
    while k < len(tokens):
        token = tokens[k]
        if _is_symbol(token, "("):
            end = _skip_parens(tokens, k)
            if end is None:
                raise SQLGuardError("SQL 中的括号不匹配", code="invalid_sql")
            k = end
            continue
        if _is_symbol(token, ")"):
            break
        if _is_symbol(token, ","):
            k = _check_table_factor(tokens, k + 1, cte_names, referenced)
            continue
        if token.kind == "word" and token.value.upper() in _TABLE_TERMINATORS:
            break
        k += 1


def _check_table_references(tokens: list[Token], cte_names: set[str]) -> tuple[str, ...]:
    referenced: set[str] = set()
    for i, token in enumerate(tokens):
        if _is_word(token, "FROM"):
            _scan_from_clause(tokens, i, cte_names, referenced)
        elif _is_word(token, "JOIN"):
            _check_table_factor(tokens, i + 1, cte_names, referenced)
    return tuple(sorted(referenced))


def guard_sql(sql: str, *, max_length: int = 12_000) -> GuardResult:
    """Validate ``sql`` against the read-only analytics subset or raise."""
    if not isinstance(sql, str):
        raise SQLGuardError("SQL 必须是字符串", code="invalid_sql")
    if "\x00" in sql:
        raise SQLGuardError("SQL 中不允许 NUL 字符", code="forbidden_character")
    if len(sql) > max_length:
        raise SQLGuardError(
            f"SQL 长度 {len(sql)} 超过上限 {max_length}", code="sql_too_long"
        )
    tokens = _tokenize(sql)
    if not tokens:
        raise SQLGuardError("SQL 为空", code="empty_sql")

    semicolons = [
        idx for idx, token in enumerate(tokens) if _is_symbol(token, ";")
    ]
    if semicolons:
        if len(semicolons) != 1 or semicolons[0] != len(tokens) - 1:
            raise SQLGuardError(
                "只允许执行单条 SQL 语句，不能包含多条语句", code="multiple_statements"
            )
        tokens = tokens[:-1]
        if not tokens:
            raise SQLGuardError("SQL 为空", code="empty_sql")
    if len(tokens) > 3_000:
        raise SQLGuardError("SQL 过于复杂（token 数超过 3000）", code="sql_too_complex")

    depth = 0
    for token in tokens:
        if _is_symbol(token, "("):
            depth += 1
        elif _is_symbol(token, ")"):
            depth -= 1
            if depth < 0:
                raise SQLGuardError("SQL 中的括号不匹配", code="invalid_sql")
    if depth != 0:
        raise SQLGuardError("SQL 中的括号不匹配", code="invalid_sql")

    first = tokens[0]
    if first.kind != "word" or first.value.upper() not in {"SELECT", "WITH"}:
        raise SQLGuardError("只允许单条 SELECT 或 WITH ... SELECT 查询", code="not_select")

    for token in tokens:
        if token.kind == "word" and token.value.upper() in FORBIDDEN_KEYWORDS:
            raise SQLGuardError(
                f"SQL 中包含只读查询不允许的关键字：{token.value.upper()}",
                code="forbidden_keyword",
            )

    cte_names = _collect_cte_names(tokens)
    tables = _check_table_references(tokens, cte_names)
    return GuardResult(
        sql=sql.strip(),
        tables=tables,
        cte_names=tuple(sorted(cte_names)),
        token_count=len(tokens),
    )


def validate_sql(sql: str, *, max_length: int = 12_000) -> GuardResult:
    """Alias with a descriptive name for callers."""
    return guard_sql(sql, max_length=max_length)
