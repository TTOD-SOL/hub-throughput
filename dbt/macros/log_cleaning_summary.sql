{% macro log_cleaning_summary() %}
  {% if execute and flags.WHICH in ('run', 'build') %}
    {% set relation = adapter.get_relation(database=target.database, schema=target.schema,
                                           identifier='stg_cleaning_log') %}
    {% if relation %}
      {% set rows = run_query('select rule, records, action from ' ~ relation ~ ' order by step') %}
      {{ log('--- data cleaning summary ---', info=True) }}
      {% for row in rows %}
        {{ log(row['rule'] ~ ': ' ~ row['records'] ~ ' records -> ' ~ row['action'], info=True) }}
      {% endfor %}
    {% endif %}
  {% endif %}
  select 1
{% endmacro %}
