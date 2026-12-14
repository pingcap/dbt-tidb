"""Incremental safety on TiDB versions before v5.3.0.

These versions create `CREATE TEMPORARY TABLE` as an ordinary table and run
`DROP TEMPORARY TABLE` as `DROP TABLE`. The adapter therefore never drops an
existing `<model>__dbt_tmp` table there, and drops the one it created at the
end of each run.
"""

import pytest

from dbt.adapters.tidb.impl import TiDBAdapter
from dbt.tests.util import get_connection, run_dbt


def tmp_tables(project, name):
    return project.run_sql(
        "select table_name from information_schema.tables "
        f"where table_schema = '{project.test_schema}' "
        f"and table_name = '{name}__dbt_tmp'",
        fetch="all",
    )


class TestIncrementalSafetyBeforeV53:
    @pytest.fixture(scope="class")
    def models(self):
        return {
            "collision.sql": """
                {{ config(materialized='incremental') }}
                select 1 as id, 2 as payload
            """,
            "repeat.sql": """
                {{ config(materialized='incremental', unique_key='id') }}
                select 1 as id
            """,
            "guarded.sql": """
                {{ config(materialized='incremental', unique_key='id') }}
                select 1 as id
            """,
        }

    def test_server_lacks_local_temporary_tables(self, project):
        with get_connection(project.adapter):
            assert project.adapter.supports_local_temporary_tables() is False

    def test_existing_target_on_cache_miss(self, project, monkeypatch):
        target = f"{project.test_schema}.collision"
        project.run_sql(f"create table {target} (payload int, id int)")
        project.run_sql(f"insert into {target} values (2, 1)")
        with monkeypatch.context() as patch:
            patch.setattr(
                TiDBAdapter, "list_relations_without_caching", lambda *a, **kw: []
            )
            result = run_dbt(["run", "-s", "collision"], expect_pass=False)
        assert "1050" in result[0].message
        assert project.run_sql(f"select * from {target}", fetch="all") == [(2, 1)]

    def test_repeated_runs_leave_no_temporary_table(self, project):
        for _ in range(3):
            run_dbt(["run", "-s", "repeat"])
            assert tmp_tables(project, "repeat") == []
        assert project.run_sql(
            f"select id from {project.test_schema}.repeat", fetch="all"
        ) == [(1,)]

    def test_existing_temporary_name_fails_closed(self, project):
        run_dbt(["run", "-s", "guarded"])
        user_table = f"{project.test_schema}.guarded__dbt_tmp"
        project.run_sql(f"create table {user_table} (id int)")
        project.run_sql(f"insert into {user_table} values (7)")
        result = run_dbt(["run", "-s", "guarded"], expect_pass=False)
        assert "already exists" in result[0].message
        assert project.run_sql(f"select id from {user_table}", fetch="all") == [(7,)]
