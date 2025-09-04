from __future__ import annotations
import os
from typing import Any, Dict, Optional
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, AliasChoices

from app.connectors.postgres import PostgresConnector
from app.connectors.mysql import MySQLConnector
from app.connectors.bigquery import BigQueryConnector

app = FastAPI(title="Local DB Host (v3-only)", version="0.3.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# -------- defaults (used when connection_info is omitted) --------
DEFAULTS = {
    "postgres": {
        "host": os.getenv("POSTGRES_HOST", "localhost"),
        "port": int(os.getenv("POSTGRES_PORT", "5432")),
        "user": os.getenv("POSTGRES_USER", "postgres"),
        "password": os.getenv("POSTGRES_PASSWORD", "postgres"),
        "database": os.getenv("POSTGRES_DB", "postgres"),
    },
    "mysql": {
        "host": os.getenv("MYSQL_HOST", "localhost"),
        "port": int(os.getenv("MYSQL_PORT", "3306")),
        "user": os.getenv("MYSQL_USER", "root"),
        "password": os.getenv("MYSQL_PASSWORD", ""),
        "database": os.getenv("MYSQL_DB", "mysql"),
    },
    "bigquery": {
        "project_id": os.getenv("GCP_PROJECT_ID"),
        "dataset_id": os.getenv("DATASET_ID"),
    },
}

# -------- models --------
class ConnBody(BaseModel):
    # connection_info / connectionInfo
    connection_info: Optional[Dict[str, Any]] = Field(
        default=None,
        validation_alias=AliasChoices("connection_info", "connectionInfo")
    )
    model_config = {"extra": "ignore"}

class QueryBody(BaseModel):
    sql: str
    connection_info: Optional[Dict[str, Any]] = Field(
        default=None,
        validation_alias=AliasChoices("connection_info", "connectionInfo")
    )
    limit: Optional[int] = Field(
        default=None,
        validation_alias=AliasChoices("limit", "rowLimit")
    )
    # dry_run / dryRun (body)
    dry_run: bool = Field(
        default=False,
        validation_alias=AliasChoices("dry_run", "dryRun")
    )
    # tolerate unknowns (e.g., manifestStr)
    model_config = {"extra": "ignore"}

class TablesBody(ConnBody):
    # MySQL: database; BigQuery: dataset; PG: schema
    schema: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("schema", "database", "dataset", "table_schema")
    )

class SchemaBody(ConnBody):
    # accepts table_schema|schema|database|dataset
    table_schema: str = Field(
        validation_alias=AliasChoices("table_schema", "schema", "database", "dataset")
    )
    # accepts table_name|table
    table_name: str = Field(
        validation_alias=AliasChoices("table_name", "table")
    )

class PreviewBody(ConnBody):
    # accepts table|table_name
    table: str = Field(validation_alias=AliasChoices("table", "table_name"))
    schema: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("schema", "table_schema", "database", "dataset")
    )
    limit: int = Field(
        default=50,
        validation_alias=AliasChoices("limit", "rowLimit")
    )

class MetadataBody(ConnBody):
    schema: Optional[str] = Field(
        default=None,
        validation_alias=AliasChoices("schema", "database", "dataset")
    )
    includeTables: bool = Field(
        default=True,
        validation_alias=AliasChoices("includeTables", "include_tables")
    )
    includeColumns: bool = Field(
        default=True,
        validation_alias=AliasChoices("includeColumns", "include_columns")
    )
    includeIndexes: bool = Field(
        default=True,
        validation_alias=AliasChoices("includeIndexes", "include_indexes")
    )
    includeConstraints: bool = Field(
        default=True,
        validation_alias=AliasChoices("includeConstraints", "include_constraints")
    )
    includeRowCounts: str = Field(
        default="estimate",    # "estimate" | "none"
        validation_alias=AliasChoices("includeRowCounts", "include_row_counts")
    )
    includeSizes: bool = Field(
        default=True,
        validation_alias=AliasChoices("includeSizes", "include_sizes")
    )
    includeRelationships: bool = Field(
        default=True,
        validation_alias=AliasChoices("includeRelationships", "include_relationships")
    )
    model_config = {"extra": "ignore"}

# -------- helpers --------
def _make_conn(source: str, info: Optional[Dict[str, Any]] = None):
    """
    Build a connector for {source}. If request provides connection_info, use it
    EXACTLY as provided (no merging with DEFAULTS). DEFAULTS are used only when
    connection_info is omitted or empty.
    """
    if source not in {"postgres", "mysql", "bigquery"}:
        raise HTTPException(status_code=400, detail="Unsupported data source")

    # Use request info if present; otherwise fall back to DEFAULTS.
    use_info: Dict[str, Any] = info or DEFAULTS.get(source, {})

    if source == "postgres":
        conn = PostgresConnector(**use_info)
    elif source == "mysql":
        conn = MySQLConnector(**use_info)
    else:  # bigquery
        conn = BigQueryConnector(**use_info)

    conn.connect()
    return conn

# -------- health --------
@app.get("/health")
def health():
    return {"ok": True, "version": app.version}

# -------- v3: functions (capabilities) --------
@app.get("/v3/connector/{source}/functions")
def v3_functions(source: str):
    return {
        "data": {
            "functions": [
                {"name": "query", "method": "POST", "path": f"/v3/connector/{source}/query"},
                {"name": "health", "method": "POST", "path": f"/v3/connector/{source}/health"},
                {"name": "tables", "method": "POST", "path": f"/v3/connector/{source}/tables"},
                {"name": "schema", "method": "POST", "path": f"/v3/connector/{source}/schema"},
                {"name": "preview", "method": "POST", "path": f"/v3/connector/{source}/preview"},
                {"name": "metadata", "method": "POST", "path": f"/v3/connector/{source}/metadata"},
                {"name": "relationships", "method": "POST", "path": f"/v3/connector/{source}/relationships"},
            ]
        }
    }

# -------- v3: health (db) --------
@app.post("/v3/connector/{source}/health")
def v3_health(source: str, body: ConnBody):
    conn = _make_conn(source, body.connection_info)
    try:
        if hasattr(conn, "ping") and conn.ping():
            return {"ok": True, "dialect": getattr(conn, "DIALECT", source)}
        # fallback: trivial query
        conn.execute("SELECT 1")
        return {"ok": True, "dialect": getattr(conn, "DIALECT", source)}
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"DB health check failed: {e}")
    finally:
        try:
            conn.close()
        except Exception:
            pass

# -------- v3: query --------
@app.post("/v3/connector/{source}/query")
def v3_query(source: str, body: QueryBody):
    corr = str(uuid4())
    if body.dry_run:
        return {"correlationId": corr, "data": {"previewSql": {"ok": True, "sql": body.sql}}}
    conn = _make_conn(source, body.connection_info)
    try:
        data = conn.execute(body.sql, limit=body.limit)
        return {"correlationId": corr, "data": data}
    finally:
        try:
            conn.close()
        except Exception:
            pass

# -------- v3: tables --------
@app.post("/v3/connector/{source}/tables")
def v3_tables(source: str, body: TablesBody):
    conn = _make_conn(source, body.connection_info)
    try:
        data = conn.list_tables(schema=body.schema)
        return {"data": data}
    finally:
        try:
            conn.close()
        except Exception:
            pass

# -------- v3: schema (columns for a table) --------
@app.post("/v3/connector/{source}/schema")
def v3_schema(source: str, body: SchemaBody):
    conn = _make_conn(source, body.connection_info)
    try:
        data = conn.get_schema(body.table_schema, body.table_name)
        return {"data": data}
    finally:
        try:
            conn.close()
        except Exception:
            pass

# -------- v3: preview (rows) --------
@app.post("/v3/connector/{source}/preview")
def v3_preview(source: str, body: PreviewBody):
    conn = _make_conn(source, body.connection_info)
    try:
        table = body.table
        schema = body.schema
        if "." in table and not schema:
            schema, table = table.split(".", 1)
        # If connector offers format_table, use it for proper quoting/backticks
        if hasattr(conn, "format_table") and callable(conn.format_table):
            table_ref = conn.format_table(schema, table)
        else:
            table_ref = f'"{schema}"."{table}"' if schema else f'"{table}"'
        sql = f"SELECT * FROM {table_ref} LIMIT {int(body.limit)}"
        data = conn.execute(sql)
        return {"data": data}
    finally:
        try:
            conn.close()
        except Exception:
            pass

# -------- v3: metadata (db info) --------
class MetadataBody(BaseModel):
    connection_info: Optional[Dict[str, Any]] = None
    schema: Optional[str] = None           # MySQL: database; Postgres: schema; BigQuery: dataset
    includeTables: bool = True
    includeColumns: bool = True
    includeIndexes: bool = True
    includeConstraints: bool = True        # PK/FK
    includeRowCounts: str = "estimate"     # "estimate" | "none"
    includeSizes: bool = True              # size_bytes (where available)
    includeRelationships: bool = True
    model_config = {"extra": "ignore"}

@app.post("/v3/connector/{source}/metadata")
def v3_metadata(source: str, body: MetadataBody):
    conn = _make_conn(source, body.connection_info)
    try:
        options = body.model_dump()
        meta = conn.get_metadata(schema=body.schema, options=options)
        if body.includeRelationships and hasattr(conn, "get_relationships"):
            try:
                meta["relationships"] = conn.get_relationships(schema=body.schema)
            except Exception as e:
                meta["relationships_error"] = str(e)
        return {"data": meta}
    finally:
        try: conn.close()
        except Exception: pass

# -------- v3: relationships (FK graph) --------
@app.post("/v3/connector/{source}/relationships")
def v3_relationships(source: str, body: TablesBody):
    conn = _make_conn(source, body.connection_info)
    try:
        data = conn.get_relationships(schema=body.schema)
        return {"data": data}
    finally:
        try:
            conn.close()
        except Exception:
            pass