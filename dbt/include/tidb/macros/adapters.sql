
{% macro tidb__list_schemas(database) %}
    {% call statement('list_schemas', fetch_result=True, auto_begin=False) -%}
        select distinct schema_name
        from information_schema.schemata
    {%- endcall %}

    {{ return(load_result('list_schemas').table) }}
{% endmacro %}

{% macro tidb__create_schema(relation) -%}
  {%- call statement('create_schema') -%}
    create schema if not exists {{ relation.without_identifier().quote(schema=True) }}
  {%- endcall -%}
{% endmacro %}

{% macro tidb__drop_schema(relation) -%}
  {%- call statement('drop_schema') -%}
    drop schema if exists {{ relation.without_identifier().quote(schema=True) }}
  {% endcall %}
{% endmacro %}

{% macro tidb__drop_relation(relation) -%}
    {% call statement('drop_relation', auto_begin=False) -%}
        drop {{ adapter.relation_type_sql(relation.type) }} if exists {{ relation.quote(schema=True, identifier=True) }}
    {%- endcall %}
{% endmacro %}

{#- Drops a relation that tidb__create_table_as(True, ...) created in this run.
    Before TiDB v5.3.0 that relation is an ordinary table. -#}
{% macro tidb__drop_temporary_relation(relation) -%}
    {% call statement('drop_temporary_relation', auto_begin=False) -%}
        drop {% if adapter.supports_local_temporary_tables() %}temporary {% endif %}table if exists {{ relation.include(database=False).quote(schema=True, identifier=True) }}
    {%- endcall %}
{% endmacro %}

{% macro tidb__truncate_relation(relation) -%}
    {% call statement('truncate_relation') -%}
      truncate table {{ relation.quote(schema=True, identifier=True) }}
    {%- endcall %}
{% endmacro %}

{% macro tidb__create_table_as(temporary, relation, sql) -%}
    {# 1. create view #}
    {% set temp_view = adapter.staging_view_name() %}
    {% call statement('create_view_as') %}
        {%- set sql_header = config.get('sql_header', none) -%}
        {{ sql_header if sql_header is not none }}

        create view
            {{ adapter.quote(relation.schema) }}.{{ adapter.quote(temp_view) }}
        as (
            {{ sql }}
        )
    {% endcall %}

    {# 2. create table #}
    {% call statement('get_columns_in_relation', fetch_result=True) %}
        show columns from {{ adapter.quote(relation.schema) }}.{{ adapter.quote(temp_view) }}
    {% endcall %}

    {% set table = load_result('get_columns_in_relation').table %}

    {% call statement('drop_view') %}
        drop view if exists {{ adapter.quote(relation.schema) }}.{{ adapter.quote(temp_view) }}
    {% endcall %}

    {% set target = relation.include(database=False).quote(schema=True, identifier=True) %}
    {#- Before TiDB v5.3.0, CREATE TEMPORARY TABLE creates an ordinary table
        (v4.0) or fails with error 1235 unless tidb_enable_noop_functions is on
        (v5.0 to v5.2), and DROP TEMPORARY TABLE is a plain DROP TABLE. Those
        versions get an ordinary table, and CREATE fails if the name exists. -#}
    {% set session_temporary = temporary and adapter.supports_local_temporary_tables() %}
    {% if session_temporary %}
        {#- Drops only a session temporary table, never a persistent table
            with the same name. -#}
        {% call statement('drop_temp_table') %}
            drop temporary table if exists {{ target }}
        {% endcall %}
    {% endif %}

    {% call statement('create_table') %}
        create {% if session_temporary %}temporary {% endif %}table {{ target }}
        (
            {% for row in table %}
                {{ adapter.quote(row[0]) }}
                {{ adapter.column_type_sql(row[1]) }}
                {% if row[2] == "NO" %} not null {% endif %}
                {% if not loop.last %},{% endif %}
            {% endfor %}
        )
    {% endcall %}

    {# 3. populate only the table created above #}
    {% call statement ('copy_data_from_view_to_table') %}
        insert into {{ target }} (
            {% for row in table %}
                {{ adapter.quote(row[0]) }}{% if not loop.last %}, {% endif %}
            {% endfor %}
        )
        {{ sql }}
    {% endcall %}

{% endmacro %}

{% macro tidb__rename_relation(from_relation, to_relation) -%}
  {#
    tidb rename fails when the relation already exists, so a 2-step process is needed:
    1. Drop the existing relation
    2. Rename the new relation to existing relation
  #}
  {% call statement('drop_relation') %}
    drop {{ adapter.relation_type_sql(to_relation.type) }} if exists {{ to_relation.quote(schema=True, identifier=True) }} cascade
  {% endcall %}
  {% call statement('rename_relation') %}
    rename table {{ from_relation.quote(schema=True, identifier=True) }} to {{ to_relation.quote(schema=True, identifier=True) }}
  {% endcall %}
{% endmacro %}

{% macro tidb__check_schema_exists(database, schema) -%}
    {# no-op #}
    {# see tidbAdapter.check_schema_exists() #}
{% endmacro %}

{% macro tidb__get_columns_in_relation(relation) -%}
    {% call statement('get_columns_in_relation', fetch_result=True) %}
        show columns from {{ relation.quote(schema=True, identifier=True) }}
    {% endcall %}

    {% set table = load_result('get_columns_in_relation').table %}
    {{ return(sql_convert_columns_in_relation(table)) }}
{% endmacro %}

{% macro tidb__list_relations_without_caching(schema_relation) %}
  {% call statement('list_relations_without_caching', fetch_result=True) -%}
    select
      null as "database",
      table_name as name,
      table_schema as "schema",
      case when table_type = 'BASE TABLE' then 'table'
           when table_type = 'VIEW' then 'view'
           else table_type
      end as table_type
    from information_schema.tables
    where table_schema = {{ adapter.sql_string_literal(schema_relation.schema) }}
  {% endcall %}
  {{ return(load_result('list_relations_without_caching').table) }}
{% endmacro %}

{% macro tidb__generate_database_name(custom_database_name=none, node=none) -%}
  {% do return(None) %}
{%- endmacro %}
