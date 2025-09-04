from __future__ import annotations
from typing import Any, Dict, List, Tuple, Optional
import re
import pymysql
from pymysql.cursors import DictCursor

class MySQLConnector:
    DIALECT = "mysql"

    def __init__(
        self,
        host: str = "localhost",
        port: int = 3306,
        user: str = "root",
        password: str = "",
        database: str = "mysql",
        *,
        ansi_quotes: bool = True,
        add_sql_mode: Optional[str] = None,
        auto_ident_rewrite: bool = False,
        **kwargs: Any,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.user = user
        self.password = password
        self.database = database
        self.ansi_quotes = ansi_quotes
        self.add_sql_mode = add_sql_mode
        self.auto_ident_rewrite = auto_ident_rewrite
        self.extra = dict(kwargs)
        self.conn: Optional[pymysql.connections.Connection] = None
        self._version: Optional[str] = None

    # ---------- lifecycle ----------
    def connect(self) -> None:
        self.conn = pymysql.connect(
            host=self.host, port=self.port, user=self.user, password=self.password,
            database=self.database, cursorclass=DictCursor, **self.extra
        )
        with self.conn.cursor() as cur:
            cur.execute("SELECT VERSION() AS v, DATABASE() AS db, USER() AS u")
            row = cur.fetchone()
            self._version = row.get("v")

            if self.ansi_quotes:
                cur.execute(
                    "SET SESSION sql_mode = "
                    "IF(FIND_IN_SET('ANSI_QUOTES', @@sql_mode)=0, "
                    "   CONCAT_WS(',', @@sql_mode, 'ANSI_QUOTES'), @@sql_mode)"
                )
            if self.add_sql_mode:
                for mode in [m.strip() for m in self.add_sql_mode.split(",") if m.strip()]:
                    cur.execute(
                        "SET SESSION sql_mode = "
                        "IF(FIND_IN_SET(%s, @@sql_mode)=0, CONCAT_WS(',', @@sql_mode, %s), @@sql_mode)",
                        (mode, mode),
                    )

    def close(self) -> None:
        if self.conn:
            try: self.conn.close()
            finally: self.conn = None

    def ping(self, reconnect: bool = False, attempts: int = 1, delay: float = 0.0) -> bool:
        if self.conn is None: return False
        try:
            self.conn.ping(reconnect=reconnect, attempts=attempts, delay=delay)
            return True
        except Exception:
            return False

    # ---------- helpers ----------
    @staticmethod
    def _rewrite_double_quoted_identifiers(sql: str) -> str:
        out: List[str] = []
        i, n = 0, len(sql)
        in_s, in_bt, in_line, in_blk, in_dq = False, False, False, False, False
        while i < n:
            ch = sql[i]; nx = sql[i+1] if i+1 < n else ""
            if not (in_s or in_bt or in_blk or in_dq) and ch == "-" and nx == "-":
                in_line = True; out.append(ch); i += 1
            elif in_line:
                out.append(ch);
                if ch == "\n": in_line = False
            elif not (in_s or in_bt or in_line or in_dq) and ch == "/" and nx == "*":
                in_blk = True; out.append(ch); i += 1
            elif in_blk:
                out.append(ch)
                if ch == "*" and nx == "/": out.append(nx); i += 1; in_blk = False
            elif not (in_s or in_line or in_blk or in_dq) and ch == "`":
                in_bt = not in_bt; out.append(ch)
            elif not (in_bt or in_line or in_blk or in_dq) and ch == "'":
                out.append(ch);
                if i+1 < n and sql[i+1] == "'": out.append("'"); i += 1
                else: in_s = not in_s
            elif not (in_s or in_bt or in_line or in_blk) and ch == '"':
                out.append("`" if not in_dq else "`"); in_dq = not in_dq
            elif in_dq and ch == '"' and nx == '"':
                out.append("``"); i += 1
            else:
                out.append(ch)
            i += 1
        if in_dq: out.append("`")
        return "".join(out)

    # ---------- API ----------
    def execute(self, sql: str, limit: Optional[int] = None) -> Dict[str, Any]:
        if self.conn is None: raise RuntimeError("Not connected")
        first = (sql.strip().split() or [""])[0].upper()
        if first not in {"SELECT","WITH","SHOW","EXPLAIN","DESCRIBE"}:
            raise ValueError("Only read-only queries are allowed")

        q = sql
        if not self.ansi_quotes and self.auto_ident_rewrite:
            q = self._rewrite_double_quoted_identifiers(q)
        if limit is not None and "limit" not in q.lower():
            q = f"{q.rstrip(';')} LIMIT {int(limit)}"

        with self.conn.cursor() as cur:
            cur.execute(q)
            rows = cur.fetchall()
            return {"rows": rows, "rowcount": len(rows)}

    def list_tables(self, schema: Optional[str] = None) -> List[Tuple[str, str]]:
        if self.conn is None: raise RuntimeError("Not connected")
        with self.conn.cursor() as cur:
            if schema:
                cur.execute("""
                    SELECT table_schema, table_name
                    FROM information_schema.tables
                    WHERE table_schema = %s AND table_type = 'BASE TABLE'
                    ORDER BY 1,2
                """, (schema,))
            else:
                cur.execute("""
                    SELECT table_schema, table_name
                    FROM information_schema.tables
                    WHERE table_type = 'BASE TABLE'
                      AND table_schema NOT IN ('information_schema','mysql','performance_schema','sys')
                    ORDER BY 1,2
                """)
            return cur.fetchall()

    def get_schema(self, table_schema: str, table_name: str):
        if self.conn is None: raise RuntimeError("Not connected")
        with self.conn.cursor() as cur:
            cur.execute("""
                SELECT column_name, data_type, is_nullable
                FROM information_schema.columns
                WHERE table_schema = %s AND table_name = %s
                ORDER BY ordinal_position
            """, (table_schema, table_name))
            return cur.fetchall()

    def format_table(self, schema: Optional[str], table: str) -> str:
        return f"`{schema}`.`{table}`" if schema else f"`{table}`"

    def get_metadata(self, schema: Optional[str] = None, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if self.conn is None:
            raise RuntimeError("Not connected")
        options = options or {}
        inc_tables = options.get("includeTables", True)
        inc_cols = options.get("includeColumns", True)
        inc_idx = options.get("includeIndexes", True)
        inc_constr = options.get("includeConstraints", True)
        inc_sizes = options.get("includeSizes", True)
        row_mode = options.get("includeRowCounts", "estimate")

        with self.conn.cursor() as cur:
            # Basics (avoid reserved alias current_user)
            cur.execute("""
                SELECT
                  VERSION()   AS version,
                  DATABASE()  AS current_database,
                  USER()      AS user_identity,
                  @@session.sql_mode AS sql_mode,
                  @@session.time_zone AS time_zone,
                  @@character_set_server AS character_set_server,
                  @@collation_server AS collation_server
            """)
            basics = cur.fetchone()

            # Schemas list (alias to stable key)
            cur.execute("""
                SELECT SCHEMA_NAME AS schema_name
                FROM information_schema.SCHEMATA
                WHERE SCHEMA_NAME NOT IN ('information_schema','mysql','performance_schema','sys')
                ORDER BY SCHEMA_NAME
            """)
            schemas = [r["schema_name"] for r in cur.fetchall()]

            result: Dict[str, Any] = {
                "dialect": self.DIALECT,
                "server": {
                    "version": basics.get("version"),
                    "sql_mode": basics.get("sql_mode"),
                    "time_zone": basics.get("time_zone"),
                    "character_set_server": basics.get("character_set_server"),
                    "collation_server": basics.get("collation_server"),
                },
                "current_database": basics.get("current_database"),
                "current_user": basics.get("user_identity"),
                "schemas": schemas,
            }

            if not inc_tables:
                return result

            # Restrict to a single schema if provided; otherwise include all user schemas
            target_schemas = [schema] if schema else schemas
            placeholders = ",".join(["%s"] * len(target_schemas))

            # TABLES (row_count is estimate; sizes optional)
            cols = [
                "TABLE_SCHEMA", "TABLE_NAME", "TABLE_TYPE", "ENGINE", "CREATE_TIME", "UPDATE_TIME"
            ]
            if row_mode != "none":
                cols.append("TABLE_ROWS")
            if inc_sizes:
                cols += ["DATA_LENGTH", "INDEX_LENGTH"]
            cols_sql = ", ".join(cols)

            cur.execute(f"""
                SELECT {cols_sql}
                FROM information_schema.TABLES
                WHERE TABLE_SCHEMA IN ({placeholders})
                  AND TABLE_TYPE IN ('BASE TABLE','VIEW')
                ORDER BY TABLE_SCHEMA, TABLE_NAME
            """, target_schemas)
            table_rows = cur.fetchall()

            # Pre-build table map
            tables: Dict[tuple, Dict[str, Any]] = {}
            for r in table_rows:
                key = (r["TABLE_SCHEMA"], r["TABLE_NAME"])
                entry = {
                    "schema": r["TABLE_SCHEMA"],
                    "name": r["TABLE_NAME"],
                    "type": r["TABLE_TYPE"],  # BASE TABLE or VIEW
                    "engine": r.get("ENGINE"),
                    "created": r.get("CREATE_TIME"),
                    "updated": r.get("UPDATE_TIME"),
                }
                if "TABLE_ROWS" in r:
                    entry["row_count_estimate"] = r.get("TABLE_ROWS")
                if "DATA_LENGTH" in r and "INDEX_LENGTH" in r:
                    entry["size_bytes"] = (r.get("DATA_LENGTH") or 0) + (r.get("INDEX_LENGTH") or 0)
                tables[key] = entry

            # COLUMNS
            if inc_cols:
                cur.execute(f"""
                    SELECT
                      TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, ORDINAL_POSITION, DATA_TYPE,
                      IS_NULLABLE, COLUMN_DEFAULT, COLUMN_TYPE, CHARACTER_SET_NAME, COLLATION_NAME, EXTRA
                    FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA IN ({placeholders})
                    ORDER BY TABLE_SCHEMA, TABLE_NAME, ORDINAL_POSITION
                """, target_schemas)
                for c in cur.fetchall():
                    key = (c["TABLE_SCHEMA"], c["TABLE_NAME"])
                    if key not in tables:  # skip non-target tables
                        continue
                    tables[key].setdefault("columns", []).append({
                        "name": c["COLUMN_NAME"],
                        "ordinal": c["ORDINAL_POSITION"],
                        "data_type": c["DATA_TYPE"],
                        "nullable": (c["IS_NULLABLE"] == "YES"),
                        "default": c["COLUMN_DEFAULT"],
                        "column_type": c["COLUMN_TYPE"],
                        "charset": c["CHARACTER_SET_NAME"],
                        "collation": c["COLLATION_NAME"],
                        "extra": c["EXTRA"],
                    })

            # INDEXES
            if inc_idx:
                cur.execute(f"""
                    SELECT
                      TABLE_SCHEMA, TABLE_NAME, INDEX_NAME, NON_UNIQUE, SEQ_IN_INDEX,
                      COLUMN_NAME, INDEX_TYPE
                    FROM information_schema.STATISTICS
                    WHERE TABLE_SCHEMA IN ({placeholders})
                    ORDER BY TABLE_SCHEMA, TABLE_NAME, INDEX_NAME, SEQ_IN_INDEX
                """, target_schemas)
                for ix in cur.fetchall():
                    key = (ix["TABLE_SCHEMA"], ix["TABLE_NAME"])
                    if key not in tables: continue
                    t = tables[key].setdefault("indexes", {})
                    i = t.setdefault(ix["INDEX_NAME"], {
                        "name": ix["INDEX_NAME"],
                        "unique": (ix["NON_UNIQUE"] == 0),
                        "index_type": ix["INDEX_TYPE"],
                        "columns": []
                    })
                    i["columns"].append(ix["COLUMN_NAME"])
                # flatten dict
                for k, v in tables.items():
                    if "indexes" in v:
                        v["indexes"] = list(v["indexes"].values())

            # CONSTRAINTS (PK + FK)
            if inc_constr:
                # PRIMARY KEY
                cur.execute(f"""
                    SELECT
                      k.TABLE_SCHEMA, k.TABLE_NAME, k.COLUMN_NAME, k.ORDINAL_POSITION
                    FROM information_schema.KEY_COLUMN_USAGE k
                    JOIN information_schema.TABLE_CONSTRAINTS c
                      ON c.CONSTRAINT_NAME = k.CONSTRAINT_NAME
                     AND c.TABLE_SCHEMA   = k.TABLE_SCHEMA
                     AND c.TABLE_NAME     = k.TABLE_NAME
                    WHERE c.CONSTRAINT_TYPE = 'PRIMARY KEY'
                      AND k.TABLE_SCHEMA IN ({placeholders})
                    ORDER BY k.TABLE_SCHEMA, k.TABLE_NAME, k.ORDINAL_POSITION
                """, target_schemas)
                for pk in cur.fetchall():
                    key = (pk["TABLE_SCHEMA"], pk["TABLE_NAME"])
                    if key not in tables: continue
                    tables[key].setdefault("primary_key", []).append(pk["COLUMN_NAME"])

                # FOREIGN KEYS
                cur.execute(f"""
                    SELECT
                      k.TABLE_SCHEMA   AS from_schema,
                      k.TABLE_NAME     AS from_table,
                      k.COLUMN_NAME    AS from_column,
                      k.REFERENCED_TABLE_SCHEMA AS to_schema,
                      k.REFERENCED_TABLE_NAME   AS to_table,
                      k.REFERENCED_COLUMN_NAME  AS to_column,
                      k.CONSTRAINT_NAME         AS constraint_name,
                      k.ORDINAL_POSITION
                    FROM information_schema.KEY_COLUMN_USAGE k
                    WHERE k.REFERENCED_TABLE_NAME IS NOT NULL
                      AND k.TABLE_SCHEMA IN ({placeholders})
                    ORDER BY from_schema, from_table, constraint_name, k.ORDINAL_POSITION
                """, target_schemas)
                for fk in cur.fetchall():
                    key = (fk["from_schema"], fk["from_table"])
                    if key not in tables: continue
                    fks = tables[key].setdefault("foreign_keys", {})
                    edge = fks.setdefault(fk["constraint_name"], {
                        "name": fk["constraint_name"],
                        "to_schema": fk["to_schema"],
                        "to_table": fk["to_table"],
                        "from_columns": [],
                        "to_columns": []
                    })
                    edge["from_columns"].append(fk["from_column"])
                    edge["to_columns"].append(fk["to_column"])
                # flatten FK dict
                for k, v in tables.items():
                    if "foreign_keys" in v:
                        v["foreign_keys"] = list(v["foreign_keys"].values())

            # Finalize
            result["selected_schema"] = schema
            result["tables"] = list(tables.values())
            result["summary"] = {
                "table_count": len(tables),
                "schema_count": len(target_schemas),
                "row_counts": row_mode,
            }
            return result

    def get_relationships(self, schema: Optional[str] = None):
        """Return FK edges (from_schema/table/column -> to_schema/table/column)."""
        if self.conn is None: raise RuntimeError("Not connected")
        params: List[Any] = []
        where = "kcu.REFERENCED_TABLE_NAME IS NOT NULL"
        if schema:
            where += " AND kcu.TABLE_SCHEMA = %s"
            params.append(schema)
        with self.conn.cursor() as cur:
            cur.execute(f"""
                SELECT
                  kcu.TABLE_SCHEMA   AS from_schema,
                  kcu.TABLE_NAME     AS from_table,
                  kcu.COLUMN_NAME    AS from_column,
                  kcu.REFERENCED_TABLE_SCHEMA AS to_schema,
                  kcu.REFERENCED_TABLE_NAME   AS to_table,
                  kcu.REFERENCED_COLUMN_NAME  AS to_column,
                  kcu.CONSTRAINT_NAME AS constraint_name
                FROM information_schema.KEY_COLUMN_USAGE kcu
                WHERE {where}
                ORDER BY from_schema, from_table, constraint_name, ORDINAL_POSITION
            """, params)
            return cur.fetchall()