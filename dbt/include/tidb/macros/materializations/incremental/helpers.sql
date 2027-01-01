{% macro tidb__get_incremental_default_sql(arg_dict) %}
    {% if arg_dict["unique_key"] %}
        {% do return(get_incremental_delete_insert_sql(arg_dict)) %}
    {% else %}
        {% do return(get_incremental_append_sql(arg_dict)) %}
    {% endif %}
{% endmacro %}

{% macro get_incremental_delete_insert_sql(arg_dict) %}
    {% set target_relation = arg_dict["target_relation"] %}
    {% set tmp_relation = arg_dict["temp_relation"] %}
    {% set unique_key = arg_dict["unique_key"] %}
    {% set dest_columns = arg_dict["dest_columns"] %}
    {% set incremental_predicates = arg_dict.get("incremental_predicates", arg_dict.get("predicates")) %}
    {# TiDB executes the delete and insert as separate statements. #}
    {% call statement("pre_main") %}
        {{ incremental_delete(target_relation, tmp_relation, unique_key, dest_columns, incremental_predicates) }}
    {% endcall %}
    {% do return(incremental_insert(target_relation, tmp_relation, unique_key, dest_columns)) %}
{% endmacro %}

{% macro get_incremental_append_sql(arg_dict) %}
    {% set target_relation = arg_dict["target_relation"] %}
    {% set tmp_relation = arg_dict["temp_relation"] %}
    {% set unique_key = arg_dict["unique_key"] %}
    {% set dest_columns = arg_dict["dest_columns"] %}
    {% do return(incremental_insert(target_relation, tmp_relation, unique_key, dest_columns)) %}
{% endmacro %}

{% macro incremental_delete(target, source, unique_key, dest_columns, incremental_predicates=none) %}
    {% if unique_key %}
        {% if unique_key is sequence and unique_key is not string %}
            {% set key_columns = get_quoted_csv(unique_key) %}
        {% else %}
            {% set key_columns = unique_key %}
        {% endif %}
        {% if incremental_predicates and incremental_predicates is string %}
            {% set incremental_predicates = [incremental_predicates] %}
        {% endif %}
        delete from {{ target }}
        where ({{ key_columns }}) in (
            select {{ key_columns }} from {{ source }}
        )
        {% for predicate in incremental_predicates or [] %}
            and ({{ predicate }})
        {% endfor %};
    {% endif %}
{%- endmacro %}

{% macro incremental_insert(target, source, unique_key, dest_columns) %}

    {%- set dest_cols_csv = get_quoted_csv(dest_columns | map(attribute="name")) -%}

    insert into {{ target }} ({{ dest_cols_csv }})
    (
       select {{ dest_cols_csv }}
       from {{ source }}
    )

{%- endmacro %}

-- don't use it because dbt-tidb does not support multi sql
{% macro tidb__get_delete_insert_merge_sql(target, source, unique_key, dest_columns, incremental_predicates=none) -%}
    {{ incremental_delete(target, source, unique_key, dest_columns, incremental_predicates) }}
    {{ incremental_insert(target, source, unique_key, dest_columns) }}
{%- endmacro %}

