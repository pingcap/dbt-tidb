import pytest

from dbt.adapters.tidb.connections import TiDBConnectionManager
from dbt.adapters.tidb.impl import TiDBAdapter
from dbt.tests.util import run_dbt


class TestIncrementalSafety:
    @pytest.fixture(scope="class")
    def models(self):
        return {
            "collision.sql": """
                {{ config(materialized='incremental') }}
                select 1 as id, 2 as payload
            """,
            "fresh.sql": """
                {{ config(materialized='incremental', unique_key='id',
                          pre_hook=[
                              "create temporary table {{ this.schema }}.fresh__dbt_tmp (id int)",
                              "insert into {{ this.schema }}.fresh__dbt_tmp values (99)"
                          ]) }}
                select 1 as id
            """,
            "shadowed.sql": """
                {{ config(materialized='incremental', unique_key='id') }}
                select 1 as id
            """,
        }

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

    def test_stale_temporary_table(self, project):
        for _ in range(2):
            run_dbt(["run", "-s", "fresh"])
        assert project.run_sql(
            f"select id from {project.test_schema}.fresh", fetch="all"
        ) == [(1,)]

    def test_persistent_table_with_temporary_name_survives(self, project):
        user_table = f"{project.test_schema}.shadowed__dbt_tmp"
        project.run_sql(f"create table {user_table} (id int)")
        project.run_sql(f"insert into {user_table} values (7)")
        for _ in range(3):
            run_dbt(["run", "-s", "shadowed"])
        assert project.run_sql(f"select id from {user_table}", fetch="all") == [(7,)]
        assert project.run_sql(
            f"select id from {project.test_schema}.shadowed", fetch="all"
        ) == [(1,)]


class TestSnapshotSafety:
    @pytest.fixture(scope="class")
    def snapshots(self):
        return {
            "history.sql": """
                {% snapshot history %}
                {{ config(check_cols='all', unique_key='id', strategy='check',
                          pre_hook='set autocommit = 1', target_database=database, target_schema=schema) }}
                select 1 as id, {{ var('value', 1) }} as payload
                {% endsnapshot %}
            """,
        }

    def test_failed_insert_rolls_back_update(self, project, monkeypatch):
        run_dbt(["snapshot"])
        target = f"{project.test_schema}.history"
        original = TiDBConnectionManager.add_query
        updates = []

        def fail_insert(self, sql, *args, **kwargs):
            if "DBT_INTERNAL_SOURCE.dbt_change_type = 'insert'" in sql:
                sql = f"insert into {target} (missing_column) values (1)"
            result = original(self, sql, *args, **kwargs)
            if "DBT_INTERNAL_SOURCE.dbt_change_type = 'update'" in sql:
                updates.append(result[1].rowcount)
            return result

        with monkeypatch.context() as patch:
            patch.setattr(TiDBConnectionManager, "add_query", fail_insert)
            result = run_dbt(["snapshot", "--vars", "{value: 2}"], expect_pass=False)
        assert "missing_column" in result[0].message
        assert updates == [1]
        assert project.run_sql(
            f"select payload, dbt_valid_to from {target}", fetch="all"
        ) == [(1, None)]
