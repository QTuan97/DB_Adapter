# Local DB Host (v3-only)

![Python](https://img.shields.io/badge/Python-3.12-blue)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-brightgreen)
![Docker](https://img.shields.io/badge/Docker-Compose-informational)
![Status](https://img.shields.io/badge/API-v3_only-purple)

A lightweight FastAPI service that **executes SQL directly** against your databases (no Wren/MDL).  
Single, clean **v3** API with connectors for **Postgres**, **MySQL**, and **BigQuery**, plus **metadata** and **relationship graph** endpoints.

---

## Table of Contents
- [Features](#features)
- [Quick Start](#quick-start)
- [Configuration](#configuration)
- [API (v3)](#api-v3)
  - [Capabilities](#capabilities)
  - [Health](#health)
  - [Query](#query)
  - [Tables](#tables)
  - [Schema](#schema)
  - [Preview](#preview)
  - [Metadata](#metadata)
  - [Relationships](#relationships)
- [Request Casing & Defaults](#request-casing--defaults)
- [cURL Examples](#curl-examples)
- [Docker Networking Notes](#docker-networking-notes)
- [Sample Postgres Dataset](#sample-postgres-dataset)
- [Dialect Notes](#dialect-notes)
- [Troubleshooting](#troubleshooting)
- [Security](#security)

---

## Features
- **v3-only** HTTP API (no legacy v2)
- **Read-only by default**: executes `SELECT/WITH/SHOW/EXPLAIN/DESCRIBE`
- **Connectors**:
  - **Postgres** (psycopg2)
  - **MySQL** (PyMySQL; auto-enables `ANSI_QUOTES` so `"identifier"` works)
  - **BigQuery** (google-cloud-bigquery)
- **Rich metadata**: tables, columns, indexes, PKs, FKs, sizes, row count estimates
- **Relationship graph**: FK edges from → to (empty for BigQuery)
- **MDL/manifest**: ignored safely—you can stop sending it
- **Flexible JSON**: accepts *both* camelCase and snake_case in requests

---

## Quick Start

```bash
cd app
docker compose up --build
# API: http://localhost:8000/health
```

**Services**
- `db` — Postgres 16 (container port **5432**, host-mapped **5435**)
- `engine` — this API on **8000**

> From inside Docker, connect to Postgres at **`db:5432`** (not `localhost:5435`).

---

## Configuration

You can send credentials per request (`connection_info`) or set env defaults.

**Environment variables**
- **Postgres**: `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`
- **MySQL**: `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_DB`
- **BigQuery**: `GOOGLE_APPLICATION_CREDENTIALS`, `GCP_PROJECT_ID`, `DATASET_ID`

**Compose override example**
```yaml
# docker-compose.override.yml
services:
  engine:
    environment:
      POSTGRES_HOST: db
      POSTGRES_PORT: "5432"
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: postgres
      POSTGRES_DB: appdb
```

To reach a DB on your **host** from containers:
```yaml
services:
  engine:
    extra_hosts:
      - "host.docker.internal:host-gateway"
```
Then use `host: host.docker.internal` and your host port.

---

## API (v3)

Base URL: `http://localhost:8000`  
`{source}` ∈ `postgres | mysql | bigquery`

### Capabilities
`GET /v3/connector/{source}/functions`  
Returns the supported routes for the connector.

### Health
`POST /v3/connector/{source}/health`
```json
{ "connection_info": { /* creds */ } }
```

### Query
`POST /v3/connector/{source}/query`
```json
{
  "sql": "SELECT 1 AS ok",
  "connection_info": { /* creds */ },
  "limit": 100,
  "dry_run": false
}
```

### Tables
`POST /v3/connector/{source}/tables`
```json
{
  "connection_info": { /* creds */ },
  "schema": "public"   // MySQL: database name; BigQuery: dataset
}
```

### Schema
`POST /v3/connector/{source}/schema`
```json
{
  "connection_info": { /* creds */ },
  "table_schema": "public",
  "table_name": "orders"
}
```

### Preview
`POST /v3/connector/{source}/preview`
```json
{
  "connection_info": { /* creds */ },
  "schema": "public",   // or include in table: "public.orders"
  "table": "orders",
  "limit": 50
}
```

### Metadata
`POST /v3/connector/{source}/metadata`
```json
{
  "connection_info": { /* creds */ },
  "schema": "public",
  "includeTables": true,
  "includeColumns": true,
  "includeIndexes": true,
  "includeConstraints": true,
  "includeRowCounts": "estimate",   // "estimate" | "none"
  "includeSizes": true,
  "includeRelationships": true
}
```

### Relationships
`POST /v3/connector/{source}/relationships`
```json
{
  "connection_info": { /* creds */ },
  "schema": "public"
}
```

---

## Request Casing & Defaults

- Requests accept **both** camelCase and snake_case keys. Examples:  
  - `connectionInfo` **or** `connection_info`  
  - `dryRun` **or** `dry_run`  
  - `rowLimit` **or** `limit`  
  - `schema` **or** `database`/**dataset** (normalized per engine)
- Responses are returned in **snake_case** for consistency.
- If you provide `connection_info` in the request, it is used **as-is** (no merging with `DEFAULTS`).  
  If omitted, the server falls back to `DEFAULTS` from env vars.

You can also pass `?dryRun=true` as a **query param** on `/query`.

---

## cURL Examples

### Postgres (inside Compose → use `db:5432`)
**Health**
```bash
curl -sS -X POST http://localhost:8000/v3/connector/postgres/health   -H 'Content-Type: application/json'   -d '{"connection_info":{"host":"db","port":5432,"user":"postgres","password":"postgres","database":"appdb"}}'
```

**Query**
```bash
curl -sS -X POST http://localhost:8000/v3/connector/postgres/query   -H 'Content-Type: application/json'   -d '{
    "sql": "SELECT current_database() AS db, now() AS ts, version() AS v",
    "connection_info": {"host":"db","port":5432,"user":"postgres","password":"postgres","database":"appdb"},
    "limit": 1
  }'
```

**Tables**
```bash
curl -sS -X POST http://localhost:8000/v3/connector/postgres/tables   -H 'Content-Type: application/json'   -d '{"connection_info":{"host":"db","port":5432,"user":"postgres","password":"postgres","database":"appdb"},"schema":"public"}'
```

**Metadata**
```bash
curl -sS -X POST http://localhost:8000/v3/connector/postgres/metadata   -H 'Content-Type: application/json'   -d '{"connection_info":{"host":"db","port":5432,"user":"postgres","password":"postgres","database":"appdb"},"schema":"public"}'
```

### MySQL
```bash
curl -sS -X POST http://localhost:8000/v3/connector/mysql/health   -H 'Content-Type: application/json'   -d '{"connection_info":{"host":"mysql.my.net","port":3306,"user":"app_user","password":"S3cr3t!","database":"appdb"}}'
```

### BigQuery
```bash
export GOOGLE_APPLICATION_CREDENTIALS=/abs/path/key.json
curl -sS -X POST http://localhost:8000/v3/connector/bigquery/metadata   -H 'Content-Type: application/json'   -d '{"connection_info":{"project_id":"my-gcp-project","dataset_id":"analytics"},"schema":"analytics"}'
```

---

## Docker Networking Notes

- **Inside Compose**: use **service names** + **container ports**  
  `engine → db` = `host=db`, `port=5432`
- **From your host**: use mapped host ports (e.g., `localhost:5435`)
- **From container to host**: use `host.docker.internal` (configure via `extra_hosts` on Linux)

---

## Sample Postgres Dataset

A ready-to-import seed script (`pg_seed_appdb.sql`) creates:
- `users`, `addresses`, `categories` (self-FK), `products`, `product_categories` (M2M),
  `inventory`, `orders`, `order_items`, `payments`
- view: `v_user_order_totals`

**Load in pgAdmin**
1. Create DB **appdb**
2. Open **Query Tool** on `appdb`
3. Run the script contents

---

## Dialect Notes

- **Postgres ↔ MySQL quoting**  
  MySQL normally uses backticks; this connector enables **`ANSI_QUOTES`** so `"identifier"` works.  
  If you use double quotes for **strings**, switch them to single quotes in MySQL sessions.

- **MySQL CTEs**  
  `WITH ...` requires **MySQL 8.0+**. On 5.7, rewrite as derived tables.

- **BigQuery**  
  No enforced FKs; `/relationships` returns `[]`. Use SQL conventions instead.

---

## Troubleshooting

- **Connection refused**  
  Inside Compose, use `db:5432` (not host-mapped 5435).  
  To reach a host DB from containers, use `host.docker.internal`.

- **Auth errors**  
  Verify user/password/database and GRANTs (at least `SELECT`).

- **SSL**  
  Postgres: add `sslmode` (`require`, `verify-full`, …).  
  MySQL: pass `"ssl": {"ca": "/certs/ca.pem"}` in `connection_info`.

- **Metadata KeyError**  
  INFORMATION_SCHEMA casing differs across engines—this repo aliases columns to stable keys.

---

## Security

- The engine enforces **read-only** queries by default.  
  If you must allow writes, relax the guard in each connector’s `execute()` cautiously.
- Don’t hardcode secrets; prefer environment variables or a secret manager.
- Use network policies and TLS for remote databases.
