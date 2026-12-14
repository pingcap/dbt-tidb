from concurrent.futures import Future
from dataclasses import asdict
import re
from uuid import uuid4
from typing import Optional, List, Dict, Any, Iterable
import agate
import mysql.connector
from mysql.connector.errorcode import ER_BAD_DB_ERROR

import dbt
import dbt.exceptions

from dbt.adapters.base.impl import catch_as_completed
from dbt.adapters.sql import SQLAdapter
from dbt.adapters.tidb import TiDBConnectionManager
from dbt.adapters.tidb import TiDBRelation
from dbt.adapters.tidb import TiDBColumn
from dbt.adapters.tidb.relation import quote_identifier
from dbt.adapters.base import BaseRelation, available
from dbt.clients.agate_helper import DEFAULT_TYPE_TESTER
from dbt.events import AdapterLogger
from dbt.utils import executor

logger = AdapterLogger("tidb")

LIST_SCHEMAS_MACRO_NAME = "list_schemas"
LIST_RELATIONS_MACRO_NAME = "list_relations_without_caching"

# TiDB reports VERSION() as "<MySQL version>-TiDB-v<TiDB version>",
# for example "5.7.25-TiDB-v5.1.4" or "8.0.11-TiDB-v7.5.0".
TIDB_VERSION_PATTERN = re.compile(r"-TiDB-v(\d+)\.(\d+)")
# First release with session-scoped (local) temporary tables. Earlier releases
# parse CREATE TEMPORARY TABLE but create an ordinary table, and execute
# DROP TEMPORARY TABLE as DROP TABLE.
LOCAL_TEMPORARY_TABLES_SINCE = (5, 3)


def local_temporary_tables_supported(version: str) -> bool:
    match = TIDB_VERSION_PATTERN.search(version or "")
    if match is None:
        raise dbt.exceptions.DbtRuntimeError(
            "Cannot determine the TiDB version from VERSION() = {!r}".format(version)
        )
    return (int(match.group(1)), int(match.group(2))) >= LOCAL_TEMPORARY_TABLES_SINCE


class TiDBAdapter(SQLAdapter):
    Relation = TiDBRelation
    Column = TiDBColumn
    ConnectionManager = TiDBConnectionManager

    @classmethod
    def date_function(cls):
        return "current_date()"

    @classmethod
    def convert_datetime_type(cls, agate_table: agate.Table, col_idx: int) -> str:
        return "timestamp"

    @classmethod
    def convert_number_type(cls, agate_table: agate.Table, col_idx: int) -> str:
        decimals = agate_table.aggregate(agate.MaxPrecision(col_idx))  # type: ignore[attr-defined]
        return "float" if decimals else "integer"

    def quote(self, identifier):
        return quote_identifier(identifier)

    @available
    def staging_view_name(self):
        return "__dbt_stage_" + uuid4().hex

    @available
    def supports_local_temporary_tables(self) -> bool:
        cached = getattr(self, "_local_temporary_tables", None)
        if cached is None:
            _, table = self.execute("select version()", fetch=True)
            cached = local_temporary_tables_supported(table[0][0])
            self._local_temporary_tables = cached
        return cached

    @available
    def sql_string_literal(self, value):
        return "CONVERT(X'{}' USING utf8mb4)".format(value.encode("utf-8").hex())

    @available
    def relation_type_sql(self, value):
        if value not in ("table", "view"):
            raise dbt.exceptions.DbtRuntimeError(
                "Unsupported relation type: {!r}".format(value)
            )
        return value

    @available
    def privilege_sql(self, value):
        if not isinstance(value, str) or value.lower() not in (
            "select",
            "insert",
            "update",
            "delete",
        ):
            raise dbt.exceptions.DbtRuntimeError(
                "Unsupported grant privilege: {!r}. "
                "Supported privileges: select, insert, update, delete".format(value)
            )
        return value.lower()

    @available
    def grantee_sql(self, value):
        if not isinstance(value, str) or not value.strip():
            raise dbt.exceptions.DbtRuntimeError(
                "Invalid grant grantee: {!r}. Expected a non-empty user name".format(
                    value
                )
            )
        return self.quote(value) + "@'%'"

    @available
    def standardize_grants_dict(self, grants_table: agate.Table) -> dict:
        for row in grants_table:
            if row["host"] != "%":
                raise dbt.exceptions.DbtRuntimeError(
                    "Cannot reconcile grants for account {!r}@{!r}. "
                    "The grants config supports only user accounts at host '%'; "
                    "manage host-scoped grants separately before retrying".format(
                        row["grantee"], row["host"]
                    )
                )
            self.grantee_sql(row["grantee"])
        return super().standardize_grants_dict(grants_table)

    @available
    def column_type_sql(self, value):
        # SHOW COLUMNS returns SQL type syntax, not an identifier. Only accept a
        # type declaration, never arbitrary SQL following the type.
        numeric = r"(?:\(\s*\d+\s*(?:,\s*\d+\s*)?\))?"
        names = (
            r"(?:tinyint|smallint|mediumint|int|integer|bigint|decimal|numeric|"
            r"float|double|real|bit|bool|boolean|char|varchar|binary|varbinary|"
            r"tinytext|text|mediumtext|longtext|tinyblob|blob|mediumblob|longblob|"
            r"date|datetime|timestamp|time|year|json|vector)"
        )
        # Backslashes are rejected because their meaning changes with SQL mode.
        member = r"'(?:[^'\\]|'')*'"
        enum = r"(?:enum|set)\(\s*" + member + r"(?:\s*,\s*" + member + r")*\s*\)"
        pattern = (
            r"(?:"
            + names
            + numeric
            + r"(?:\s+unsigned)?(?:\s+zerofill)?|"
            + enum
            + r")"
        )
        if not isinstance(value, str) or not re.fullmatch(
            pattern, value, re.IGNORECASE
        ):
            raise dbt.exceptions.DbtRuntimeError(
                "Unsupported column type: {!r}".format(value)
            )
        return value

    def list_relations_without_caching(
        self, schema_relation: TiDBRelation
    ) -> List[TiDBRelation]:
        kwargs = {"schema_relation": schema_relation}
        try:
            results = self.execute_macro(LIST_RELATIONS_MACRO_NAME, kwargs=kwargs)
        except dbt.exceptions.DbtRuntimeError as e:
            cause = e.__cause__
            if (
                isinstance(cause, mysql.connector.Error)
                and cause.errno == ER_BAD_DB_ERROR
            ):
                logger.warning(
                    f"Unknown database during relation discovery: {schema_relation}"
                )
                return []
            raise

        relations = []
        for row in results:
            if len(row) != 4:
                raise dbt.exceptions.DbtRuntimeError(
                    "Invalid value from "
                    f'"tidb__list_relations_without_caching({kwargs})", '
                    f"got {len(row)} values, expected 4"
                )
            _, name, _schema, relation_type = row
            relation = self.Relation.create(
                schema=_schema, identifier=name, type=relation_type
            )
            relations.append(relation)

        return relations

    def get_columns_in_relation(self, relation: Relation) -> List[TiDBColumn]:
        rows: List[agate.Row] = super().get_columns_in_relation(relation)
        return self.parse_show_columns(relation, rows)

    def _get_columns_for_catalog(
        self, relation: TiDBRelation
    ) -> Iterable[Dict[str, Any]]:
        columns = self.get_columns_in_relation(relation)

        for column in columns:
            # convert TiDBColumns into catalog dicts
            as_dict = asdict(column)
            as_dict["column_name"] = as_dict.pop("column", None)
            as_dict["column_type"] = as_dict.pop("dtype")
            as_dict["table_database"] = None
            yield as_dict

    def get_relation(
        self, database: str, schema: str, identifier: str
    ) -> Optional[BaseRelation]:
        if not self.Relation.get_default_include_policy().database:
            database = None

        return super().get_relation(database, schema, identifier)

    def parse_show_columns(
        self, relation: Relation, raw_rows: List[agate.Row]
    ) -> List[TiDBColumn]:
        return [
            TiDBColumn(
                table_database=None,
                table_schema=relation.schema,
                table_name=relation.name,
                table_type=relation.type,
                table_owner=None,
                table_stats=None,
                column=column.column,
                column_index=idx,
                dtype=column.dtype,
            )
            for idx, column in enumerate(raw_rows)
        ]

    def get_catalog(self, manifest):
        schema_map = self._get_catalog_schemas(manifest)

        if len(schema_map) > 1:
            raise dbt.exceptions.CompilationError(
                f"Expected only one database in get_catalog, found "
                f"{list(schema_map)}"
            )

        with executor(self.config) as tpe:
            futures: List[Future[agate.Table]] = []
            for info, schemas in schema_map.items():
                for schema in schemas:
                    futures.append(
                        tpe.submit_connected(
                            self,
                            schema,
                            self._get_one_catalog,
                            info,
                            [schema],
                            manifest,
                        )
                    )
            catalogs, exceptions = catch_as_completed(futures)
        return catalogs, exceptions

    def _get_one_catalog(
        self,
        information_schema,
        schemas,
        manifest,
    ) -> agate.Table:
        if len(schemas) != 1:
            raise dbt.exceptions.CompilationError(
                f"Expected only one schema in tidb _get_one_catalog, found "
                f"{schemas}"
            )

        database = information_schema.database
        schema = list(schemas)[0]

        columns: List[Dict[str, Any]] = []
        for relation in self.list_relations(database, schema):
            logger.debug("Getting table schema for relation {}", str(relation))
            columns.extend(self._get_columns_for_catalog(relation))
        return agate.Table.from_object(columns, column_types=DEFAULT_TYPE_TESTER)

    def check_schema_exists(self, database, schema):
        results = self.execute_macro(
            LIST_SCHEMAS_MACRO_NAME, kwargs={"database": database}
        )

        exists = True if schema in [row[0] for row in results] else False
        return exists

    # Methods used in adapter tests
    def update_column_sql(
        self,
        dst_name: str,
        dst_column: str,
        clause: str,
        where_clause: Optional[str] = None,
    ) -> str:
        clause = f"update {dst_name} set {dst_column} = {clause}"
        if where_clause is not None:
            clause += f" where {where_clause}"
        return clause

    def timestamp_add_sql(
        self, add_to: str, number: int = 1, interval: str = "hour"
    ) -> str:
        # for backwards compatibility, we're compelled to set some sort of
        # default. A lot of searching has lead me to believe that the
        # '+ interval' syntax used in postgres/redshift is relatively common
        # and might even be the SQL standard's intention.
        return f"date_add({add_to}, interval {number} {interval})"

    def string_add_sql(
        self,
        add_to: str,
        value: str,
        location="append",
    ) -> str:
        if location == "append":
            return f"concat({add_to}, '{value}')"
        elif location == "prepend":
            return f"concat({value}, '{add_to}')"
        else:
            raise dbt.exceptions.DbtRuntimeError(
                f'Got an unexpected location value of "{location}"'
            )

    def get_rows_different_sql(
        self,
        relation_a: TiDBRelation,
        relation_b: TiDBRelation,
        column_names: Optional[List[str]] = None,
    ) -> str:
        # This method only really exists for test reasons
        names: List[str]
        if column_names is None:
            columns = self.get_columns_in_relation(relation_a)
            names = sorted((self.quote(c.name) for c in columns))
        else:
            names = sorted((self.quote(n) for n in column_names))

        alias_a = "A"
        alias_b = "B"
        columns_csv_a = ", ".join([f"{alias_a}.{name}" for name in names])
        columns_csv_b = ", ".join([f"{alias_b}.{name}" for name in names])
        join_condition = " AND ".join(
            [f"{alias_a}.{name} = {alias_b}.{name}" for name in names]
        )
        first_column = names[0]

        # MySQL doesn't have an EXCEPT or MINUS operator, so we need to simulate it
        COLUMNS_EQUAL_SQL = """
        SELECT
            row_count_diff.difference as row_count_difference,
            diff_count.num_missing as num_mismatched
        FROM (
            SELECT
                1 as id,
                table_a.num_rows - table_b.num_rows as difference
            FROM
                (SELECT COUNT(*) as num_rows FROM {relation_a}) as table_a,
                (SELECT COUNT(*) as num_rows FROM {relation_b}) as table_b
            ) as row_count_diff
        INNER JOIN (
            SELECT
                1 as id,
                COUNT(*) as num_missing FROM (

                    SELECT
                        {columns_a}
                    FROM {relation_a} as {alias_a}
                    LEFT OUTER JOIN {relation_b} as {alias_b}
                        ON {join_condition}
                    WHERE {alias_b}.{first_column} is null

                    UNION ALL

                    SELECT
                        {columns_b}
                    FROM {relation_b} as {alias_b}
                    LEFT OUTER JOIN {relation_a} as {alias_a}
                        ON {join_condition}
                    WHERE {alias_a}.{first_column} is null

                ) as missing
            ) as diff_count ON row_count_diff.id = diff_count.id
        """.strip()

        sql = COLUMNS_EQUAL_SQL.format(
            alias_a=alias_a,
            alias_b=alias_b,
            first_column=first_column,
            columns_a=columns_csv_a,
            columns_b=columns_csv_b,
            join_condition=join_condition,
            relation_a=str(relation_a),
            relation_b=str(relation_b),
        )

        return sql

    def valid_incremental_strategies(self):
        """The set of standard builtin strategies which this adapter supports out-of-the-box.
        Not used to validate custom strategies defined by end users.
        """
        return ["delete+insert"]
