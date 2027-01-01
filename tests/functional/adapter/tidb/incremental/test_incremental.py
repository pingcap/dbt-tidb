import pytest
from dbt.tests.util import run_dbt

from dbt.tests.adapter.incremental.test_incremental_unique_id import (
    BaseIncrementalUniqueKey,
)


class TestIncrementalUniqueKeyTiDB(BaseIncrementalUniqueKey):
    pass


class TestCompositeIncrementalKeyTiDB:
    @pytest.fixture(scope="class")
    def models(self):
        return {
            "composite.sql": """
                {{ config(materialized='incremental', unique_key=['k1', 'k2']) }}
                {% if is_incremental() %}
                    select 'a' as k1, 2 as k2, 'new' as payload
                    union all select 'b', 1, 'new'
                    union all select 'c', 3, 'new'
                {% else %}
                    select 'a' as k1, 1 as k2, 'old' as payload
                    union all select 'b', 2, 'old'
                    union all select 'c', 3, 'old'
                {% endif %}
            """,
        }

    def test_preserves_unmatched_tuples(self, project):
        assert len(run_dbt(["run"])) == 1
        expected = [
            ("a", 1, "old"),
            ("a", 2, "new"),
            ("b", 1, "new"),
            ("b", 2, "old"),
            ("c", 3, "new"),
        ]
        # Repeat the batch to check replacement without accumulating duplicates.
        for _ in range(2):
            assert len(run_dbt(["run"])) == 1
            rows = project.run_sql(
                f"select k1, k2, payload from {project.test_schema}.composite "
                "order by k1, k2",
                fetch="all",
            )
            assert [tuple(row) for row in rows] == expected


class TestIncrementalPredicatesTiDB:
    @pytest.fixture(
        scope="class",
        params=[
            {
                "+incremental_strategy": "delete+insert",
                "+unique_key": "id",
                "+incremental_predicates": ["yr >= 2025"],
            },
            {"+unique_key": ["id", "tenant_id"], "+predicates": ["yr >= 2025"]},
            {
                "+incremental_strategy": "custom",
                "+unique_key": "id",
                # dbt Core 1.6 gives predicates precedence when both are set.
                "+predicates": ["yr >= 2025"],
                "+incremental_predicates": ["yr >= 2026"],
            },
        ],
        ids=["delete_insert", "default", "custom"],
    )
    def project_config_update(self, request):
        return {"models": request.param}

    @pytest.fixture(scope="class")
    def macros(self):
        return {
            "custom.sql": """
                {% macro get_incremental_custom_sql(arg_dict) %}
                    {% for key in ['incremental_predicates', 'predicates'] %}
                        {% if arg_dict.get(key) != ['yr >= 2025'] %}
                            {{ exceptions.raise_compiler_error("Unexpected value for " ~ key) }}
                        {% endif %}
                    {% endfor %}
                    {{ return(get_incremental_delete_insert_sql(arg_dict)) }}
                {% endmacro %}
            """,
        }

    @pytest.fixture(scope="class")
    def models(self):
        return {
            "filtered.sql": """
                {{ config(materialized='incremental') }}
                {% if is_incremental() %}
                    select 1 as id, 10 as tenant_id, 2026 as yr
                    union all select 2, 10, 2026
                    union all select 3, 10, 2024
                {% else %}
                    select 1 as id, 10 as tenant_id, 2024 as yr
                    union all select 2, 10, 2025
                {% endif %}
            """,
        }

    def test_predicates_only_filter_target_deletes(self, project):
        for _ in range(2):
            assert len(run_dbt(["run"])) == 1
        rows = project.run_sql(
            f"select id, yr from {project.test_schema}.filtered order by id, yr",
            fetch="all",
        )
        assert rows == [
            (1, 2024),  # A matching key outside the target window survives.
            (1, 2026),
            (2, 2026),  # The matching row inside the window was replaced.
            (3, 2024),  # Inserts still include the entire batch.
        ]
