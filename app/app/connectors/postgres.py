from __future__ import annotations
from typing import Any, Dict, List, Tuple, Optional
import psycopg2
import psycopg2.extras

class PostgresConnector:
    DIALECT = "postgres"

    def __init__(self, host="localhost", port=5432, user="postgres",
                 password="postgres", database="postgres", **kwargs: Any) -> None:
        self.host, self.port, self.user = host, int(port), user
        self.password, self.database = password, database
        self.extra = kwargs
        self.conn = None

    def connect(self) -> None:
        self.conn = psycopg2.connect(
            host=self.host, port=self.port, user=self.user,
            password=self.password, dbname=self.database, **self.extra
        )

    def close(self) -> None:
        if self.conn: self.conn.close()

    def ping(self) -> bool:
        try:
            with self.conn.cursor() as cur:
                cur.execute("SELECT 1")
            return True
        except Exception:
            return False

    def execute(self, sql: str, limit: Optional[int] = None) -> Dict[str, Any]:
        first = (sql.strip().split() or [""])[0].upper()
        if first not in {"SELECT","WITH","SHOW","EXPLAIN"}:
            raise ValueError("Only read-only queries are allowed")
        q = sql if not (limit and "limit" not in sql.lower()) else f"{sql.rstrip(';')} LIMIT {int(limit)}"
        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(q)
            rows = cur.fetchall()
            return {"rows": rows, "rowcount": len(rows)}

    def list_tables(self, schema: Optional[str] = None) -> List[Tuple[str, str]]:
        with self.conn.cursor() as cur:
            if schema:
                cur.execute("""
                  SELECT table_schema, table_name
                  FROM information_schema.tables
                  WHERE table_schema = %s AND table_type='BASE TABLE'
                  ORDER BY 1,2
                """, (schema,))
            else:
                cur.execute("""
                  SELECT table_schema, table_name
                  FROM information_schema.tables
                  WHERE table_type='BASE TABLE'
                  ORDER BY 1,2
                """)
            return cur.fetchall()

    def get_schema(self, table_schema: str, table_name: str):
        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""
              SELECT column_name, data_type, is_nullable
              FROM information_schema.columns
              WHERE table_schema = %s AND table_name = %s
              ORDER BY ordinal_position
            """, (table_schema, table_name))
            return cur.fetchall()

    def format_table(self, schema: Optional[str], table: str) -> str:
        return f'"{schema}"."{table}"' if schema else f'"{table}"'

    def get_metadata(self, schema: Optional[str] = None, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = options or {}
        inc_tables = options.get("includeTables", True)
        inc_cols = options.get("includeColumns", True)
        inc_idx = options.get("includeIndexes", True)
        inc_constr = options.get("includeConstraints", True)
        inc_sizes = options.get("includeSizes", True)
        row_mode = options.get("includeRowCounts", "estimate")

        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""
                SELECT version() AS version,
                       current_database() AS current_database,
                       current_user AS current_user,
                       current_schema() AS current_schema
            """)
            basics = cur.fetchone()

            cur.execute("""
                SELECT schema_name
                FROM information_schema.schemata
                WHERE schema_name NOT IN ('pg_catalog','information_schema')
                ORDER BY 1
            """)
            schemas = [r["schema_name"] for r in cur.fetchall()]

            out: Dict[str, Any] = {
                "dialect": self.DIALECT,
                "server": {"version": basics["version"]},
                "current_database": basics["current_database"],
                "current_user": basics["current_user"],
                "current_schema": basics["current_schema"],
                "schemas": schemas,
            }
            if not inc_tables:
                return out

            target_schema = schema or basics["current_schema"]

            # Tables (+ estimates + sizes)
            cur.execute(f"""
                SELECT
                  n.nspname AS table_schema,
                  c.relname AS table_name,
                  CASE WHEN c.relkind IN ('r','p') THEN 'BASE TABLE'
                       WHEN c.relkind='v' THEN 'VIEW'
                       WHEN c.relkind='m' THEN 'MATERIALIZED VIEW'
                       ELSE c.relkind::text END AS table_type,
                  pg_total_relation_size(c.oid) AS size_bytes,
                  c.reltuples AS row_count_estimate
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = %s
                  AND c.relkind IN ('r','p','v','m')
                ORDER BY 1,2
            """, (target_schema,))
            tables = {(r["table_schema"], r["table_name"]): {
                "schema": r["table_schema"],
                "name": r["table_name"],
                "type": r["table_type"],
                "size_bytes": r.get("size_bytes") if inc_sizes else None,
                "row_count_estimate": r.get("row_count_estimate") if row_mode != "none" else None,
            } for r in cur.fetchall()}

            # Columns
            if inc_cols and tables:
                cur.execute("""
                    SELECT table_schema, table_name, column_name, ordinal_position,
                           data_type, is_nullable, column_default
                    FROM information_schema.columns
                    WHERE table_schema = %s
                    ORDER BY table_name, ordinal_position
                """, (target_schema,))
                for c in cur.fetchall():
                    key = (c["table_schema"], c["table_name"])
                    if key not in tables: continue
                    tables[key].setdefault("columns", []).append({
                        "name": c["column_name"],
                        "ordinal": c["ordinal_position"],
                        "data_type": c["data_type"],
                        "nullable": (c["is_nullable"] == "YES"),
                        "default": c["column_default"],
                    })

            # Indexes
            if inc_idx and tables:
                cur.execute("""
                    SELECT schemaname AS table_schema, tablename AS table_name,
                           indexname AS index_name, indexdef
                    FROM pg_indexes
                    WHERE schemaname = %s
                    ORDER BY tablename, indexname
                """, (target_schema,))
                for r in cur.fetchall():
                    key = (r["table_schema"], r["table_name"])
                    if key not in tables: continue
                    tables[key].setdefault("indexes", []).append({
                        "name": r["index_name"],
                        "definition": r["indexdef"]
                    })

            # Constraints (PK + FK)
            if inc_constr and tables:
                # PK
                cur.execute("""
                    SELECT kcu.table_schema, kcu.table_name, kcu.column_name, kcu.ordinal_position
                    FROM information_schema.table_constraints tc
                    JOIN information_schema.key_column_usage kcu
                      ON tc.constraint_name = kcu.constraint_name
                     AND tc.table_schema   = kcu.table_schema
                    WHERE tc.constraint_type = 'PRIMARY KEY'
                      AND kcu.table_schema = %s
                    ORDER BY kcu.table_name, kcu.ordinal_position
                """, (target_schema,))
                for r in cur.fetchall():
                    key = (r["table_schema"], r["table_name"])
                    if key not in tables: continue
                    tables[key].setdefault("primary_key", []).append(r["column_name"])

                # FK
                cur.execute("""
                    SELECT
                      kcu.table_schema  AS from_schema,
                      kcu.table_name    AS from_table,
                      kcu.column_name   AS from_column,
                      ccu.table_schema  AS to_schema,
                      ccu.table_name    AS to_table,
                      ccu.column_name   AS to_column,
                      tc.constraint_name,
                      kcu.ordinal_position
                    FROM information_schema.table_constraints AS tc
                    JOIN information_schema.key_column_usage AS kcu
                      ON tc.constraint_name = kcu.constraint_name
                     AND tc.table_schema   = kcu.table_schema
                    JOIN information_schema.constraint_column_usage AS ccu
                      ON ccu.constraint_name = tc.constraint_name
                     AND ccu.table_schema   = tc.table_schema
                    WHERE tc.constraint_type = 'FOREIGN KEY'
                      AND kcu.table_schema = %s
                    ORDER BY from_table, tc.constraint_name, kcu.ordinal_position
                """, (target_schema,))
                fks_map: Dict[tuple, Dict[str, Any]] = {}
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
                for k, v in tables.items():
                    if "foreign_keys" in v:
                        v["foreign_keys"] = list(v["foreign_keys"].values())

            return {
                **out,
                "selected_schema": target_schema,
                "tables": list(tables.values()),
                "summary": {
                    "table_count": len(tables),
                    "schema_count": 1 if schema else len(schemas),
                    "row_counts": row_mode
                }
            }

    def get_relationships(self, schema: Optional[str] = None):
        params: List[Any] = []
        where = "tc.constraint_type = 'FOREIGN KEY'"
        if schema:
            where += " AND kcu.table_schema = %s"
            params.append(schema)
        with self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(f"""
              SELECT
                kcu.table_schema  AS from_schema,
                kcu.table_name    AS from_table,
                kcu.column_name   AS from_column,
                ccu.table_schema  AS to_schema,
                ccu.table_name    AS to_table,
                ccu.column_name   AS to_column,
                tc.constraint_name
              FROM information_schema.table_constraints AS tc
              JOIN information_schema.key_column_usage AS kcu
                ON tc.constraint_name = kcu.constraint_name
               AND tc.table_schema = kcu.table_schema
              JOIN information_schema.constraint_column_usage AS ccu
                ON ccu.constraint_name = tc.constraint_name
               AND ccu.table_schema = tc.table_schema
              WHERE {where}
              ORDER BY from_schema, from_table, tc.constraint_name, kcu.ordinal_position
            """, params)
            return cur.fetchall()