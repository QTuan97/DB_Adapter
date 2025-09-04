from __future__ import annotations
from typing import Any, Dict, Optional, List, Tuple
import os
try:
    from google.cloud import bigquery
except Exception:
    bigquery = None

class BigQueryConnector:
    DIALECT = "bigquery"

    def __init__(self, project_id: Optional[str] = None, dataset_id: Optional[str] = None, **kwargs: Any) -> None:
        self.project_id = project_id or os.getenv("GCP_PROJECT_ID")
        self.dataset_id = dataset_id or os.getenv("DATASET_ID")
        self.client = None
        self.kwargs = kwargs

    def connect(self) -> None:
        if bigquery is None:
            raise RuntimeError("google-cloud-bigquery not installed")
        self.client = bigquery.Client(project=self.project_id, **self.kwargs)

    def close(self) -> None:
        pass

    def ping(self) -> bool:
        try:
            list(self.client.list_datasets(max_results=1))
            return True
        except Exception:
            return False

    def execute(self, sql: str, limit: Optional[int] = None) -> Dict[str, Any]:
        if self.client is None: raise RuntimeError("Not connected")
        q = sql if not (limit and "limit" not in sql.lower()) else f"{sql.rstrip(';')} LIMIT {int(limit)}"
        job = self.client.query(q)
        rows = [dict(r) for r in job.result()]
        return {"rows": rows, "rowcount": len(rows)}

    def list_tables(self, schema: Optional[str] = None) -> List[Tuple[str, str]]:
        if self.client is None: raise RuntimeError("Not connected")
        dataset_id = schema or self.dataset_id
        if not dataset_id:
            raise ValueError("No dataset_id provided")
        tables = list(self.client.list_tables(self.client.dataset(dataset_id)))
        return [(dataset_id, t.table_id) for t in tables]

    def get_schema(self, table_schema: str, table_name: str):
        if self.client is None: raise RuntimeError("Not connected")
        table = self.client.get_table(f"{self.project_id}.{table_schema}.{table_name}")
        return [{"column_name": f.name, "data_type": f.field_type, "is_nullable": (f.mode != "REQUIRED")} for f in table.schema]

    def format_table(self, schema: Optional[str], table: str) -> str:
        if self.project_id and schema:
            return f"`{self.project_id}.{schema}.{table}`"
        return f"`{schema}.{table}`" if schema else f"`{table}`"

    def get_metadata(self, schema: Optional[str] = None, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if self.client is None:
            raise RuntimeError("Not connected")
        options = options or {}
        inc_cols = options.get("includeColumns", True)

        datasets = [d.dataset_id for d in self.client.list_datasets()]
        out: Dict[str, Any] = {
            "dialect": self.DIALECT,
            "project_id": self.project_id,
            "datasets": datasets,
            "notes": "BigQuery INFORMATION_SCHEMA is per-dataset; foreign keys aren’t enforced."
        }
        if not schema and not self.dataset_id:
            return out

        ds = schema or self.dataset_id
        # TABLES with row_count & size_bytes from INFORMATION_SCHEMA
        q = f"""
          SELECT table_name, table_type, row_count, size_bytes, creation_time, last_modified_time
          FROM `{self.project_id}.{ds}.INFORMATION_SCHEMA.TABLES`
          ORDER BY table_name
        """
        tables_res = [dict(r) for r in self.client.query(q).result()]
        tables = {r["table_name"]: {
            "schema": ds, "name": r["table_name"], "type": r["table_type"],
            "row_count": r.get("row_count"), "size_bytes": r.get("size_bytes"),
            "created": r.get("creation_time"), "updated": r.get("last_modified_time"),
        } for r in tables_res}

        if inc_cols and tables:
            cq = f"""
              SELECT table_name, column_name, ordinal_position, data_type, is_nullable
              FROM `{self.project_id}.{ds}.INFORMATION_SCHEMA.COLUMNS`
              ORDER BY table_name, ordinal_position
            """
            for r in self.client.query(cq).result():
                t = tables.get(r["table_name"])
                if not t: continue
                t.setdefault("columns", []).append({
                    "name": r["column_name"], "ordinal": r["ordinal_position"],
                    "data_type": r["data_type"], "nullable": (r["is_nullable"] == "YES")
                })

        out.update({
            "selected_dataset": ds,
            "tables": list(tables.values()),
            "summary": {"table_count": len(tables), "schema_count": len(datasets)}
        })
        return out

    def get_relationships(self, schema: Optional[str] = None):
        # BigQuery has no FK constraints; return empty list.
        return []