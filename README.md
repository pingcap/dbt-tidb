<p align="center">
  <img src="https://github.com/pingcap/tidb/blob/21847fe58b51807696debf0f7650af948f2aa3e2/docs/logo_with_text.png" alt="TiDB logo" />
  <img src="https://raw.githubusercontent.com/dbt-labs/dbt/ec7dee39f793aa4f7dd3dae37282cc87664813e4/etc/dbt-logo-full.svg" alt="dbt logo" width="250"/>
</p>

# dbt-tidb

![PyPI](https://img.shields.io/pypi/v/dbt-tidb)
![PyPI - Python Version](https://img.shields.io/pypi/pyversions/dbt-tidb)
![PyPI - Downloads](https://img.shields.io/pypi/dw/dbt-tidb)
[![Integration Test](https://github.com/pingcap/dbt-tidb/actions/workflows/main.yml/badge.svg)](https://github.com/pingcap/dbt-tidb/actions/workflows/main.yml)

The `dbt-tidb` package contains all of the code enabling [dbt](https://getdbt.com) to work with 
[TiDB](https://en.pingcap.com/tidb/).

This repository is partly based on [dbt-mysql](https://github.com/dbeatty10/dbt-mysql).
Thanks to them for their excellent work.

## Table of Contents
 * [Installation](#installation)
 * [Supported features](#supported-features)
 * [Supported functions](#supported-functions)
 * [Profile Configuration](#profile-configuration)
 * [Database User Privileges](#database-user-privileges)
 * [Running Tests](#running-tests)
 * [Example](#example)
 * [Contributing](#contributing)

## Installation
Compile by source code.

```bash
$ git clone https://github.com/pingcap/dbt-tidb.git
$ cd dbt-tidb
$ pip install .
```
Also, you can get it from pypi.

```bash
$ pip install dbt-tidb
```
## Supported features

|    TiDB 4.X    | TiDB 5.0 ~ 5.2 |   TiDB >= 5.3    |           Feature           |
|:--------------:|:--------------:|:----------------:|:---------------------------:|
|       ✅        |       ✅       |        ✅        |    Table materialization    |
|       ✅        |       ✅       |        ✅        |    View materialization     |
|       ❌        |       ❌       |        ✅        | Incremental materialization |
|       ❌        |       ✅       |        ✅        |  Ephemeral materialization  |
|       ✅        |       ✅       |        ✅        |            Seeds            |
|       ✅        |       ✅       |        ✅        |           Sources           |
|       ✅        |       ✅       |        ✅        |      Custom data tests      |
|       ✅        |       ✅       |        ✅        |        Docs generate        |
|       ❌        |       ❌       |        ✅        |          Snapshots          |
|       ✅        |       ✅       |        ✅        |      Connection retry       |
|       ✅        |       ✅       |        ✅        |            Grant            |

Note: 

* TiDB 4.0 ~ 5.0 does not support [CTE](https://docs.pingcap.com/tidb/dev/sql-statement-with), 
  you should avoid using `WITH` in your SQL code.
* TiDB 4.0 ~ 5.2 does not support creating a [temporary table or view](https://docs.pingcap.com/tidb/v5.2/sql-statement-create-table#:~:text=sec\)-,MySQL%20compatibility,-TiDB%20does%20not).
* TiDB 4.X does not support using SQL func in `CREATE VIEW`, avoid it in your SQL code. 
  You can find more detail [here](https://github.com/pingcap/tidb/pull/27252).

## Supported functions

cross-db macros are moved from dbt-utils into dbt-core, so you can use the following functions directly, see [dbt-util](https://github.com/dbt-labs/dbt-utils) on how to use them.
- bool_or
- cast_bool_to_text
- dateadd
- datediff
- date_trunc
- hash
- safe_cast
- split_part
- last_day
- cast_bool_to_text
- concat
- escape_single_quotes
- except
- intersect
- length
- position
- replace
- right
- listagg (not support yet)

> pay attention that datediff is a little different from dbt-util that it will round down rather than round up.

## Profile Configuration

Configure your TiDB target in `profiles.yml`. Keep passwords out of this file
and out of version control. Use a secret manager or your CI system's secret
store to set `DBT_ENV_SECRET_TIDB_PASSWORD` in the environment where dbt runs.

dbt reads the password through [`env_var()`](https://docs.getdbt.com/reference/dbt-jinja-functions/env_var)
when it loads the profile. The `DBT_ENV_SECRET_` prefix tells dbt to mask the
value in its logs.

```yaml
your_profile_name:
  target: dev
  outputs:
    dev:
      type: tidb
      server: tidb.example.com
      port: 4000
      schema: database_name
      username: tidb_username
      password: "{{ env_var('DBT_ENV_SECRET_TIDB_PASSWORD') }}"
      retries: 2
      # ssl_ca: /path/to/ca.pem  # if a custom CA is needed
```

The [sample profile](https://github.com/pingcap/dbt-tidb/blob/main/dbt/include/tidb/sample_profiles.yml)
uses `DBT_ENV_SECRET_TIDB_PASSWORD` for development and
`DBT_ENV_SECRET_TIDB_PROD_PASSWORD` for production. Set only the variable for
your target, then run `dbt debug --target dev` or `dbt debug --target prod`
to check the connection.

Use a TiDB account that requires a password. If the selected variable is
unset, dbt Core 1.6 can try to connect without a password. Check that the
variable is set if TiDB reports an authentication error.

| Option           | Description                                           | Required? | Example                        |
|------------------|-------------------------------------------------------|-----------|--------------------------------|
| type             | The specific adapter to use                           | Required  | `tidb`                         |
| server           | The server (hostname) to connect to                   | Required  | `yourorg.tidb.com`             |
| port             | The port to use                                       | Required  | `4000`                         |
| schema           | Specify the schema (database) to build models into    | Required  | `analytics`                    |
| username         | The username to use to connect to the server          | Required  | `dbt_admin`                    |
| password         | The password to use for authenticating to the server  | Required  | `"{{ env_var('DBT_ENV_SECRET_TIDB_PASSWORD') }}"` |
| retries          | The retry times for connection to TiDB (1 in default) | Optional  | `2`                            |
| ssl_ca | Path to the trusted CA certificate in PEM format | Optional | `/path/to/ca.pem` |
| ssl_cert | Path to the client certificate in PEM format | Optional | `/path/to/client-cert.pem` |
| ssl_key | Path to the client private key in PEM format | Optional | `/path/to/client-key.pem` |
| ssl_verify_cert | Verify the server certificate (default: true) | Optional | `true` |
| ssl_verify_identity | Verify the server hostname (default: true) | Optional | `true` |

Connections require TLS with certificate and hostname verification by default.
The `server` hostname must match the certificate. Set `ssl_ca` if the server's
CA is not trusted by the system. Existing profiles using plaintext, self-signed
certificates, or a mismatched hostname will now fail until configured correctly.
For a trusted local development server without TLS, explicitly set both
`ssl_verify_cert: false` and `ssl_verify_identity: false`. This weakens server
authentication and allows fallback to plaintext.
Client-side `LOAD DATA LOCAL INFILE` is disabled for all connections.

When creating tables from query results, the adapter validates column types
returned by TiDB. Unsupported type declarations, including `ENUM` or `SET`
members containing backslashes, fail with an error rather than being inserted
into SQL. This validation does not change existing tables.

Table materializations use uniquely named staging views for column metadata.
Failed runs can leave `__dbt_stage_` views behind; remove abandoned views only
after confirming their builds are no longer running. Use separate schemas and
database privileges to isolate tenants: a staging view is visible to other
principals with access to its schema.

## Database User Privileges

The `grants` config supports only `SELECT`, `INSERT`, `UPDATE`, and `DELETE`
(case insensitive). Other privilege values fail before DCL execution. Grantees
must be non-empty user names and target accounts at host `%`. Each name is
quoted as one user name; SQL fragments and `user@host` account expressions are
not interpreted. Empty, whitespace-only, and non-string grantees fail before
DCL execution. Grant reconciliation also fails if it discovers anonymous or
host-scoped accounts holding these table privileges. Review and manage those
grants separately before retrying; the adapter does not silently ignore or
revoke them from a different account.

Use a dedicated dbt account with privileges limited to its source tables and
target schemas. `SUPER` is not required. Grant only the privileges needed by the
materializations and commands you use:

| Operation | Privileges | Scope |
|-----------|------------|-------|
| Read source data | `SELECT` | Source tables or views |
| Build tables and staging views, insert data, and replace or rename relations | `SELECT`, `CREATE`, `CREATE VIEW`, `INSERT`, `DROP`, `ALTER` | dbt target schemas |
| Incremental delete+insert | `DELETE` | Incremental target tables |
| Update snapshots or expand column types | `UPDATE`, `ALTER` (plus `CREATE` and `INSERT` for applicable ALTER operations) | Affected target tables |
| Create temporary tables | `CREATE TEMPORARY TABLES` | Schemas where temporary tables are created |
| Inspect view definitions | `SHOW VIEW` | Relevant views |
| Manage model `grants` | The privileges being granted or revoked, with `GRANT OPTION`; `SELECT` on `mysql.tables_priv` for grant discovery | Managed target relations; `mysql.tables_priv` for metadata reads |

Pre-create grantee accounts through a separate administrator. Grant management
does not require giving the dbt account `CREATE USER` or write access to `mysql.*`.
Avoid global grants on `*.*`. Project SQL and hooks may require additional
privileges; review those separately. See [TiDB privilege management](https://docs.pingcap.com/tidb/stable/privilege-management/)
for operation-specific requirements. Changing this documentation does not revoke
privileges already assigned to existing accounts; review and remove unnecessary
grants separately.

## Running Tests

See [tests/README.md](tests/README.md) for details on running the integration tests.

## Example

Click [here](https://github.com/pingcap/dbt-tidb/wiki/Primer-Tutorial-%7C-How-to-use-dbt-with-TiDB) to see a simple example about using dbt with dbt-tidb.

## Contributing

Welcome to contribute for dbt-tidb. See [Contributing Guide](CONTRIBUTING.md) for more information.
